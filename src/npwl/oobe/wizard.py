"""NPWL 首次安装向导（OOBE）。

只在项目没有 ``.env`` 时挂载。启动后先用控制台里打印的一次性 OOBE Token 解锁，
先确认开源许可，再输入 OOBE Token，然后按「品牌 → 站点与管理员 → 邮箱 → 登录验证
→ MC 服务器接入 → 确认」六步收集配置，最后写入项目根目录的 ``.env``。

几个重要的实现约定：

* 敏感的安装数据只放在进程内存里，浏览器 Cookie 里只有一个随机会话号。
  管理员密码、SMTP 授权码、OAuth 密钥不会进入客户端的 session Cookie。
* 向导不覆盖已存在的 ``.env``；写文件使用排他创建 + 0600 权限（POSIX）。
* 由 start.ps1 / start.sh 托管时，写入成功后让外层循环延迟重启（退出码 75）；
  其它启动方式不会强杀进程，而是明确提示手动重启。
* 公网站点必须配置 Turnstile；只有 ``localhost`` / 回环地址的本地试用才允许跳过。
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import secrets
import time
from datetime import datetime
from urllib.parse import urlsplit

from flask import Blueprint, redirect, render_template, request, session, url_for

from npwl.restart import schedule_supervised_restart


# 由 __init__.py 注入
STARTUP_KEY = ''
BASE_DIR = ''

DEFAULT_ADMIN_USERNAME = 'Layson'
ENV_FILENAME = '.env'
FRONTEND_FILENAME = 'frontend.json'

STATE_TTL_SECONDS = 2 * 60 * 60
UNLOCK_WINDOW_SECONDS = 5 * 60
UNLOCK_MAX_FAILURES = 8

# 步骤和左侧的大标题属于同一份版式数据，改顺序时只改这里。
STAGES = {
    1: {
        'number': '01',
        'nav': '品牌',
        'label': '站点名称与 Logo',
        'lines': ('先起个名字，', '再画个记号。'),
        'caption': '名称、标语、Logo 与语言',
    },
    2: {
        'number': '02',
        'nav': '站点',
        'label': '站点与管理员',
        'lines': ('先为站点，', '安一个家。'),
        'caption': '地址、管理员、白名单 Key',
    },
    3: {
        'number': '03',
        'nav': '邮箱',
        'label': '发件邮箱',
        'lines': ('让每一封', '邀请准时抵达。'),
        'caption': '可先跳过，之后在 .env 补',
    },
    4: {
        'number': '04',
        'nav': '入口',
        'label': '登录验证',
        'lines': ('把入口，', '留给值得的人。'),
        'caption': 'Turnstile 必需，Microsoft 可选',
    },
    5: {
        'number': '05',
        'nav': '接入',
        'label': 'MC 服务器接入',
        'lines': ('让服务器，', '接上账号。'),
        'caption': '选择插件模式或 MCSManager 下发',
    },
    6: {
        'number': '06',
        'nav': '确认',
        'label': '确认并写入',
        'lines': ('最后看一眼，', '然后开锁。'),
        'caption': '确认后写入根目录 .env',
    },
}
STAGE_LIST = [STAGES[i] for i in range(1, 7)]
START_STAGE = {
    'number': '00',
    'nav': '开始',
    'label': '启动验证',
    'lines': ('旅程', '即将开始。'),
    'caption': 'FIRST-RUN SETUP · NPWL',
}
LICENSE_STAGE = {
    'number': '',
    'nav': '',
    'label': '开源许可',
    'lines': ('写在', '开始之前。'),
    'caption': 'Apache-2.0 · 素材说明',
}
DONE_STAGE = {
    'number': '',
    'nav': '完成',
    'label': '安装完成',
    'lines': ('门已打开。', '欢迎进来。'),
    'caption': '重启服务后，向导会自动退场',
}
RESTART_STAGE = {
    'number': '',
    'nav': '完成',
    'label': '等待重启',
    'lines': ('配置已写好，', '只差重启。'),
    'caption': '重启服务后，向导会自动退场',
}


# ---------------------------------------------------------------------------
# 内存状态：Cookie 里只有一个随机 sid
# ---------------------------------------------------------------------------

_states: dict[str, dict] = {}
_unlock_failures: dict[str, tuple[int, float]] = {}


def reset_runtime_state():
    """清空内存中的向导状态（测试用；重启会自然清空）。"""
    _states.clear()
    _unlock_failures.clear()


def _now():
    return time.monotonic()


def _prune_states():
    now = _now()
    expired = [sid for sid, state in _states.items() if state.get('expires', 0) <= now]
    for sid in expired:
        _states.pop(sid, None)
    # 防止有人刷 /oobe 建大量 session 状态。正常安装只会有一两个。
    if len(_states) > 64:
        oldest = sorted(_states.items(), key=lambda item: item[1].get('expires', 0))
        for sid, _state in oldest[:len(_states) - 64]:
            _states.pop(sid, None)


def _get_state():
    _prune_states()
    sid = session.get('oobe_sid')
    if not isinstance(sid, str):
        return None
    state = _states.get(sid)
    if state is None:
        session.pop('oobe_sid', None)
        return None
    if state.get('expires', 0) <= _now():
        _states.pop(sid, None)
        session.pop('oobe_sid', None)
        return None
    state['expires'] = _now() + STATE_TTL_SECONDS
    return state


def _new_state():
    _prune_states()
    sid = secrets.token_urlsafe(24)
    state = {
        'data': {},
        'reach': 1,
        'completed': False,
        'result': None,
        'expires': _now() + STATE_TTL_SECONDS,
    }
    _states[sid] = state
    session['oobe_sid'] = sid
    return state


def _guard():
    """要求已解锁。返回 (state, response)；未解锁时 state 为 None。"""
    state = _get_state()
    if state is None:
        return None, redirect(url_for('oobe.start'))
    if state.get('completed'):
        return state, redirect(url_for('oobe.complete'))
    if not session.get('oobe_license_ok'):
        return None, redirect(url_for('oobe.license'))
    return state, None


def _advance(state, next_step):
    state['reach'] = max(int(state.get('reach', 1)), next_step)
    return redirect(url_for('oobe.step', n=next_step))


# ---------------------------------------------------------------------------
# 校验和 .env 生成
# ---------------------------------------------------------------------------

_USERNAME_RE = re.compile(r'^[A-Za-z0-9_]{3,20}$')
_EMAIL_RE = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
_HOST_RE = re.compile(
    r'^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*'
    r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$'
)
_TEST_TURNSTILE_RE = re.compile(r'^[123]x0{10,}', re.I)


def _normalize_site_url(raw):
    """把站点地址规范成 scheme://host[:port]；返回 (url, error)。

    允许用户只填域名（默认补 https）；本地联调允许 http://localhost:5000。
    公网明文 http 会被拒绝，避免把密码 Cookie 和 OAuth 回调建在明文上。
    """
    raw = (raw or '').strip()
    if not raw:
        return None, '请填写站点地址。'
    if any(ch in raw for ch in '\r\n\t'):
        return None, '站点地址里不能有换行。'
    if '://' not in raw:
        raw = 'https://' + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None, '站点地址格式不正确（检查端口和域名）。'
    if parts.scheme.lower() not in ('http', 'https'):
        return None, '站点地址只支持 http:// 或 https://。'
    if parts.username or parts.password:
        return None, '站点地址里不要带用户名或密码。'
    if not parts.hostname:
        return None, '站点地址缺少域名。'
    if parts.path not in ('', '/') or parts.query or parts.fragment:
        return None, '只填站点根地址（例如 https://example.com），不要带路径、参数或 #。'

    scheme = parts.scheme.lower()
    host = parts.hostname.lower().rstrip('.')
    try:
        ip = ipaddress.ip_address(host)
        is_loopback = ip.is_loopback
    except ValueError:
        is_loopback = host in ('localhost', 'localhost.localdomain')
        if not is_loopback and not _HOST_RE.match(host):
            return None, '站点域名格式不正确（可以是 example.com 或 localhost）。'
    if scheme == 'http' and not is_loopback:
        return None, '公网站点必须使用 https://；http 只允许本机 localhost 试用。'

    bracketed = f'[{host}]' if ':' in host else host
    default_port = 443 if scheme == 'https' else 80
    netloc = bracketed if not port or port == default_port else f'{bracketed}:{port}'
    return f'{scheme}://{netloc}', None


def _site_hostname(site_url):
    try:
        return (urlsplit(site_url).hostname or '').lower()
    except ValueError:
        return ''


def _is_local_url(site_url):
    host = _site_hostname(site_url)
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _valid_email(value):
    return bool(value) and len(value) <= 120 and bool(_EMAIL_RE.match(value))


def _parse_port(raw):
    try:
        port = int((raw or '').strip())
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def _brand_defaults():
    """读取现有 frontend.json / 内置默认品牌；没有前端模块时仍能安装。"""
    fallback = {
        'site_name': 'NPWL', 'site_name_en': 'NightPawWhitelist',
        'site_tagline': '白名单自助系统', 'site_logo': '', 'site_language': 'zh-CN',
        'languages': [('zh-CN', '简体中文')],
    }
    try:
        from npwl.frontend_config import load_frontend_config
        from npwl.i18n import available_languages
        frontend_path = os.path.join(BASE_DIR, FRONTEND_FILENAME)
        if not os.path.exists(frontend_path):
            example_path = os.path.join(BASE_DIR, 'frontend.example.json')
            if os.path.exists(example_path):
                frontend_path = example_path
        config = load_frontend_config(frontend_path)
        info = config['server']
        fallback.update(
            site_name=info.get('name') or fallback['site_name'],
            site_name_en=info.get('name_en', ''),
            site_tagline=info.get('description', ''),
            site_logo=info.get('logo', ''),
            site_language=info.get('language') or 'zh-CN',
        )
        languages = available_languages()
        if languages:
            fallback['languages'] = languages
    except Exception:
        pass
    return fallback


def _logo_problem(value):
    """OOBE 输入的 Logo 只接受站内绝对路径或 https://；env 手写时仍可用 data:。"""
    value = (value or '').strip()
    if not value:
        return None
    if len(value) > 500 or any(ch in value for ch in '\r\n\t '):
        return 'Logo 地址不能含空格/换行，长度不要超过 500。'
    if value.startswith('//'):
        return 'Logo 请写站内路径（以 / 开头）或完整的 https:// 地址。'
    if value.startswith('/'):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return 'Logo 地址格式不正确。'
    if parsed.scheme == 'https' and parsed.netloc:
        return None
    return 'Logo 只支持站内路径（/static/...）或 https:// 图片地址；留空使用内置叶子。'


def _quote(v):
    """把值安全地写进 .env。

    值里含空白、引号或 # 时用双引号包住；反斜杠/双引号/换行做转义。
    表单里的前导和尾随空白已在校验时去掉，密码不参与 strip 以免改变用户输入。
    """
    v = str(v)
    if v == '':
        return ''
    if re.fullmatch(r'[A-Za-z0-9_@%+=:,./-]+', v):
        return v
    v = v.replace('\\', '\\\\').replace('"', '\\"')
    v = v.replace('\r', '\\r').replace('\n', '\\n')
    return f'"{v}"'


def _build_env(data):
    """根据已校验的 state data 生成 .env 文本。"""
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    lines = [
        '# ============================================================',
        '# NPWL (NightPawWhitelist) 配置文件',
        '# 由 OOBE 首次安装向导生成 · ' + now,
        '# 修改后重启服务才会生效。此文件含密钥，不要提交或分享。',
        '# ============================================================',
        '',
    ]

    def section(title):
        lines.extend([f'# ---------- {title} ----------'])

    def put(key, value='', comment=None):
        if comment:
            for row in str(comment).splitlines():
                lines.append('# ' + row.strip())
        lines.append(f'{key}={_quote(value)}')

    site_url = data['site_url']
    section('站点与会话')
    put('OAUTH_ISSUER', site_url, 'OAuth 2.0 签发方 / 对外站点根地址（带协议头）')
    put('SECRET_KEY', data['secret_key'], '会话签名密钥（向导随机生成）')
    put('DEBUG', 'False')
    put('SESSION_COOKIE_SECURE', 'True' if data.get('secure_cookie') else 'False',
        '仅在确认全站 HTTPS 且 80 已 301 到 443 后设为 True')
    lines.append('')

    section('管理员（每次启动按这里同步该账号的密码 / 邮箱 / 角色）')
    put('ADMIN_USERNAME', data['admin_username'])
    put('ADMIN_PASSWORD', data['admin_password'], '启动同步用，请勿复用其他平台的密码')
    if data.get('admin_email'):
        put('ADMIN_EMAIL', data['admin_email'])
    put('ENABLE_ADMIN', 'True', '显式开启 /admin 后台')
    lines.append('')

    if data.get('whitelist_mode', 'plugin') == 'mcsm':
        section('白名单（MCSManager 下发）')
        put('MCSMANAGER_API_URL', data['mcsmanager_api_url'],
            'MCSManager 受保护实例的 command 接口')
        put('MCSMANAGER_INSTANCE_UUID', data['mcsmanager_instance_uuid'])
        put('MCSMANAGER_DAEMON_ID', data['mcsmanager_daemon_id'])
        put('MCSMANAGER_API_KEY', data['mcsmanager_api_key'])
        put('WHITELIST_MODE', 'mcsm')
        put('OUT_SERVER', 'False', '生产必须 False；控制下发失败时的回退')
    else:
        section('白名单（插件模式，推荐）')
        put('PLUGIN_API_KEY', data['plugin_api_key'], '装 MC 插件后填进 config.yml 的 site.api-key')
        put('WHITELIST_MODE', 'plugin')
        put('OUT_SERVER', 'False', '生产必须 False；插件模式下不参与下发')
    lines.append('')

    section('发件邮箱 SMTP')
    if data.get('smtp_enabled'):
        put('SMTP_SERVER', data['smtp_server'])
        put('SMTP_PORT', data['smtp_port'])
        put('SMTP_USERNAME', data['smtp_username'])
        put('SMTP_PASSWORD', data['smtp_password'], '邮箱授权码（不是邮箱登录密码）')
        put('FROM_EMAIL', data['from_email'])
    else:
        lines.append('# 未配置：新玩家暂时收不到邮箱验证码。稍后照着 .env.example 补齐。')
        lines.append('')

    section('Microsoft 登录（OIDC，可选）')
    if data.get('ms_enabled'):
        put('MS_CLIENT_ID', data['ms_client_id'])
        put('MS_CLIENT_SECRET', data['ms_client_secret'])
        put('MS_TENANT', data['ms_tenant'])
        lines.append('# Azure 回调地址填：' + site_url + '/auth/microsoft/callback')
        lines.append('')
    else:
        lines.append('# 未配置：登录页不显示 Microsoft 登录入口。')
        lines.append('')

    section('Cloudflare Turnstile')
    if data.get('turnstile_disabled'):
        put('TURNSTILE_DISABLED', 'True',
            '⚠️ 本机试用才允许；上线前必须换成真实密钥并删除这一行')
    else:
        put('TURNSTILE_SITE_KEY', data['turnstile_site_key'])
        put('TURNSTILE_SECRET_KEY', data['turnstile_secret_key'])
        put('TURNSTILE_HOSTNAMES', data['turnstile_hostnames'])
    lines.append('')

    section('反向代理（本机直连不用改）')
    if data.get('trust_proxy_hops'):
        put('TRUST_PROXY_HOPS', data['trust_proxy_hops'],
            '一层 Nginx 填 1；不要在没有代理时填')
    else:
        lines.append('# TRUST_PROXY_HOPS=1')
    lines.append('')
    return '\n'.join(lines) + '\n'


class ExistingEnvError(RuntimeError):
    """项目根目录已经有 .env，向导拒绝覆盖。"""


def _write_env_exclusive(content):
    """排他创建 .env（不覆盖）并返回路径；POSIX 下权限为 0600。"""
    env_path = os.path.join(BASE_DIR, ENV_FILENAME)
    created = False
    try:
        fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if os.name != 'nt':
            os.chmod(env_path, 0o600)
        return env_path
    except FileExistsError as exc:
        raise ExistingEnvError('项目根目录已经存在 .env；为避免覆盖已有配置，向导已停止。') from exc
    except Exception:
        if created:
            try:
                os.unlink(env_path)
            except OSError:
                pass
        raise


class FrontendConfigError(RuntimeError):
    """现有 frontend.json 无法解析，不能安全地覆盖。"""


def _frontend_config_path():
    return os.path.join(BASE_DIR, FRONTEND_FILENAME)


def _build_frontend_payload(data):
    """只更新 server 品牌区；导航、链接等用户手写的部分原样保留。"""
    path = _frontend_config_path()
    raw = {}
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                loaded = json.load(handle)
            if not isinstance(loaded, dict):
                raise ValueError('顶层不是对象')
            raw = loaded
        except (OSError, ValueError) as exc:
            raise FrontendConfigError(f'frontend.json 解析失败：{exc}') from exc
    else:
        # 首次安装以仓库里的 frontend.example.json 为模板创建 frontend.json；
        # 示例文件缺失（或被裁剪过的部署包）时才退回内置默认值。
        example_path = os.path.join(BASE_DIR, 'frontend.example.json')
        if os.path.exists(example_path):
            try:
                with open(example_path, 'r', encoding='utf-8') as handle:
                    loaded = json.load(handle)
                if not isinstance(loaded, dict):
                    raise ValueError('顶层不是对象')
                raw = loaded
            except (OSError, ValueError) as exc:
                raise FrontendConfigError(f'frontend.example.json 解析失败：{exc}') from exc
        else:
            try:
                from npwl.frontend_config import default_frontend_config
                raw = default_frontend_config()
            except Exception:
                raw = {}
    server = raw.get('server')
    if not isinstance(server, dict):
        server = {}
    server.update({
        'name': data['site_name'],
        'name_en': data.get('site_name_en', ''),
        'description': data.get('site_tagline', ''),
        'logo': data.get('site_logo', ''),
        'language': data.get('site_language', 'zh-CN'),
    })
    raw['server'] = server
    return raw


def _write_frontend_config(payload):
    """原子写入 frontend.json（保留其它键；不会修改 .env 和数据库）。"""
    path = _frontend_config_path()
    tmp_path = path + '.oobe-tmp-' + secrets.token_hex(4)
    try:
        with open(tmp_path, 'w', encoding='utf-8', newline='\n') as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return path


# ---------------------------------------------------------------------------
# Blueprint
# ---------------------------------------------------------------------------

bp = Blueprint('oobe', __name__, static_folder='static', static_url_path='/oobe/static')


@bp.context_processor
def _inject_stages():
    return {'oobe_stages': STAGE_LIST}


@bp.before_app_request
def _force_oobe_while_uninitialized():
    """安装模式下不让任何正常页面先跑起来。

    OOBE 只挂载在缺少 .env 的进程里，但主站路由、静态页和 /login 仍然存在。
    如果用户打开根地址，之前会被首页的登录检查直接带去 /login，看起来像
    “有 OOBE 密钥却永远进不了安装页”。这里在路由前统一把正常请求送回 /oobe；
    只放行 OOBE 自己的路由和字体 / CSS 等静态资源。
    """
    endpoint = request.endpoint or ''
    if endpoint.startswith('oobe.') or endpoint == 'static':
        return None
    if request.path.startswith('/static/'):
        return None
    return redirect(url_for('oobe.start'))


def _too_many_attempts(ip):
    now = _now()
    count, since = _unlock_failures.get(ip, (0, now))
    if now - since > UNLOCK_WINDOW_SECONDS:
        _unlock_failures.pop(ip, None)
        return False
    return count >= UNLOCK_MAX_FAILURES


def _record_attempt(ip):
    now = _now()
    count, since = _unlock_failures.get(ip, (0, now))
    if now - since > UNLOCK_WINDOW_SECONDS:
        count, since = 0, now
    _unlock_failures[ip] = (count + 1, since)


@bp.route('/oobe', methods=['GET', 'POST'])
def start():
    """启动验证：输入本次进程在终端打印的 OOBE Token。"""
    state = _get_state()
    env_exists = os.path.exists(os.path.join(BASE_DIR, ENV_FILENAME))
    if state is not None:
        if state.get('completed'):
            return redirect(url_for('oobe.complete'))
        if env_exists:
            return render_template(
                'oobe/restart.html', stage=RESTART_STAGE,
                env_path=os.path.join(BASE_DIR, ENV_FILENAME),
            )
        if not session.get('oobe_license_ok'):
            return redirect(url_for('oobe.license'))
        return redirect(url_for('oobe.step', n=1))
    if request.method == 'GET' and env_exists:
        return render_template(
            'oobe/restart.html', stage=RESTART_STAGE,
            env_path=os.path.join(BASE_DIR, ENV_FILENAME),
        )
    if not session.get('oobe_license_ok'):
        return redirect(url_for('oobe.license'))

    error = None
    if request.method == 'POST':
        ip = request.remote_addr or 'unknown'
        if _too_many_attempts(ip):
            error = '尝试次数过多。请稍后再试，或重启服务以生成新的 OOBE Token。'
        else:
            key = (request.form.get('key') or '').strip()
            if key and STARTUP_KEY and hmac.compare_digest(
                    key.encode('utf-8'), STARTUP_KEY.encode('utf-8')):
                _unlock_failures.pop(ip, None)
                _new_state()
                return redirect(url_for('oobe.step', n=1))
            _record_attempt(ip)
            error = 'Token 不正确。请核对本次启动终端里打印的 OOBE Token。'

    return render_template('oobe/start.html', stage=START_STAGE, error=error)


@bp.route('/oobe/license', methods=['GET', 'POST'])
def license():
    """进入 Token 验证前必须阅读并确认的开源许可。

    这一步比 OOBE Token 更靠前：没有勾选确认的用户访问 ``/oobe`` 会被送来这里，
    无法直接打开 Token 输入框。确认只记在当前会话的签名 Cookie 里（布尔值，不含敏感数据）。
    """
    state = _get_state()
    ack = bool(session.get('oobe_license_ok'))
    error = None
    if request.method == 'POST':
        if request.form.get('agree') == 'yes':
            session['oobe_license_ok'] = True
            return redirect(url_for('oobe.start'))
        error = '请先阅读并勾选确认项，再继续安装。'

    if state is None:
        next_url, next_label = (url_for('oobe.start'), '继续输入 Token') if ack else (None, '')
    elif state.get('completed'):
        next_url, next_label = url_for('oobe.complete'), '返回完成页'
    else:
        next_url = url_for('oobe.step', n=min(int(state.get('reach', 1)), 6))
        next_label = '返回向导'
    return render_template(
        'oobe/license.html', stage=LICENSE_STAGE, ack=ack, error=error,
        next_url=next_url, next_label=next_label,
    )


@bp.route('/oobe/step/<int:n>', methods=['GET', 'POST'])
def step(n):
    state, response = _guard()
    if response is not None:
        return response
    if os.path.exists(os.path.join(BASE_DIR, ENV_FILENAME)):
        return redirect(url_for('oobe.start'))
    if n < 1 or n > 6:
        return redirect(url_for('oobe.step', n=max(1, min(state.get('reach', 1), 6))))
    reach = int(state.get('reach', 1))
    if n > reach:
        return redirect(url_for('oobe.step', n=reach))
    handler = {1: step_brand, 2: step_site, 3: step_mail, 4: step_access,
               5: step_connect, 6: step_review}[n]
    return handler(state)


# ---- 01 站点名称、标语、Logo、语言 ----------------------------------------


def step_brand(state):
    d = state['data']
    defaults = _brand_defaults()
    error = None
    field_errors = {}
    form = {
        'site_name': d['site_name'] if 'site_name' in d else defaults['site_name'],
        'site_name_en': d['site_name_en'] if 'site_name_en' in d else defaults['site_name_en'],
        'site_tagline': d['site_tagline'] if 'site_tagline' in d else defaults['site_tagline'],
        'site_logo': d.get('site_logo', defaults.get('site_logo', '')),
        'site_language': d.get('site_language', defaults['site_language']),
    }
    if request.method == 'POST':
        site_name = (request.form.get('site_name') or '').strip()
        site_name_en = (request.form.get('site_name_en') or '').strip()
        site_tagline = (request.form.get('site_tagline') or '').strip()
        site_logo = (request.form.get('site_logo') or '').strip()
        site_language = (request.form.get('site_language') or 'zh-CN').strip()
        form = {
            'site_name': site_name, 'site_name_en': site_name_en,
            'site_tagline': site_tagline, 'site_logo': site_logo,
            'site_language': site_language,
        }
        if not site_name:
            field_errors['site_name'] = '请给站点起个名字。'
        elif len(site_name) > 40 or any(ch in site_name for ch in '\r\n\t'):
            field_errors['site_name'] = '站名 1–40 个字，不能换行。'
        if len(site_name_en) > 40 or any(ch in site_name_en for ch in '\r\n\t'):
            field_errors['site_name_en'] = '英文名最多 40 个字符，不能换行；留空可隐藏。'
        if len(site_tagline) > 80 or any(ch in site_tagline for ch in '\r\n\t'):
            field_errors['site_tagline'] = '标语最多 80 个字符，不能换行；留空可隐藏。'
        logo_error = _logo_problem(site_logo)
        if logo_error:
            field_errors['site_logo'] = logo_error
        language_codes = [code for code, _ in defaults['languages']]
        if site_language not in language_codes:
            field_errors['site_language'] = '语言文件不存在；先把 JSON 放进项目根目录 locales/ 再刷新。'

        if not field_errors:
            d.update(form)
            state['reach'] = max(int(state.get('reach', 1)), 2)
            return redirect(url_for('oobe.step', n=2))
        error = '请检查下面标出的内容。'

    return render_template(
        'oobe/brand.html', stage=STAGES[1], state=state, error=error,
        field_errors=field_errors, form=form, languages=defaults['languages'],
    )


# ---- 02 站点与管理员 -------------------------------------------------------


def step_site(state):
    d = state['data']
    error = None
    field_errors = {}
    form = {
        'site_url': d.get('site_url', ''),
        'admin_username': d.get('admin_username', DEFAULT_ADMIN_USERNAME),
        'admin_email': d.get('admin_email', ''),
    }
    if request.method == 'POST':
        raw_site = request.form.get('site_url') or ''
        username = (request.form.get('admin_username') or '').strip()
        email = (request.form.get('admin_email') or '').strip()
        password = request.form.get('admin_password') or ''
        confirm = request.form.get('admin_password_confirm') or ''
        form = {
            'site_url': raw_site.strip(),
            'admin_username': username,
            'admin_email': email,
        }

        site_url, site_error = _normalize_site_url(raw_site)
        if site_error:
            field_errors['site_url'] = site_error
        username = username or DEFAULT_ADMIN_USERNAME
        if not _USERNAME_RE.match(username):
            field_errors['admin_username'] = '用户名需为 3–20 位字母、数字或下划线。'
        if email and not _valid_email(email):
            field_errors['admin_email'] = '管理员邮箱格式不正确；不填也可以，之后可再补。'

        if password:
            if len(password) < 8:
                field_errors['admin_password'] = '管理员密码至少 8 位。'
            elif password != confirm:
                field_errors['admin_password_confirm'] = '两次输入的密码不一致。'
        elif not d.get('admin_password'):
            field_errors['admin_password'] = '请设置管理员密码。'

        if not field_errors and site_url:
            d['site_url'] = site_url
            d['admin_username'] = username
            d['admin_email'] = email
            if password:
                d['admin_password'] = password
            # 站点变了以后，默认 hostnames 跟着变；用户可到下一步改。
            d.setdefault('turnstile_hostnames', _site_hostname(site_url))
            state['reach'] = max(int(state.get('reach', 1)), 3)
            return redirect(url_for('oobe.step', n=3))

        if field_errors:
            error = '请检查下面标出的内容。'

    suggested_site_url = request.host_url.rstrip('/')
    try:
        current = urlsplit(suggested_site_url)
        if current.hostname in ('127.0.0.1', '::1', '0.0.0.0'):
            host_part = f':{current.port}' if current.port else ''
            suggested_site_url = f'{current.scheme}://localhost{host_part}'
    except ValueError:
        suggested_site_url = 'http://localhost:5000'

    return render_template(
        'oobe/site.html', stage=STAGES[2], state=state, data=d, form=form,
        error=error, field_errors=field_errors,
        default_username=DEFAULT_ADMIN_USERNAME,
        suggested_site_url=d.get('site_url') or suggested_site_url,
        has_password=bool(d.get('admin_password')),
    )


# ---- 03 发件邮箱 -----------------------------------------------------------


def step_mail(state):
    d = state['data']
    error = None
    field_errors = {}
    form = {
        'smtp_server': d.get('smtp_server', ''),
        'smtp_port': d.get('smtp_port', '465'),
        'smtp_username': d.get('smtp_username', ''),
        'from_email': d.get('from_email', ''),
    }
    if request.method == 'POST':
        action = request.form.get('action', 'next')
        if action == 'skip':
            for key in ('smtp_server', 'smtp_port', 'smtp_username',
                        'smtp_password', 'from_email'):
                d.pop(key, None)
            d['smtp_enabled'] = False
            state['reach'] = max(int(state.get('reach', 1)), 4)
            return redirect(url_for('oobe.step', n=4))

        server = (request.form.get('smtp_server') or '').strip()
        port_raw = (request.form.get('smtp_port') or '465').strip()
        username = (request.form.get('smtp_username') or '').strip()
        password = request.form.get('smtp_password') or ''
        from_email = (request.form.get('from_email') or '').strip() or username
        port = _parse_port(port_raw)
        form = {
            'smtp_server': server,
            'smtp_port': port_raw,
            'smtp_username': username,
            'from_email': from_email,
        }
        if not server:
            field_errors['smtp_server'] = '请填写 SMTP 服务器，或点「暂时跳过」。'
        if port is None:
            field_errors['smtp_port'] = '端口应为 1–65535，常用 465。'
        if not username:
            field_errors['smtp_username'] = '请填写发件邮箱账号。'
        elif '@' not in username:
            field_errors['smtp_username'] = '发件账号通常是完整邮箱地址。'
        if not password and not d.get('smtp_password'):
            field_errors['smtp_password'] = '请填写邮箱授权码（不是登录密码）。'
        if not _valid_email(from_email):
            field_errors['from_email'] = '发件人地址格式不正确。'

        if not field_errors:
            d.update({
                'smtp_enabled': True,
                'smtp_server': server,
                'smtp_port': str(port),
                'smtp_username': username,
                'from_email': from_email,
            })
            if password:
                d['smtp_password'] = password
            state['reach'] = max(int(state.get('reach', 1)), 4)
            return redirect(url_for('oobe.step', n=4))

        error = '请检查下面标出的内容。'

    return render_template(
        'oobe/mail.html', stage=STAGES[3], state=state, data=d, form=form,
        error=error, field_errors=field_errors,
        has_password=bool(d.get('smtp_password')),
        skipped=(d.get('smtp_enabled') is False),
    )


# ---- 04 登录验证 -----------------------------------------------------------


def _valid_ms_tenant(value):
    return value in ('common', 'organizations', 'consumers') or bool(
        re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,80}', value or '')
    )


def _normalize_hostnames(raw):
    items = []
    for item in (raw or '').replace('\n', ',').split(','):
        host = item.strip().lower()
        if not host:
            continue
        if '://' in host or '/' in host or ' ' in host:
            return None, '允许的域名只写 host：example.com,www.example.com。'
        if not _HOST_RE.match(host):
            return None, f'域名格式不正确：{host}'
        if host not in items:
            items.append(host)
    if not items:
        return None, '请填写 Turnstile 允许的域名（默认是站点域名）。'
    return ','.join(items), None


def step_access(state):
    d = state['data']
    local = _is_local_url(d.get('site_url', ''))
    default_host = _site_hostname(d.get('site_url', ''))
    error = None
    field_errors = {}
    ms_open = False
    form = {
        'turnstile_site_key': d.get('turnstile_site_key', ''),
        'turnstile_hostnames': d.get('turnstile_hostnames', default_host),
        'local_bypass': bool(d.get('turnstile_disabled')),
        'ms_client_id': d.get('ms_client_id', ''),
        'ms_tenant': d.get('ms_tenant', 'common'),
    }

    if request.method == 'POST':
        local_bypass = bool(request.form.get('local_bypass'))
        site_key = (request.form.get('turnstile_site_key') or '').strip()
        secret_key = (request.form.get('turnstile_secret_key') or '').strip()
        hostnames_raw = (request.form.get('turnstile_hostnames') or '').strip()
        ms_id = (request.form.get('ms_client_id') or '').strip()
        ms_secret = request.form.get('ms_client_secret') or ''
        ms_tenant = (request.form.get('ms_tenant') or 'common').strip()
        form = {
            'turnstile_site_key': site_key,
            'turnstile_hostnames': hostnames_raw or default_host,
            'local_bypass': local_bypass,
            'ms_client_id': ms_id,
            'ms_tenant': ms_tenant,
        }

        if local_bypass:
            if not local:
                field_errors['local_bypass'] = '只有 localhost / 回环地址的本机试用才能跳过 Turnstile。'
        else:
            kept_secret = '' if d.get('turnstile_disabled') else d.get('turnstile_secret_key', '')
            effective_secret = secret_key or kept_secret
            if not site_key:
                field_errors['turnstile_site_key'] = '请填写 Turnstile Site Key。'
            elif _TEST_TURNSTILE_RE.match(site_key):
                field_errors['turnstile_site_key'] = '这是 Cloudflare 公开测试 Key，不能用于安装；请换站点自己的真 Key。'
            if not effective_secret:
                field_errors['turnstile_secret_key'] = '请填写 Turnstile Secret Key。'
            elif _TEST_TURNSTILE_RE.match(effective_secret):
                field_errors['turnstile_secret_key'] = '这是 Cloudflare 公开测试 Key，不能用于安装；请换站点自己的真 Key。'
            hostnames, host_error = _normalize_hostnames(hostnames_raw or default_host)
            if host_error:
                field_errors['turnstile_hostnames'] = host_error

        ms_any = bool(ms_id or ms_secret)
        kept_ms_secret = d.get('ms_client_secret', '') if d.get('ms_enabled') else ''
        effective_ms_secret = ms_secret or kept_ms_secret
        if ms_any:
            ms_open = True
            if not ms_id:
                field_errors['ms_client_id'] = '请填写 Microsoft 应用的 Application (client) ID。'
            if not effective_ms_secret:
                field_errors['ms_client_secret'] = '请填写 Microsoft 应用客户端密钥。'
            if not _valid_ms_tenant(ms_tenant):
                field_errors['ms_tenant'] = '账号类型填 common / organizations / consumers，或你的租户 ID。'

        if not field_errors:
            if local_bypass:
                d['turnstile_disabled'] = True
                for key in ('turnstile_site_key', 'turnstile_secret_key', 'turnstile_hostnames'):
                    d.pop(key, None)
            else:
                d['turnstile_disabled'] = False
                d['turnstile_site_key'] = site_key
                d['turnstile_secret_key'] = effective_secret
                d['turnstile_hostnames'] = hostnames

            if ms_any:
                d['ms_enabled'] = True
                d['ms_client_id'] = ms_id
                d['ms_client_secret'] = effective_ms_secret
                d['ms_tenant'] = ms_tenant
            else:
                d['ms_enabled'] = False
                for key in ('ms_client_id', 'ms_client_secret', 'ms_tenant'):
                    d.pop(key, None)
            state['reach'] = max(int(state.get('reach', 1)), 5)
            return redirect(url_for('oobe.step', n=5))

        error = '请检查下面标出的内容。'
    else:
        ms_open = bool(d.get('ms_client_id') or d.get('ms_enabled'))

    return render_template(
        'oobe/access.html', stage=STAGES[4], state=state, data=d, form=form,
        error=error, field_errors=field_errors,
        local=local, default_host=default_host, ms_open=ms_open,
        has_turnstile_secret=bool(d.get('turnstile_secret_key')),
        has_ms_secret=bool(d.get('ms_client_secret')),
    )


# ---- 05 MC 服务器接入方式 -----------------------------------------------------


def step_connect(state):
    d = state['data']
    error = None
    field_errors = {}
    form = {
        'whitelist_mode': d.get('whitelist_mode', 'plugin'),
        'mcsmanager_api_url': d.get('mcsmanager_api_url', ''),
        'mcsmanager_instance_uuid': d.get('mcsmanager_instance_uuid', ''),
        'mcsmanager_daemon_id': d.get('mcsmanager_daemon_id', ''),
    }

    if request.method == 'POST':
        mode = (request.form.get('whitelist_mode') or 'plugin').strip().lower()
        if mode not in ('plugin', 'mcsm'):
            field_errors['whitelist_mode'] = '请选择 NPWLWhitelist 插件或 MCSManager 下发。'
            mode = 'plugin'
        api_url = (request.form.get('mcsmanager_api_url') or '').strip()
        instance_uuid = (request.form.get('mcsmanager_instance_uuid') or '').strip()
        daemon_id = (request.form.get('mcsmanager_daemon_id') or '').strip()
        submitted_key = request.form.get('mcsmanager_api_key') or ''
        form.update({
            'whitelist_mode': mode,
            'mcsmanager_api_url': api_url,
            'mcsmanager_instance_uuid': instance_uuid,
            'mcsmanager_daemon_id': daemon_id,
        })

        if mode == 'mcsm':
            if not api_url or len(api_url) > 500 or any(ch in api_url for ch in '\r\n\t '):
                field_errors['mcsmanager_api_url'] = '请填写 MCSManager 的 command 接口地址。'
            else:
                parts = urlsplit(api_url)
                if parts.scheme not in ('http', 'https') or not parts.netloc:
                    field_errors['mcsmanager_api_url'] = '地址要以 https:// 或 http:// 开头。'
                elif parts.scheme == 'http' and not _is_local_url(api_url):
                    field_errors['mcsmanager_api_url'] = 'MCSManager 不在本机时必须使用 HTTPS，避免 API Key 明文传输。'
            if not instance_uuid or len(instance_uuid) > 128 or any(ch in instance_uuid for ch in '\r\n\t '):
                field_errors['mcsmanager_instance_uuid'] = '请填写 MCSManager 的实例 UUID。'
            if not daemon_id or len(daemon_id) > 128 or any(ch in daemon_id for ch in '\r\n\t '):
                field_errors['mcsmanager_daemon_id'] = '请填写 MCSManager 的 Daemon ID。'
            kept_key = d.get('mcsmanager_api_key', '') if d.get('whitelist_mode') == 'mcsm' else ''
            effective_key = submitted_key or kept_key
            if not effective_key or len(effective_key) > 256 or any(ch in effective_key for ch in '\r\n\t'):
                field_errors['mcsmanager_api_key'] = '请填写 MCSManager 的 API Key。'

        if not field_errors:
            d['whitelist_mode'] = mode
            if mode == 'mcsm':
                d['mcsmanager_api_url'] = api_url
                d['mcsmanager_instance_uuid'] = instance_uuid
                d['mcsmanager_daemon_id'] = daemon_id
                d['mcsmanager_api_key'] = effective_key
                d.pop('plugin_api_key', None)
            else:
                for key in ('mcsmanager_api_url', 'mcsmanager_instance_uuid',
                            'mcsmanager_daemon_id', 'mcsmanager_api_key'):
                    d.pop(key, None)
                d.setdefault('plugin_api_key', secrets.token_urlsafe(32))
            return _advance(state, 6)
        error = '请检查下面标出的内容。'

    return render_template(
        'oobe/connect.html', stage=STAGES[5], state=state, data=d, form=form,
        error=error, field_errors=field_errors,
        has_mcs_api_key=bool(d.get('mcsmanager_api_key')),
    )


# ---- 06 确认 -----------------------------------------------------------------


def step_review(state):
    d = state['data']
    error = None
    form = {
        'trust_proxy_hops': d.get('trust_proxy_hops', ''),
        'secure_cookie': bool(d.get('secure_cookie')),
    }
    if request.method == 'POST':
        hops = (request.form.get('trust_proxy_hops') or '').strip()
        secure_cookie = bool(request.form.get('secure_cookie'))
        form = {'trust_proxy_hops': hops, 'secure_cookie': secure_cookie}
        if hops:
            if not hops.isdigit() or not 1 <= int(hops) <= 16:
                error = '反向代理层数应为 1–16；没有反代就留空。'
            else:
                d['trust_proxy_hops'] = hops
        else:
            d.pop('trust_proxy_hops', None)
        if not error and secure_cookie and urlsplit(d['site_url']).scheme != 'https':
            error = '只有 HTTPS 站点才能开启 SESSION_COOKIE_SECURE；当前站点地址还是 http。'
        if not error:
            d['secure_cookie'] = secure_cookie
            d.setdefault('secret_key', secrets.token_hex(32))
            if d.get('whitelist_mode', 'plugin') == 'plugin':
                d.setdefault('plugin_api_key', secrets.token_urlsafe(32))
            else:
                d.pop('plugin_api_key', None)
            frontend_path = _frontend_config_path()
            frontend_written = False
            previous_frontend = None
            try:
                if os.path.exists(frontend_path):
                    with open(frontend_path, 'rb') as handle:
                        previous_frontend = handle.read()
                payload = _build_frontend_payload(d)
                _write_frontend_config(payload)
                frontend_written = True
                _write_env_exclusive(_build_env(d))
            except FrontendConfigError as exc:
                error = str(exc) + ' 请修好或删除这个文件后重试；向导没有覆盖它。'
            except ExistingEnvError as exc:
                error = str(exc) + ' 请直接重启服务，让它读取现有配置。'
            except OSError:
                error = '写入配置失败。请检查项目目录是否可写、磁盘是否已满，然后再试。'
            else:
                auto_restart = schedule_supervised_restart()
                state['completed'] = True
                state['result'] = {
                    'env_path': os.path.join(BASE_DIR, ENV_FILENAME),
                    'frontend_path': frontend_path,
                    'admin_username': d['admin_username'],
                    'site_url': d['site_url'],
                    'smtp_enabled': bool(d.get('smtp_enabled')),
                    'turnstile_disabled': bool(d.get('turnstile_disabled')),
                    'ms_enabled': bool(d.get('ms_enabled')),
                    'whitelist_mode': d.get('whitelist_mode', 'plugin'),
                    'plugin_token': d.get('plugin_api_key') if d.get('whitelist_mode', 'plugin') == 'plugin' else '',
                    'auto_restart': auto_restart,
                }
                # 密码、授权码不再留在进程内存里；完成页只需要公开的结果摘要。
                state['data'] = {}
                return redirect(url_for('oobe.complete'))
            finally:
                if error and frontend_written:
                    # .env 没写成功时把 frontend.json 恢复原样，避免留下半套配置。
                    try:
                        if previous_frontend is None:
                            os.unlink(frontend_path)
                        else:
                            with open(frontend_path, 'wb') as handle:
                                handle.write(previous_frontend)
                    except OSError:
                        pass

    data = dict(d)
    data.pop('admin_password', None)
    data.pop('smtp_password', None)
    data.pop('turnstile_secret_key', None)
    data.pop('ms_client_secret', None)
    data.pop('secret_key', None)
    data.pop('plugin_api_key', None)
    data.pop('mcsmanager_api_key', None)
    return render_template(
        'oobe/review.html', stage=STAGES[6], state=state, data=data, form=form,
        error=error,
    )


@bp.route('/oobe/complete')
def complete():
    state = _get_state()
    if state is None:
        return redirect(url_for('oobe.start'))
    if not state.get('completed'):
        return redirect(url_for('oobe.step', n=min(int(state.get('reach', 1)), 6)))
    return render_template('oobe/done.html', stage=DONE_STAGE, result=state.get('result') or {})


def register(app):
    app.register_blueprint(bp)
