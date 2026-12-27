# 仅当在开发环境时，才应将OUT_SERVER设置为True
# 否则，可能会导致玩家即使绑定了Minecraft PlayerName，也无法登录


# 在您的MCSM API不在本地时，请尽量使用HTTPS链接
# 否则，可能会导致中间人攻击（Man-in-the-Middle Attack）

# 这里是源代码，没有任何配置项目，如需要修改，请直接在.env文件中修改。

# 请勿修改SESSION，这可能会导致CSRF攻击（虽然已经做了CSRF Token校验）

import os
import sys

# 标准 src-layout：应用源码、模板、静态资源都在 src/npwl/；
# 部署配置（.env / frontend.json / locales）和运行数据（instance / logs）留在项目根。
_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.dirname(_PACKAGE_DIR)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
BASE_DIR = os.path.dirname(_SRC_DIR)

from flask import Flask, render_template, request, redirect, url_for, session, has_app_context, flash
from flask_wtf.csrf import CSRFProtect, CSRFError, generate_csrf
from sqlalchemy import text, func
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash
import requests
import re
import smtplib
import random
import string
import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import logging
from logging.handlers import TimedRotatingFileHandler
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.header import Header
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from markupsafe import Markup

# 拆分出来的数据库模型 / 扩展。app.py 继续保留这些公开名字，
# 现有路由、后台模板和测试里的 application.User / application.db 都无需改动。
from npwl.extensions import db
from npwl.models import (
    EmailVerification,
    OAUTH_ACCESS_TTL,
    OAUTH_CODE_TTL,
    OAUTH_REFRESH_TTL,
    OAUTH_SCOPES,
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthToken,
    PluginHeartbeat,
    User,
    _oauth_redirect_uri_problem,
    _split_redirect_uris,
    utcnow,
)
from npwl.oauth_server import (
    _epoch,
    _hash_secret,
    _oauth_issuer,
    _oauth_token_hits,
    authorized_apps_for,
    init_oauth,
)
from npwl.microsoft_auth import _finish_pending_ms_bind, init_microsoft_auth
from npwl.plugin_api import _plugin_api_enabled, _whitelist_snapshot, init_plugin_api
from npwl.i18n import load_locale, t
from npwl.frontend_config import (
    FRONTEND_CONFIG_PATH,
    FrontendConfigError,
    format_frontend_text,
    load_frontend_config,
    nav_for_request,
)
from npwl.env_editor import (
    EnvEditError,
    backup_file,
    backup_env_file,
    changed_keys,
    deprecated_frontend_keys,
    mask_env_text,
    merge_env_submission,
    normalize_newlines,
    read_env_file,
    write_env_file,
)
from npwl.sqlite_support import (
    configure_sqlite,
    sqlite_engine_options,
    sqlite_settings_from_env,
)

# 加载环境变量
from dotenv import load_dotenv

# 确保加载正确的.env文件
env_path = os.path.join(BASE_DIR, '.env')
ENV_FILE_LOADED = False
if os.path.exists(env_path):
    load_dotenv(env_path)
    ENV_FILE_LOADED = True
else:
    load_dotenv()  # 尝试默认加载

# 前端配置：站名/描述/Logo/语言/导航/入口链接/守则日期都在项目根目录 frontend.json。
# .env 只管后端与密钥；不再读取旧的 SITE_NAME / COMMUNITY_URL 等环境变量。
FRONTEND_CONFIG = load_frontend_config()
FRONTEND_SERVER = FRONTEND_CONFIG['server']
FRONTEND_LINKS = FRONTEND_CONFIG['links']
LOCALE_INFO = load_locale(
    FRONTEND_SERVER['language'],
    overrides={
        'brand.name': FRONTEND_SERVER['name'],
        'brand.name_en': FRONTEND_SERVER['name_en'],
        'brand.tagline': FRONTEND_SERVER['description'],
    },
)
SITE_LANGUAGE = LOCALE_INFO['language']
SITE_NAME = LOCALE_INFO['site_name']
SITE_NAME_EN = LOCALE_INFO['site_name_en']
SITE_TAGLINE = LOCALE_INFO['site_tagline']
SITE_LOGO = FRONTEND_SERVER['logo']


def env_int(name, default):
    """读取一个整数配置项，容忍 .env 里常见的写法问题

    LOG_KEEP_DAYS=14# 保留多少天   -> 14
    LOG_KEEP_DAYS=14 # 注释        -> 14
    LOG_KEEP_DAYS=                 -> 默认值
    LOG_KEEP_DAYS=abc              -> 默认值 + 一条警告（不会让整个网站起不来）
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    text = str(raw).split('#', 1)[0].strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        message = f"环境变量 {name}={raw!r} 不是合法整数，已使用默认值 {default}"
        if 'log' in globals():
            log.warning(message)
        else:
            print("警告: " + message)
        return default

# ============================================================
# 日志系统
#
# 两个输出：控制台（你启动时看到的）+ 文件（logs/app.log，按天切分）
#
#   今天的日志      logs/app.log
#   昨天的日志      logs/app.log.2026-10-17
#   前天的日志      logs/app.log.2026-10-16
#   ...
#
# 每天零点自动切一份，超过 LOG_KEEP_DAYS（默认 14 天）的自动删掉。
# 想直接清理就删对应日期的文件；想全清就删 logs/disclaimer 之外的所有 app.log*。
# 可调：LOG_DIR / LOG_LEVEL / LOG_KEEP_DAYS
# ============================================================
LOG_DIR = os.path.abspath(os.environ.get('LOG_DIR', os.path.join(BASE_DIR, 'logs')))
LOG_FILE = os.path.join(LOG_DIR, 'app.log')
LOG_KEEP_DAYS = env_int('LOG_KEEP_DAYS', 14)

def _setup_logging():
    level_name = os.environ.get('LOG_LEVEL', 'INFO').upper()
    level = getattr(logging, level_name, logging.INFO)

    logger = logging.getLogger('wly')
    logger.setLevel(level)
    logger.propagate = False
    if logger.handlers:          # 避免重复初始化（测试 / 重载时）
        return logger

    formatter = logging.Formatter(
        '%(asctime)s %(levelname)-7s %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)

    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        # 若日志文件带了 Windows 只读属性（源项目复制过来会继承），会报 PermissionError；
        # 先尝试清除只读位，避免「文件在但写不进去」。
        if os.name == 'nt' and os.path.exists(LOG_FILE):
            try:
                import ctypes
                FA_READONLY = 0x1
                attrs = ctypes.windll.kernel32.GetFileAttributesW(LOG_FILE)
                if attrs != -1 and (attrs & FA_READONLY):
                    ctypes.windll.kernel32.SetFileAttributesW(LOG_FILE, attrs & ~FA_READONLY)
            except Exception:
                pass
        # when='midnight'：每天 0 点切分；backupCount 是保留的天数
        file_handler = TimedRotatingFileHandler(
            LOG_FILE,
            when='midnight',
            interval=1,
            backupCount=LOG_KEEP_DAYS,
            encoding='utf-8',
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except Exception as exc:  # 磁盘满/没权限时，至少别让程序起不来
        logger.warning("无法写入日志文件 %s，只输出到控制台: %s", LOG_FILE, exc)

    return logger

log = _setup_logging()

for _frontend_warning in FRONTEND_CONFIG.get('warnings', []):
    log.warning("frontend.json: %s", _frontend_warning)
_LEGACY_FRONTEND_ENV = (
    'SITE_NAME', 'SITE_NAME_EN', 'SITE_TAGLINE', 'SITE_LOGO', 'SITE_LANGUAGE',
    'COMMUNITY_URL', 'DOCS_URL', 'SUPPORT_EMAIL', 'APPEAL_URL',
    'SITE_HOME_URL', 'WIKI_URL', 'RULES_UPDATED',
)
_legacy_present = [key for key in _LEGACY_FRONTEND_ENV if os.environ.get(key)]
if _legacy_present:
    log.warning(
        "检测到 .env/环境变量里的旧前端配置（%s）已不再读取；前端设置统一看 frontend.json，确认迁移后请从 .env 删除。",
        ', '.join(_legacy_present),
    )
log.info("前端配置：%s（语言=%s，导航 %d 项）",
         FRONTEND_CONFIG['path'], SITE_LANGUAGE, len(FRONTEND_CONFIG['nav']))

# ---- 日志辅助函数 ----
def _log_safe(value, limit=200):
    """把用户输入里的换行/控制字符替换掉，防止伪造日志行（日志注入）"""
    text = str(value)
    text = ''.join(ch if ch.isprintable() else '?' for ch in text)
    return text[:limit]

def mask_email(email):
    """日志里给邮箱脱敏：alice@example.com -> al***@example.com"""
    if not email or '@' not in email:
        return _log_safe(email or '')
    name, domain = email.split('@', 1)
    keep = name[:2] if len(name) > 2 else name[:1]
    return f"{keep}***@{_log_safe(domain)}"

def client_ip():
    """当前请求的客户端 IP（没有请求上下文时返回 '-'）"""
    try:
        return request.remote_addr or 'unknown'
    except RuntimeError:
        return '-'

def _schedule_supervised_restart(delay=2.0):
    """保存 .env 后由 start.ps1 / start.sh 的托管循环重启进程。

    只有检测到 NPWL_SUPERVISED=1 时才退出；退出码 75 是约定的“请重启我”。
    延迟两秒让当前响应走完，避免请求方看到连接被重置。
    """
    if os.environ.get('NPWL_SUPERVISED') != '1':
        return False
    import threading

    def _leave_for_supervisor():
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(75)

    timer = threading.Timer(delay, _leave_for_supervisor)
    timer.daemon = True
    timer.start()
    return True

# 每种事件配几句吐槽，随机挑一句追加在日志末尾。
# 注意：前面的 "AUDIT 事件名 | key=value ..." 是稳定格式，用来 grep；
# 后面这半句纯粹是给人看的，不影响检索，搜 "AUDIT 登录失败" 照样能搜到。
_AUDIT_FLAVOR = {
    '登录成功': [
        '验明正身，放行。',
        '人不是机器人，门卫点头了。',
        '密码对了，进去吧。',
        '这位玩家回来了，服务器有人气。',
    ],
    '登录失败': [
        '门卫摇头。',
        '密码大概是被猫踩出来的。',
        '查无此人，或者密码记混了。',
        '又双叒叕错一个。',
        '这个密码，连猜都算不上。',
        '密码不是这个，再想想（提示：也不是 123456）。',
    ],
    '登录被锁定': [
        '撞库撞到铁板了，先冷静一会儿。',
        '门卫烦了，让你在门口等着。',
        '手速太快，系统让你面壁思过。',
    ],
    '登录人机验证未通过': [
        'Turnstile 没点头，先把你当机器人。',
        '人机验证没过，门卫表示可疑。',
    ],
    '登出': [
        '人走了，灯关了。',
        '下线，下次记得再来。',
        '安全退出，没留下尾巴。',
        '溜了溜了。',
    ],
    '注册成功': [
        '新玩家入册，欢迎入坑。',
        '账号开张，服务器又多了一个人。',
        '注册成功，请开始你的冒险。',
        '欢迎新朋友，记得先读玩家守则。',
    ],
    '注册-验证码错误': [
        '验证码对不上，邮箱可能不是你的。',
        '这验证码像是编的。',
    ],
    '注册-验证码尝试超限': [
        '试太多次了，验证码已作废，重新要一个吧。',
        '验证码被猜废了，请重新获取。',
    ],
    '注册-并发冲突': [
        '手慢了，这个名字/邮箱刚被别人抢走。',
    ],
    '发送验证码成功': [
        '验证码已出发，正在飞向邮箱。',
        '邮件已发出，记得翻一眼垃圾箱。',
    ],
    '发送验证码被限流': [
        '手速太快，先歇一会儿。',
        '发太频了，冷却中。',
    ],
    '发送验证码（邮箱已注册，未发信）': [
        '这邮箱已经注册过了，为了不泄露信息，假装发了。',
    ],
    '找回密码-账号不存在': [
        '没这个账号，或者只是输错了。',
        '查无此人。',
    ],
    '找回密码-第1步通过': [
        '账号找到了，下一步验邮箱。',
    ],
    '找回密码验证码已发送': [
        '重置验证码已上路。',
    ],
    '找回密码-验证码错误': [
        '验证码不对，密码原封不动。',
        '这个码不对，再想想。',
    ],
    '找回密码-验证码尝试超限': [
        '试错太多次，验证码已废，重来吧。',
    ],
    '密码重置成功': [
        '密码换了，别处的旧会话统统踢下线。',
        '改好了，现在只有你知道新密码。',
    ],
    '找回用户名请求': [
        '有人在问"我叫啥来着"。',
    ],
    '找回用户名邮件已发送': [
        '用户名已寄出，注意查收。',
    ],
    '找回用户名被限流': [
        '发信太频繁，先喝口水。',
    ],
    'MC ID 变更': [
        '白名单已同步，可以进服刷脸了。',
        'ID 换好了，记得进游戏看看。',
        '绑定更新，服务器认得你了。',
        '换个马甲，我还是认得你。',
    ],
    'MC ID 下发失败': [
        'MCSManager 装死，已经尝试回滚。',
        '白名单没发下去，数据库保持原样。',
    ],
    'MC ID 并发冲突': [
        '手慢了，这个 ID 刚被别人先绑了。',
    ],
    'MC ID 保存失败': [
        '数据库抽风，这次没存上。',
    ],
    '插件接口鉴权失败': [
        '有人拿着假钥匙来敲插件接口的门。',
        'Key 对不上，门没开。',
        '不认识的服务器想拉名单，被拦在门口。',
    ],
    '插件接口拉白名单': [
        '插件来抄名单了。',
    ],
    'OAuth 授权同意': [
        '玩家把钥匙交出去了。',
        '授权通过，第三方应用拿到了通行证。',
    ],
    'OAuth 授权被拒绝': [
        '玩家拒绝了，第三方应用吃了闭门羹。',
        '授权被拒，对方白跑一趟。',
    ],
    '玩家取消第三方授权': [
        '授权已收回，第三方应用被分手了。',
        '门锁换了，旧钥匙作废。',
    ],
    'Microsoft 登录成功': [
        '微软那边点头了，门卫放行。',
        '用 Microsoft 账号登进来了。',
        '身份经微软认证，请进。',
    ],
    'Microsoft 登录-账号不存在': [
        '微软认得出你，但本站还没你这个号。',
    ],
    'Microsoft 登录-邮箱缺失': [
        '微软没给邮箱，建不了号。',
    ],
    'Microsoft 登录-状态校验失败': [
        'state 对不上，可能是过期页面或有人在乱试。',
    ],
    'Microsoft 登录-并发冲突': [
        '手慢了，这个邮箱刚好被抢走。',
    ],
    'Microsoft 登录-邮箱已绑定其他身份': [
        '这邮箱已经名花有主了。',
    ],
    'Microsoft 绑定成功': [
        '微软身份挂到这个号上了，以后能一键登录。',
        '绑定完成，钥匙配好了。',
    ],
    'Microsoft 绑定失败': [
        '没绑上，这个微软号可能已经许给别人了。',
    ],
    'Microsoft 解绑': [
        '微软钥匙收回了，以后只能用密码进门。',
        '解绑完成，别把自己的密码也忘了。',
    ],
}

def _audit_flavor(event):
    """给审计日志随机挑一句吐槽（没配置就返回空串）"""
    options = _AUDIT_FLAVOR.get(event)
    return random.choice(options) if options else ''

def audit(event, **fields):
    """操作审计日志：谁、从哪来、做了什么

    例：audit('登录成功', user='alice', ip='1.2.3.4')
    输出：AUDIT 登录成功 | user=alice ip=1.2.3.4 | 验明正身，放行。

    前半段（AUDIT 事件名 | key=value）格式固定，方便 grep；
    后面那半句是随机吐槽，纯粹为了让人看日志时别那么无聊。
    """
    parts = [f"{key}={_log_safe(value)}" for key, value in fields.items() if value is not None]
    flavor = _audit_flavor(event)
    suffix = f" | {flavor}" if flavor else ""
    log.info("AUDIT %s | %s%s", _log_safe(event), " ".join(parts), suffix)

# Flask-Admin 导入
from flask_admin import Admin, AdminIndexView, BaseView, expose
from flask_admin.contrib.sqla import ModelView

app = Flask(
    __name__,
    instance_path=os.path.join(BASE_DIR, 'instance'),
    template_folder=os.path.join(_PACKAGE_DIR, 'templates'),
    static_folder=os.path.join(_PACKAGE_DIR, 'static'),
)
application = app  # WSGI 服务器常用的别名
app.secret_key = os.environ.get('SECRET_KEY')
if not app.secret_key:
    # 没有 SECRET_KEY 说明大概率还没配置 .env。
    # 如果连 .env 文件都不存在，就进入 OOBE 首次安装向导，而不是直接崩溃。
    if not ENV_FILE_LOADED:
        # 给 OOBE 一个临时会话密钥（仅用于向导本身的 session，写完 .env 重启后会被真密钥替换）。
        # 必须是每个进程随机生成：写死常量等于把 OOBE 解锁 Cookie 的签名密钥公开，
        # 任何人都能伪造 session 绕过启动 Token。
        app.secret_key = secrets.token_hex(32)
        from npwl.oobe import init_oobe
        init_oobe(app, log)
    else:
        raise RuntimeError("致命错误：未配置SECRET_KEY环境变量，请检查.env文件")

if ENV_FILE_LOADED:
    log.info("已加载环境变量文件: %s", env_path)
elif os.environ.get('SECRET_KEY'):
    log.warning("未找到 .env 文件，但系统环境变量里已有 SECRET_KEY；按普通模式启动，不启用 OOBE。")
else:
    log.warning("未找到 .env 文件，请检查路径: %s（已进入首次安装向导模式；去 /oobe 完成首次安装）", env_path)

# 会话签名密钥太短容易被离线爆破（拿到密钥就能伪造任意用户的会话 Cookie）
if len(app.secret_key) < 32:
    log.warning(
        "SECRET_KEY 只有 %d 个字符，建议至少 32 位随机串。"
        "生成办法：python -c \"import secrets; print(secrets.token_hex(32))\"；"
        "注意换掉密钥会让所有人被强制重新登录",
        len(app.secret_key),
    )

# 请求体上限：防止超大 POST 把内存/带宽打满（这个站点的表单都很小）
app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024  # 1 MB

# ---- 反向代理支持 ----
# 当 Flask 跑在 Nginx 之类的反向代理后面时，request.remote_addr 会变成代理的 IP，
# 导致 Turnstile 的 remoteip 校验和发信限流失效。
# 部署时在 .env 里设置 TRUST_PROXY_HOPS=1（一层代理填1，两层填2），本地开发保持 0。
#
# 为什么 x_proto / x_host 固定填 1，不跟着层数走：
#   X-Forwarded-For 是"逐跳追加"的（nginx 用 $proxy_add_x_forwarded_for），
#   链路越长末尾越多，所以要按层数从右往左数。
#   而 X-Forwarded-Proto / -Host 是"就近覆盖"的（nginx 用 $scheme / $host 直接覆盖），
#   整条链上通常只有一个值；这时如果按层数填 2，ProxyFix 会因为"值不够 2 个"而直接忽略它，
#   结果是 IP 修对了、https 判断依然错——现象就是"/admin 还是跳到 http://"。
#   （werkzeug 的 _get_real_value：值的个数 < trusted 时返回 None，不给改）
TRUST_PROXY_HOPS = env_int('TRUST_PROXY_HOPS', 0)
TRUST_PROXY_HTTPS = os.environ.get('TRUST_PROXY_HTTPS', 'False').lower() == 'true'

# ---- 大厂 CDN 的「真实客户端 IP」头 ----
# 数跳数（TRUST_PROXY_HOPS）只对「每一跳都会往 X-Forwarded-For 里追加自己」的链路成立。
# 腾讯 EdgeOne / Cloudflare 这类 CDN 回源时，XFF 里经常**只有 CDN 节点自己的地址**
# （真实客户端 IP 在它们自己的头里：EdgeOne 是 EO-Connecting-IP，Cloudflare 是 CF-Connecting-IP），
# 这时无论 hops 填 1 还是 2 都还原不出真人 IP：
#   · hops=2 + XFF 只有一个值 -> werkzeug 认为「链不够长」，直接不改（还是 127.0.0.1）
#   · hops=1                  -> 取到的是 CDN 节点 IP（43.x 那种）
# 所以这里支持直接指名一个头：填了就拿它的第一个值当客户端 IP，不再看 TRUST_PROXY_HOPS。
#   EdgeOne:    CLIENT_IP_HEADER=EO-Connecting-IP
#   Cloudflare: CLIENT_IP_HEADER=CF-Connecting-IP
#   ⚠️ 只有在「源站不能被绕过 CDN 直接访问」时才安全：否则客户端自己伪造这个头，
#      就能冒充别人 IP（绕过按 IP 的限流，甚至把别人的账号锁死）。
#      校验办法：从外网 curl 源站 IP:端口 应该连不上；或只放行 CDN 的回源 IP 段。
CLIENT_IP_HEADER = os.environ.get('CLIENT_IP_HEADER', '').strip()


class _ProxyHeaderFallback:
    """上游只传 X-Real-IP / 不传协议头时的兜底。

    有的反代/隧道只写 X-Real-IP（nginx 的老式头），不写 X-Forwarded-For；
    ProxyFix 只看 X-Forwarded-For，这种链路上 hops 填几都还原不出 IP
    （线上日志就是"ip=127.0.0.1 且 X-Forwarded-For 为空、X-Real-IP 有真实 IP"）。
    这里在 ProxyFix 之前补一道：XFF 缺失就用 X-Real-IP 顶上（单值链，hops=1 即可取到）。

    X-Forwarded-Proto 缺失时，如果 .env 里 TRUST_PROXY_HTTPS=true，就按 https 处理
    （生产站 TLS 在上游终止、上游又不传协议头的场景）；不配这个开关就不瞎猜。
    """

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        if not environ.get('HTTP_X_FORWARDED_FOR') and environ.get('HTTP_X_REAL_IP'):
            environ['HTTP_X_FORWARDED_FOR'] = environ['HTTP_X_REAL_IP']
        if not environ.get('HTTP_X_FORWARDED_PROTO') and TRUST_PROXY_HTTPS:
            environ['HTTP_X_FORWARDED_PROTO'] = 'https'
        return self.wsgi_app(environ, start_response)


class _CdnClientIp:
    """CDN 指名头：把 EO-Connecting-IP / CF-Connecting-IP 里的那个 IP 直接当客户端 IP。

    必须在 ProxyFix **外面**（先执行）：先把这个头解析成单个 IP 写进 REMOTE_ADDR，
    同时把 X-Forwarded-For 也改写成这一个值，再交给 ProxyFix —— 这样无论 .env 里
    hops 写的是几，ProxyFix 拿到的都是一条「干净的单值链」，不会算出 CDN 节点 IP，
    也不会因为「链不够长」而放弃。

    头里的值可能是 "1.2.3.4, 5.6.7.8"（取第一个）或带端口 / 方括号的 IPv6，
    这里只认能过 ipaddress 校验的那个；解不出来就原样放过（让后面的警告去喊）。
    """

    def __init__(self, wsgi_app, header_name):
        self.wsgi_app = wsgi_app
        self.wsgi_key = 'HTTP_' + header_name.upper().replace('-', '_')

    @staticmethod
    def _first_ip(raw):
        if not raw:
            return None
        candidate = raw.split(',')[0].strip().strip('"')
        if candidate.startswith('[') and ']' in candidate:      # [2001:db8::1]:443
            candidate = candidate[1:candidate.index(']')]
        elif candidate.count(':') == 1:                        # 1.2.3.4:5678
            host, _, port = candidate.rpartition(':')
            if port.isdigit() and '.' in host:
                candidate = host
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            return None
        return candidate

    def __call__(self, environ, start_response):
        ip = self._first_ip(environ.get(self.wsgi_key))
        if ip:
            environ['REMOTE_ADDR'] = ip
            environ['HTTP_X_FORWARDED_FOR'] = ip
        return self.wsgi_app(environ, start_response)


# 配了 CLIENT_IP_HEADER 时，XFF 会被上面那个中间件压成单值，所以按 1 跳取；
# 没配就还按用户填的层数走。
_effective_hops = 1 if CLIENT_IP_HEADER else TRUST_PROXY_HOPS

if _effective_hops > 0:
    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=_effective_hops,    # 按层数：取 X-Forwarded-For 倒数第 N 个
        x_proto=1,                # 只信最近一跳声明的协议
        x_host=1,                 # 只信最近一跳声明的域名
    )
    # 兜底必须包在 ProxyFix 外面：先补头，再让 ProxyFix 吃到头
    app.wsgi_app = _ProxyHeaderFallback(app.wsgi_app)

if CLIENT_IP_HEADER:
    app.wsgi_app = _CdnClientIp(app.wsgi_app, CLIENT_IP_HEADER)
    log.info("客户端 IP 取自请求头 %s（大厂 CDN 模式：不再按 TRUST_PROXY_HOPS 数跳，"
             "注意源站必须不能被绕过 CDN 直接访问）", CLIENT_IP_HEADER)

# ---- Session Cookie 安全配置 ----
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# 全站启用 HTTPS 后再把 .env 里的 SESSION_COOKIE_SECURE 设成 True
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('SESSION_COOKIE_SECURE', 'False').lower() == 'true'

# 会话有效期（两道闸）：
#   1) 不活动超时：默认 30 分钟没有任何请求就失效
#   2) 绝对有效期：从登录算起最多 7 天，期间一直操作也不会无限续期
SESSION_INACTIVITY_SECONDS = env_int('SESSION_IDLE_MINUTES', 30) * 60
SESSION_MAX_AGE_SECONDS = env_int('SESSION_MAX_AGE_HOURS', 168) * 3600

# 读取OUT_SERVER配置
OUT_SERVER = os.environ.get('OUT_SERVER', 'False').lower() == 'true'

# 读取Cloudflare Turnstile配置
TURNSTILE_SITE_KEY = os.environ.get('TURNSTILE_SITE_KEY', '')
TURNSTILE_SECRET_KEY = os.environ.get('TURNSTILE_SECRET_KEY', '')
# 显式关掉人机验证（只给自动化测试用）。
# 以前密钥没配就是静默放行，等于一次部署疏忽就全网裸奔；现在改成 fail-closed：
# 没密钥且没显式关闭，就直接拒绝并提示"没配置好"。
TURNSTILE_DISABLED = os.environ.get('TURNSTILE_DISABLED', 'False').lower() == 'true'

# 验证码发送限制：同一邮箱多少秒内只能发一次；同一IP每天最多发多少次
SEND_CODE_COOLDOWN_SECONDS = env_int('SEND_CODE_COOLDOWN_SECONDS', 60)
SEND_CODE_DAILY_LIMIT_PER_IP = env_int('SEND_CODE_DAILY_LIMIT_PER_IP', 20)

# 验证码允许输错几次（register 和找回密码都算），超过就作废该验证码、要求重新获取
MAX_CODE_ATTEMPTS = env_int('MAX_CODE_ATTEMPTS', 5)

# 登录失败限流：同一账号+IP 连续失败这么多次就短暂锁定；继续错会锁得更久
LOGIN_MAX_FAILURES = env_int('LOGIN_MAX_FAILURES', 5)
LOGIN_LOCK_SECONDS = env_int('LOGIN_LOCK_SECONDS', 60)
LOGIN_HARD_LOCK_SECONDS = env_int('LOGIN_HARD_LOCK_SECONDS', 600)

# 初始化CSRF保护
csrf = CSRFProtect(app)

# OOBE 首次安装向导阶段豁免 CSRF：
# 此时还没有真正的会话密钥，且向导本身有「启动密钥」这道防线，
# 对小白用户来说，在这里强加 CSRF token 只会让表单提交反复失败。
try:
    from npwl.oobe import wizard as _oobe_wizard
    csrf.exempt(_oobe_wizard.bp)
except Exception:
    # 正常启动（已有 .env）时 oobe 未挂载，忽略即可
    pass

# 安全HTTP头部中间件
@app.after_request
def add_security_headers(response):
    # 防止XSS攻击
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=(), payment=()'

    # 内容安全策略（CSP）
    # 页面里的 JS/CSS 全部在 static/ 下，所以 script-src 不再需要 'unsafe-inline'
    # （这是这次 UI 改造顺带拿到的安全收益：即使模板里被注入 <script> 也执行不了）。
    # style-src 仍保留 'unsafe-inline'：Cloudflare Turnstile 会往页面里插内联样式。
    #
    # 注意：这里**故意不加 form-action**。
    # OAuth 授权页的表单 POST 之后要 302 跳转到第三方应用的 redirect_uri，
    # 而 Chrome 会把 form-action 应用到这条重定向链上，导致整个授权流程被静默拦死
    # （页面停在原地、按钮卡在"处理中"）。跨站 POST 的防护靠 CSRF token，不靠它。
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        "script-src 'self' https://challenges.cloudflare.com https://challenges.fed.cloudflare.com; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; "
        "font-src 'self'; "
        "frame-src https://challenges.cloudflare.com https://challenges.fed.cloudflare.com; "
        "connect-src 'self' https://challenges.cloudflare.com https://challenges.fed.cloudflare.com; "
        "base-uri 'self'; "
        "frame-ancestors 'none'"
    )

    # 严格传输安全（仅在HTTPS环境下启用）
    if request.is_secure:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'

    # 带 CSRF token 的 HTML 绝对不能被缓存
    # 前面套了 CDN（EdgeOne / Cloudflare）时，一旦缓存了登录页，玩家拿到的是别人的旧 token，
    # 提交就会一直报"CSRF 校验失败"。这里对所有 HTML 明确 no-store。
    # 静态文件（/static/）不动，它们靠文件名上的 ?v= 做缓存失效。
    #
    # 注意这两个头也顺手让浏览器别拿"后退"出来的旧页面去提交：
    # 用户按后退 → 表单是旧的 token → 提交失败，这个提示能少掉一大半投诉。
    if response.mimetype == 'text/html' and not request.path.startswith('/static/'):
        response.headers.setdefault('Cache-Control', 'no-store, must-revalidate')
        response.headers.setdefault('Pragma', 'no-cache')
        response.headers.setdefault('Vary', 'Cookie')

    return response

# 请求日志
# - DEBUG 级别：记录每个请求（默认不开，排查问题时把 LOG_LEVEL 设成 DEBUG 即可）
# - 5xx：无论日志级别都会记一条 error，方便发现线上异常
@app.after_request
def log_request(response):
    status = response.status_code

    if status >= 500:
        log.error("HTTP %s %s -> %s user=%s ip=%s | 500 了，这波是真寄了",
                  request.method, request.path, status,
                  session.get('username', '-'), client_ip())
    elif log.isEnabledFor(logging.DEBUG) and not request.path.startswith('/static/'):
        log.debug("HTTP %s %s -> %s user=%s ip=%s",
                  request.method, request.path, status,
                  session.get('username', '-'), client_ip())

    return response


# 跳转目标指向 127.0.0.1 / localhost 时喊一声
# ------------------------------------------
# 现象：访问 https://你的域名/admin/ 被跳到 http://127.0.0.1/admin。
# 原因：Werkzeug 补斜杠、Flask-Admin 跳首页、登录后回跳这些跳转，Location 是用
#   request.url_root 拼出来的（scheme + Host）。反代把 Host 写成了 127.0.0.1、
#   又没配 TRUST_PROXY_HOPS 让程序从 X-Forwarded-Host 还原域名时，就会拼出这种地址。
# 玩家点了会直接连不上（127.0.0.1 是他自己的电脑），所以这里当错误喊出来。
_LOOPBACK_REDIRECT_WARNED = False


@app.after_request
def _warn_loopback_redirect(response):
    global _LOOPBACK_REDIRECT_WARNED
    location = response.location or ''
    if not location:
        return response
    parts = urlsplit(location)
    host = (parts.hostname or '').lower()
    if host not in ('127.0.0.1', '::1', 'localhost', '0.0.0.0'):
        return response

    # 顺手把它改写成相对地址（/admin/ 这种）。相对地址由浏览器按当前地址栏解析，
    # 所以玩家会被带到真正的域名上，不会跳出站点；也不涉及"信任 X-Forwarded-Host"，
    # 没有 Host 头注入的风险。反代那边该修的还是要修，下面这条 ERROR 会一直提示。
    response.location = urlunsplit(('', '', parts.path or '/', parts.query, parts.fragment))

    if _LOOPBACK_REDIRECT_WARNED:
        return response
    _LOOPBACK_REDIRECT_WARNED = True
    log.error(
        "跳转目标被拼成了 %r（回环地址），玩家点了会连不上（已自动改写成相对地址 %r 兜底）。"
        "根因是反代没把域名传对：request.host=%s X-Forwarded-Host=%r X-Forwarded-Proto=%r "
        "TRUST_PROXY_HOPS=%s。修法（二选一）：① 反代块把那行改成 proxy_set_header Host $host;"
        "（宝塔默认给的是 Host 127.0.0.1）；② 在 .env 里设 TRUST_PROXY_HOPS=1，"
        "并确认反代传了 X-Forwarded-Host $host。改完重启服务，"
        "再 curl -sI https://你的域名/admin | grep -i location 应该看到 https:// 域名 开头的地址",
        location, response.location, request.host,
        request.headers.get('X-Forwarded-Host'),
        request.headers.get('X-Forwarded-Proto'),
        TRUST_PROXY_HOPS,
    )
    return response

# ============================================================
# 内存里的限流 / 计数存储
#
# 这些数据都是"过期就该丢"的，所以统一配一个清理器定期打扫，
# 免得攻击者换着 IP 刷、把进程内存撑爆。
# ============================================================
_login_failures = {}   # (账号小写, IP) -> {'count', 'last', 'locked_until'}
_code_attempts = {}    # email -> {'count', 'last'}
_plugin_rate = {}      # (IP, 接口名) -> [最近一分钟内的请求时间]

_last_prune_ts = 0.0
_last_db_purge_ts = 0.0

def prune_memory_stores(force=False):
    """清理限流用的内存结构（最多每 60 秒执行一次）"""
    global _last_prune_ts, _last_db_purge_ts

    now = datetime.now().timestamp()
    if not force and now - _last_prune_ts < 60:
        return
    _last_prune_ts = now

    # 1) 发信限流：只保留今天的计数
    today = datetime.now().strftime('%Y-%m-%d')
    for key in [k for k, v in _send_code_ip_log.items() if not v or v[0] != today]:
        _send_code_ip_log.pop(key, None)

    # 2) 令牌端点限流：丢掉 60 秒以前的命中
    for key in list(_oauth_token_hits.keys()):
        hits = [t for t in _oauth_token_hits[key] if now - t < 60]
        if hits:
            _oauth_token_hits[key] = hits
        else:
            _oauth_token_hits.pop(key, None)

    # 3) 登录失败计数：锁定已过期、且一小时没动过的删掉
    for key in list(_login_failures.keys()):
        entry = _login_failures[key]
        if entry.get('locked_until', 0) <= now and now - entry.get('last', 0) > 3600:
            _login_failures.pop(key, None)

    # 4) 验证码输错计数：10 分钟没动就删（和验证码有效期一致）
    for key in list(_code_attempts.keys()):
        if now - _code_attempts[key].get('last', 0) > 600:
            _code_attempts.pop(key, None)

    # 5) MC 插件接口限流：只留最近一分钟的命中
    for key in list(_plugin_rate.keys()):
        hits = [t for t in _plugin_rate[key] if now - t < 60]
        if hits:
            _plugin_rate[key] = hits
        else:
            _plugin_rate.pop(key, None)

    # 5) 兜底：任何一张表超过 5 万条就整体清空（正常情况到不了）
    for store in (_send_code_ip_log, _oauth_token_hits, _login_failures, _code_attempts):
        if len(store) > 50000:
            store.clear()

    # 6) 数据库里的过期记录（验证码、OAuth 授权码/令牌）每小时清一次。
    #    以前只在启动时清一次，长期运行的进程会一直往表里堆。
    if now - _last_db_purge_ts > 3600:
        _last_db_purge_ts = now
        try:
            if has_app_context():
                purge_expired_verification_codes()
        except Exception as e:
            log.warning("定期清理数据库失败: %s（下次再扫）", e)

# ---- 反向代理配置自检（只喊话，不改行为）----
# 线上最容易踩的坑不是代码写错，是反代的头没被还原：要么 .env 里忘了写
# TRUST_PROXY_HOPS，要么代理层数填少了（Nginx 前面还有一层 WAF/宝塔反代）。
# 这两种情况下 Flask 都会认为自己在 http 上、客户端 IP 是本机地址，外部只看到
# "某个跳转变成了 http://" 或者"日志里全是 127.0.0.1"，很难往这上面想。
#
# 实际连带影响：
#   - request.is_secure 恒为 False（会话 Cookie 的 Secure 只能靠 .env 硬配）
#   - request.remote_addr 是代理地址，按 IP 的登录锁定和发信上限全站共用一个桶，
#     一个人就能把所有人锁住 / 把当天发信额度打满
#   - Turnstile 上报的 remoteip 是代理 IP，IP 校验形同虚设
#   - url_for(_external=True) 生成 http:// 链接，邮件里点开就是明文
#
# 所以这里在第一个请求上把「收到的代理头 + 当前 hops + 最终 remote_addr」打出来一次，
# 然后闭嘴（不刷屏）。配对了则完全静默。
_PROXY_CONFIG_WARNED = False
# 只提示一次"你在 https 上但没开 Secure cookie"，别每个请求刷屏
_COOKIE_SECURE_HINTED = False


def _check_proxy_config():
    global _PROXY_CONFIG_WARNED
    if _PROXY_CONFIG_WARNED:
        return
    addr = request.remote_addr or ''
    forwarded_for = request.headers.get('X-Forwarded-For') or ''
    forwarded_proto = (request.headers.get('X-Forwarded-Proto') or '').strip()
    real_ip = request.headers.get('X-Real-IP') or ''
    has_proxy_headers = bool(forwarded_for or forwarded_proto or real_ip)

    # 配了「CDN 指名头」时先看这个头：它才是这一套里真正的 IP 来源
    cdn_header = (CLIENT_IP_HEADER or '').strip()
    cdn_value = (request.headers.get(cdn_header) or '') if cdn_header else ''
    if cdn_header:
        if not cdn_value:
            if addr in ('127.0.0.1', '::1', 'localhost'):
                _PROXY_CONFIG_WARNED = True
                log.warning(
                    "配了 CLIENT_IP_HEADER=%s，但这次请求里没有这个头（remote_addr=%s）。"
                    "要么 CDN 没把它传到源站（去 EdgeOne/Cloudflare 控制台确认「回源请求头」），"
                    "要么 NGINX 里又用 proxy_set_header 把它覆盖掉了",
                    cdn_header, addr)
                return
        elif _CdnClientIp._first_ip(cdn_value) is None:
            _PROXY_CONFIG_WARNED = True
            log.warning(
                "CLIENT_IP_HEADER=%s 的值解析不出合法 IP：%r。"
                "先按没配置处理（会退回按 X-Forwarded-For 数跳）",
                cdn_header, cdn_value[:120])
            return
        elif not forwarded_proto:
            _PROXY_CONFIG_WARNED = True
            log.warning(
                "客户端 IP 已经取对（%s，来自 %s），但上游没传 X-Forwarded-Proto，"
                "Flask 会一直以为自己在 http 上：跳转、邮件链接都会掉成明文。"
                "给反代块补上 proxy_set_header X-Forwarded-Proto $scheme;，"
                "或 .env 里加 TRUST_PROXY_HTTPS=true 再重启",
                addr, cdn_header)
            return

    # 反代传了域名、但应用认为自己是别的域名：
    # HTTPS 下 Flask-WTF 会校验 Referer 是否同源（WTF_CSRF_SSL_STRICT，默认开），
    # host 对不上就**每次提交都报 CSRF 失败**（description 是
    # "The referrer does not match the host."）。这是最容易被当成"代码坏了"的一个坑。
    xfh = (request.headers.get('X-Forwarded-Host') or '').strip()
    if xfh and xfh != request.host:
        _PROXY_CONFIG_WARNED = True
        log.warning(
            "反代说域名是 %r，但应用认为自己是 %r。HTTPS 下 Flask-WTF 会检查 Referer 是否同源，"
            "对不上就会每次提交都报 CSRF 失败（The referrer does not match the host.）。"
            "两条修法选一条：① 反代块里把那行改成 proxy_set_header Host $host;"
            "（现在多半写成了 127.0.0.1）；② 在 .env 里设 TRUST_PROXY_HOPS=1，"
            "让程序从 X-Forwarded-Host 还原域名（反代得先传 X-Forwarded-Host $host）",
            xfh, request.host)
        return

    if addr in ('127.0.0.1', '::1', 'localhost'):
        # 拿到回环地址：说明上游就在本机，但 IP 没被还原成真实客户端。
        # 没有任何代理头 = 本地直接跑 app.py 调试，正常；有代理头 = 配置有问题。
        _PROXY_CONFIG_WARNED = True
        if has_proxy_headers:
            log.warning(
                "客户端 IP 没被还原：request.remote_addr=%s，但请求带着代理头"
                "（X-Forwarded-For=%r X-Real-IP=%r X-Forwarded-Proto=%r），当前 TRUST_PROXY_HOPS=%s。"
                "四种可能：① .env 改完没重启（这个值只在启动时读一次）；"
                "② 代理层数填少了——Nginx 前面还有一层 WAF/反代的话要再加 1；"
                "③ 上游只传了 X-Real-IP 没传 X-Forwarded-For（新版代码会自动兜底；"
                "还看到这条说明线上跑的是旧版 app.py，重新部署）；"
                "④ 前面是 EdgeOne / Cloudflare 这类 CDN：它们的 X-Forwarded-For 里往往只有"
                "CDN 节点自己的 IP（%r 这种），数跳数永远算不对 —— 改成"
                "CLIENT_IP_HEADER=EO-Connecting-IP（Cloudflare 用 CF-Connecting-IP）。"
                "没修好之前，所有玩家的登录锁定和每天发信额度是全站共用一个桶，"
                "一个人就能把所有人锁住、把当天验证码额度打满",
                addr, forwarded_for, real_ip, forwarded_proto, TRUST_PROXY_HOPS,
                forwarded_for.split(',')[0].strip() if forwarded_for else '',
            )
        else:
            log.debug("request.remote_addr=%s 且没有任何代理头：按本地直连处理（调试环境正常）", addr)
        return

    if TRUST_PROXY_HOPS > 0 and not forwarded_proto and not request.is_secure:
        _PROXY_CONFIG_WARNED = True
        log.warning(
            "上游没传 X-Forwarded-Proto（IP 已还原成 %s），Flask 会一直以为自己在 http 上："
            "跳转、邮件链接都会掉成明文。两条路选一条："
            "① 给真正在用的那个反代块补上 proxy_set_header X-Forwarded-Proto $scheme;；"
            "② 在 .env 里加 TRUST_PROXY_HTTPS=true 然后重启（生产站 TLS 在上游终止时用）。",
            addr,
        )
        return

    if forwarded_proto.lower() == 'https' and not request.is_secure:
        _PROXY_CONFIG_WARNED = True
        log.warning(
            "反代已经声明 https（X-Forwarded-Proto=https），但 Flask 仍认为自己跑在 http 上"
            "（当前 TRUST_PROXY_HOPS=%s）。改完 .env 记得重启；"
            "如果 Nginx 的 $scheme 是 http（TLS 在上一层终止），要把 X-Forwarded-Proto 写成 https。"
            "否则生成的绝对链接会是 http://，OAuth/邮件里的地址都会掉到明文",
            TRUST_PROXY_HOPS,
        )


@app.before_request
def _before_request_hardening():
    global _COOKIE_SECURE_HINTED

    # 1) 顺便定期打扫内存计数
    prune_memory_stores()

    # 1.5) 反代配置自检：只在第一个请求喊一次，配对了就完全静默
    _check_proxy_config()

    # 2) 会话 Cookie 的 Secure 标记：**只认 .env，不按请求临时改**。
    #
    #    以前这里是 if request.is_secure: app.config['SESSION_COOKIE_SECURE'] = True，
    #    也就是"只要有一个请求看起来是 https，就把全进程的 cookie 都改成 Secure"。
    #    这在"CDN 回源是 http、又开了 TRUST_PROXY_HTTPS=true"的组合下会出事：
    #    程序把请求当成 https -> cookie 带上 Secure -> 玩家从 http 进来时浏览器直接丢掉
    #    -> 每次提交都是"CSRF session token missing"（线上踩过）。
    #    而且它是进程级全局变量，被某个请求翻成 True 之后，后面所有请求都跟着变，
    #    排查起来极其反直觉。所以改成：只认 .env 的值，这里最多提示一句。
    if request.is_secure and not app.config.get('SESSION_COOKIE_SECURE') and not _COOKIE_SECURE_HINTED:
        _COOKIE_SECURE_HINTED = True
        log.info(
            "当前请求是 HTTPS，但 SESSION_COOKIE_SECURE 没开（cookie 不会带 Secure 标记）。"
            "站点 100%% 走 HTTPS 的话，建议 .env 设 SESSION_COOKIE_SECURE=True；"
            "**先确认 http 能 301 到 https**，否则 http 用户会登录不上/一直 CSRF 失败"
        )

# CSRF 校验失败处理
# 前端（注册页）是用 fetch 请求 /send_verification 的，
# 如果直接返回 Flask-WTF 默认的 HTML 错误页，前端会解析失败、只能提示"网络错误"。
#
# 这个处理函数也是排查"上线后一直 CSRF 失败"的唯一线索，所以把关键上下文都打进日志：
#   reason 会明确是"没有 token"（页面被缓存/表单没带）还是"session token 缺失"
#   （= 浏览器根本没把 session cookie 存住，多半是 Host/Secure/Domain 对不上）
@app.errorhandler(CSRFError)
def handle_csrf_error(e):
    reason = (getattr(e, 'description', '') or '').strip()
    cookie_names = sorted(request.cookies.keys())
    has_session_cookie = any(name.startswith('session') for name in cookie_names)
    log.warning(
        "CSRF 校验失败 | reason=%s | host=%s xfh=%r xff=%r proto=%r secure=%s "
        "| 带 session cookie=%s 所有 cookie=%s | 路径=%s",
        reason or '(空)',
        request.host,
        request.headers.get('X-Forwarded-Host'),
        request.headers.get('X-Forwarded-For'),
        request.headers.get('X-Forwarded-Proto'),
        request.is_secure,
        has_session_cookie,
        ','.join(cookie_names) or '(无)',
        request.path,
    )
    if not has_session_cookie:
        log.warning(
            "上一条 CSRF 失败是「浏览器没带 session cookie」。按顺序查："
            "① 是不是在用 http:// 访问（SESSION_COOKIE_SECURE=True 时 http 下 cookie 会被丢掉，"
            "给 Nginx 加一段 80 → 443 的 301）；"
            "② 反代有没有把 Host 写成 127.0.0.1 又没传 X-Forwarded-Host"
            "（那样 cookie 会种到 127.0.0.1 上，浏览器访问域名时永远不会发回来）——"
            "反代块里应该是 proxy_set_header Host $host; 加 proxy_set_header X-Forwarded-Host $host;；"
            "③ 浏览器/插件/隐私模式拦了这个站点的 cookie。"
            "现在 request.host=%s，它必须等于玩家地址栏里的域名",
            request.host,
        )
    if request.path == '/send_verification':
        return {"success": False, "message": "页面已过期，请刷新页面后重试"}, 400
    return render_template(
        "login.html",
        site_key=TURNSTILE_SITE_KEY,
        error="页面已过期（CSRF 校验失败），请刷新页面后重新提交；"
              "如果反复出现，先清掉本站 Cookie 再打开一次",
    ), 400

# SQLite 数据库配置
# 需要跑测试或换库时，可以用 DATABASE_URL 环境变量覆盖，不必改代码
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'sqlite:///users.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
SQLITE_SETTINGS = sqlite_settings_from_env()
if app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = sqlite_engine_options(SQLITE_SETTINGS)
db.init_app(app)
SQLITE_STATUS = configure_sqlite(app, db, SQLITE_SETTINGS, log=log)

# MCSManager API配置（建议通过环境变量设置）
MCSMANAGER_API_URL = os.environ.get('MCSMANAGER_API_URL', 'http://localhost:23333/api/protected_instance/command')
MCSMANAGER_INSTANCE_UUID = os.environ.get('MCSMANAGER_INSTANCE_UUID', 'your_instance_uuid')
MCSMANAGER_DAEMON_ID = os.environ.get('MCSMANAGER_DAEMON_ID', 'your_daemon_id')
MCSMANAGER_API_KEY = os.environ.get('MCSMANAGER_API_KEY', 'your_api_key')

# MC 服务端插件接入（插件源码在 mc-plugins/whitelist，协议见 docs/plugin-api.md）
# 装了白名单插件的 MC 服务器用这把 Key 来拉整张名单、查单个玩家。
# 不配 = 插件接口整体关闭（网站其他功能不受影响）；
# 配了但不到 16 位也当作没配：随手填个 123 等于把整张白名单挂到公网上。
PLUGIN_API_KEY = os.environ.get('PLUGIN_API_KEY', '').strip()
PLUGIN_API_VERSION = 1

# 白名单怎么下发到 MC 服务器：
#   mcsm   = 老办法：改 MC ID 时调 MCSManager 的 API 发 whitelist 命令
#   plugin = 新办法：什么都不发，MC 服务端插件自己来拉名单（配了 PLUGIN_API_KEY 就默认这个）
# 显式写 WHITELIST_MODE 则以它为准。
WHITELIST_MODE = (os.environ.get('WHITELIST_MODE', '').strip().lower()
                  or ('plugin' if os.environ.get('PLUGIN_API_KEY', '').strip() else 'mcsm'))
if WHITELIST_MODE not in ('mcsm', 'plugin'):
    log.warning("WHITELIST_MODE=%r 看不懂，按 mcsm 处理（可选值：mcsm / plugin）", WHITELIST_MODE)
    WHITELIST_MODE = 'mcsm'

# 邮箱配置
SMTP_SERVER = os.environ.get('SMTP_SERVER', 'smtp.gmail.com')
SMTP_PORT = env_int('SMTP_PORT', 587)
SMTP_USERNAME = os.environ.get('SMTP_USERNAME', 'your_email@gmail.com')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', 'your_app_password')
FROM_EMAIL = os.environ.get('FROM_EMAIL', 'your_email@gmail.com')
VERIFICATION_CODE_EXPIRY = 10  # 验证码有效期（分钟）

# .env 里很容易把注释写在值后面（SMTP_PASSWORD=xxxx邮箱授权码），
# 于是中文被当成密码的一部分，登录邮件服务器会报 'ascii' codec / 535 认证失败。
# 这里启动时先吵一声，省得等到玩家收不到验证码才发现。
for _cred_name in ('SMTP_SERVER', 'SMTP_USERNAME', 'SMTP_PASSWORD', 'FROM_EMAIL'):
    _cred_value = os.environ.get(_cred_name, '')
    if _cred_value and not _cred_value.isascii():
        log.warning("%s 里混进了中文/非 ASCII 字符，多半是注释写在了值后面"
                    "（要写成单独一行），否则邮件会发不出去", _cred_name)

# 首页三个入口卡（交流群 / 文档 / 邮件工单）以及申诉、导航地址：来自 frontend.json。
# 没配置的会显示成"还没配置"，不会变成一个点进去是死链的按钮。
COMMUNITY_URL = FRONTEND_LINKS['community']
DOCS_URL = FRONTEND_LINKS['docs']
SUPPORT_EMAIL = FRONTEND_LINKS['support_email']
APPEAL_URL = FRONTEND_LINKS['appeal']
SITE_HOME_URL = FRONTEND_LINKS['site_home'].rstrip('/')
WIKI_URL = FRONTEND_LINKS['wiki'].rstrip('/')

# ---- 使用 Microsoft 账号登录（本站作为 OAuth2 / OIDC 客户端）----
# 在 Azure Portal 注册应用后，把 Application (client) ID / 客户端密钥填进来。
# 不填 = 登录页不显示按钮、相关路由直接跳回登录页。
MS_CLIENT_ID = os.environ.get('MS_CLIENT_ID', '').strip()
MS_CLIENT_SECRET = os.environ.get('MS_CLIENT_SECRET', '').strip()
# 允许登录的账号类型：
#   common        = 个人 Microsoft 账号 + 工作/学校账号（默认）
#   organizations = 仅工作/学校账号
#   consumers     = 仅个人 Microsoft 账号
#   也可以直接填一个租户 ID（只允许该组织）
MS_TENANT = os.environ.get('MS_TENANT', 'common').strip() or 'common'
# 回调地址；不填就按当前请求自动生成（反代下要确保 scheme/host 被正确还原）
MS_REDIRECT_URI = os.environ.get('MS_REDIRECT_URI', '').strip()
# 第一次用 Microsoft 登录时是否自动建站内账号（关掉则只允许已有账号登录）
MS_AUTO_CREATE = os.environ.get('MS_AUTO_CREATE', 'True').lower() == 'true'
# 是否允许"邮箱相同"时把 Microsoft 身份绑到已有账号上
MS_LINK_BY_EMAIL = os.environ.get('MS_LINK_BY_EMAIL', 'True').lower() == 'true'
# 显式开关：true/false；不写就按"两个密钥都配了"自动判断
_ms_flag = os.environ.get('MS_LOGIN_ENABLED', '').strip().lower()
if _ms_flag in ('true', 'false'):
    MS_LOGIN_ENABLED = (_ms_flag == 'true')
else:
    MS_LOGIN_ENABLED = bool(MS_CLIENT_ID and MS_CLIENT_SECRET)
# 开关打开了但密钥不全，等于没开（并在启动日志里警告）
MS_LOGIN_ENABLED = MS_LOGIN_ENABLED and bool(MS_CLIENT_ID and MS_CLIENT_SECRET)

# 条款页顶部的"最后更新"日期。改了 rules 文案记得同步改 frontend.json。
RULES_UPDATED = FRONTEND_CONFIG['rules_updated']

# 模板全局：{{ t('key') }}，以及名称/Logo 等 env 友好变量。
app.jinja_env.globals['t'] = t

@app.context_processor
def inject_site_config():
    """把站点级配置注入所有模板，省得每个路由都传一遍"""
    return {
        'community_url': COMMUNITY_URL,
        'docs_url': DOCS_URL,
        # 工单默认发到系统发信邮箱，一般都有人看
        'support_email': SUPPORT_EMAIL or FROM_EMAIL,
        # CSS/JS 的缓存版本号（见下面的 STATIC_VERSION）
        'static_version': STATIC_VERSION,
        # 页头导航：frontend.json 的 nav 数组（可按请求高亮当前项）
        'nav_items': nav_for_request(FRONTEND_CONFIG['nav'], request.path),
        # 旧模板/自定义模板可能还引用的两个地址（由 frontend.links 提供）
        'site_home_url': SITE_HOME_URL,
        'wiki_url': WIKI_URL,
        # 登录页是否显示「使用 Microsoft 登录」按钮
        'ms_login_enabled': MS_LOGIN_ENABLED,
        'site_name': SITE_NAME,
        'site_name_en': SITE_NAME_EN,
        'site_tagline': SITE_TAGLINE,
        'site_logo': SITE_LOGO,
        'site_language': SITE_LANGUAGE,
        'site_mascot': FRONTEND_CONFIG['mascot'],
    }

# 静态资源版本号：取 app.css / app.js 的修改时间。
# 这样改了前端文件之后，浏览器的旧缓存会自动失效，不用教用户去按 Ctrl+F5。
def _compute_static_version():
    try:
        latest = 0.0
        for rel in ('css/app.css', 'js/app.js'):
            path = os.path.join(app.static_folder, *rel.split('/'))
            latest = max(latest, os.path.getmtime(path))
        return str(int(latest))
    except Exception:
        return '1'

STATIC_VERSION = _compute_static_version()

# 登录失败时用来"陪跑"一次哈希校验的假密码哈希。
# 用户不存在时也照样跑一遍 check_password_hash，避免通过响应快慢判断用户名是否存在。
DUMMY_PASSWORD_HASH = generate_password_hash('dummy-password-for-timing-equalization')

# OAUTH_ISSUER 必须写成完整 URL（含 https://），否则第三方客户端会拒绝发现文档
_oauth_issuer_env = os.environ.get('OAUTH_ISSUER', '').strip()
if _oauth_issuer_env and '://' not in _oauth_issuer_env:
    log.warning(
        "OAUTH_ISSUER=%r 缺少协议头，已自动按 https:// 处理；"
        "建议在 .env 里改成完整地址，例如 https://你的域名",
        _oauth_issuer_env,
    )


def send_whitelist_command(mc_id, action):
    """
    向MCSManager API发送白名单操作命令
    :param mc_id: Minecraft ID
    :param action: 'add' 或 'remove'
    :return: 成功返回True，失败返回False
    """
    try:
        # 验证MC ID格式
        if not re.match(r'^[A-Za-z0-9_]{1,16}$', mc_id):
            return False

        command = f"whitelist {action} {mc_id}"
        params = {
            "uuid": MCSMANAGER_INSTANCE_UUID,
            "daemonId": MCSMANAGER_DAEMON_ID,
            "apikey": MCSMANAGER_API_KEY,
            "command": command
        }

        response = requests.get(MCSMANAGER_API_URL, params=params, timeout=3)

        # 检查HTTP状态码
        if response.status_code != 200:
            return False

        # 检查返回JSON状态
        result = response.json()
        if result.get('status') != 200:
            return False

        return True

    except Exception as e:
        log.error("MCSManager API 调用失败: %s（它可能睡着了）", e)
        return False

# ---------------------------------------------------------------- 封禁 / 解封
def _user_mc_ids(user):
    """账号名下的 MC ID 列表（去掉空槽）"""
    return [mc for mc in (user.mc_id1, user.mc_id2) if mc]


def _remove_ids_from_server(mc_ids):
    """把一批 MC ID 从服务器白名单里移掉，返回失败清单。

    插件模式下不需要发命令（插件拉的是 _whitelist_snapshot，封禁用户已被跳过），
    所以直接返回空清单；mcsm 模式则逐条发 whitelist remove。
    """
    errors = []
    if WHITELIST_MODE == 'plugin':
        return errors
    for mc_id in mc_ids:
        if not send_whitelist_command(mc_id, 'remove') and not OUT_SERVER:
            errors.append(mc_id)
    return errors


def ban_user(user, by_admin):
    """封禁：把账号名下所有 MC ID 移出白名单（绑定保留、首页照常显示），
    并禁止再调整绑定。真正的"移出白名单"由 _whitelist_snapshot 跳过封禁用户实现，
    这里只负责改标志位 + 尽力下发 remove 命令（mcsm 模式）。

    注意：不 commit，由调用方统一提交；不 bump session_version，
    这样被封的人下次刷新主页就能直接看到封禁通知，而不是被莫名踢下线。
    """
    mc_ids = _user_mc_ids(user)
    errors = _remove_ids_from_server(mc_ids)
    user.banned = True
    user.banned_at = datetime.now()
    user.banned_by = by_admin
    if errors:
        log.error("封禁 %s 时，以下 MC ID 从服务器白名单移除失败（已记录在案，请人工核对）: %s",
                  user.username, ', '.join(errors))
    audit('封禁用户', user=user.username, by=by_admin, mc_ids=mc_ids, ip=client_ip())


def unban_user(user, by_admin):
    """解封：把账号名下所有 MC ID 解绑（清空），并放开权限。"""
    mc_ids = _user_mc_ids(user)
    errors = _remove_ids_from_server(mc_ids)
    user.mc_id1 = None
    user.mc_id2 = None
    user.banned = False
    user.banned_at = None
    user.banned_by = None
    if errors:
        log.error("解封 %s 时，以下 MC ID 从服务器白名单移除失败: %s",
                  user.username, ', '.join(errors))
    audit('解封用户', user=user.username, by=by_admin, mc_ids=mc_ids, ip=client_ip())

# ---------------------------------------------------------------- 登录失败限流
def _login_key(username):
    """失败计数按 (账号, IP) 分开算：换 IP 不能绕过，别人也锁不到你"""
    return ((username or '').strip().lower(), request.remote_addr or 'unknown')

def login_locked_seconds(username):
    """还要锁多少秒；0 表示没锁"""
    entry = _login_failures.get(_login_key(username))
    if not entry:
        return 0
    return max(0, int(entry.get('locked_until', 0) - datetime.now().timestamp()))

def record_login_failure(username):
    now = datetime.now().timestamp()
    entry = _login_failures.setdefault(
        _login_key(username), {'count': 0, 'last': now, 'locked_until': 0})
    entry['count'] += 1
    entry['last'] = now
    if entry['count'] >= LOGIN_MAX_FAILURES:
        # 错到 2 倍阈值就锁久一点，挡住持续撞库
        lock = LOGIN_HARD_LOCK_SECONDS if entry['count'] >= LOGIN_MAX_FAILURES * 2 else LOGIN_LOCK_SECONDS
        entry['locked_until'] = now + lock

def clear_login_failures(username):
    _login_failures.pop(_login_key(username), None)

# ---------------------------------------------------------------- 验证码尝试次数
def code_attempts_exceeded(email):
    entry = _code_attempts.get(email)
    return bool(entry and entry.get('count', 0) >= MAX_CODE_ATTEMPTS)

def record_code_failure(email):
    """记一次验证码输错；达到上限就把这个邮箱所有未用验证码作废"""
    now = datetime.now().timestamp()
    entry = _code_attempts.setdefault(email, {'count': 0, 'last': now})
    entry['count'] += 1
    entry['last'] = now

    if entry['count'] >= MAX_CODE_ATTEMPTS:
        # 作废该邮箱所有还没用的验证码，逼用户重新获取（重新获取有 60 秒冷却）
        EmailVerification.query.filter_by(email=email, used=False).update(
            {'used': True}, synchronize_session=False)
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            log.warning("作废验证码失败: %s", e)

    return entry['count']

def clear_code_attempts(email):
    _code_attempts.pop(email, None)

def _clear_session():
    """清掉所有登录相关的 session 键"""
    for key in ("username", "role", "last_activity", "sv", "login_at"):
        session.pop(key, None)

def current_user_or_none():
    """校验当前会话是否仍然有效

    检查四件事，缺一不可：
      1. 是不是登录过
      2. 账号还在不在
      3. 会话版本对不对（改过密码后，别处的旧会话立刻失效）
      4. 有没有超时（不活动超时 + 绝对有效期）

    :return: (user, None) 有效；(None, 原因) 无效
    """
    if "username" not in session:
        return None, "not_logged_in"

    user = User.query.filter_by(username=session["username"]).first()
    if not user:
        _clear_session()
        return None, "user_gone"

    if session.get("sv", 0) != (user.session_version or 0):
        _clear_session()
        return None, "stale_version"

    now = datetime.now().timestamp()

    last_activity = session.get("last_activity")
    if last_activity and now - last_activity > SESSION_INACTIVITY_SECONDS:
        _clear_session()
        return None, "idle_timeout"

    # 绝对有效期：一直被使用也不会无限续期。老会话没有 login_at 的，从现在开始算
    login_at = session.get("login_at")
    if login_at is None:
        session["login_at"] = now
    elif now - login_at > SESSION_MAX_AGE_SECONDS:
        _clear_session()
        return None, "expired"

    session["last_activity"] = now
    return user, None

def login_required(f):
    """装饰器：确保用户已登录且会话有效"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user, _reason = current_user_or_none()
        if user is None:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    """装饰器：确保当前会话是管理员（给后台专用的操作接口用）"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user, _reason = current_user_or_none()
        if user is None or user.role != 'admin':
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function

def generate_verification_code():
    """生成6位数字验证码"""
    return ''.join(random.choices(string.digits, k=6))

def send_mail(to_email, subject, body):
    """发送纯文本邮件（自动按端口选加密方式，超时防止阻塞）

    不同邮箱服务商支持的端口不一样，这里按端口自动适配：
      · 465  -> 一上来就加密（SMTPS / SSL），163、QQ 邮箱常用
      · 其他 -> 先明文连接，服务器支持 STARTTLS 就升级（587、25 常用）

    :param to_email: 收件人邮箱
    :param subject: 邮件标题
    :param body: 邮件正文
    :return: 成功返回True，失败返回False
    """
    server = None
    try:
        msg = MIMEMultipart()
        msg['From'] = FROM_EMAIL
        msg['To'] = to_email
        # 主题必须做 RFC 2047 编码：直接塞中文会在 sendmail 时抛
        # 'ascii' codec can't encode characters，邮件根本发不出去
        msg['Subject'] = Header(subject, 'utf-8')
        msg.attach(MIMEText(body, 'plain', 'utf-8'))

        if SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT, timeout=10)
        else:
            server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=10)
        server.ehlo()

        # 587/25：只有服务器宣称支持 STARTTLS 才升级，否则直接发（163 的 587 会卡住）
        if SMTP_PORT != 465 and server.has_extn('starttls'):
            server.starttls()
            server.ehlo()

        server.login(SMTP_USERNAME, SMTP_PASSWORD)
        server.sendmail(FROM_EMAIL, to_email, msg.as_string())

        log.info("邮件发送成功: %s（已飞走）", mask_email(to_email))
        return True
    except Exception as e:
        log.error("邮件发送失败 (%s): %s（看看 SMTP 授权码和今日额度；163 请用端口 465）",
                  mask_email(to_email), e)
        return False
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass

def send_verification_email(to_email, code):
    """发送验证码邮件"""
    body = t('email.verification_body', code=code, minutes=VERIFICATION_CODE_EXPIRY)
    return send_mail(to_email, t('email.verification_subject'), body)

def validate_email_format(email):
    """验证邮箱格式"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

def check_verification_code(code, email):
    """校验验证码是否有效（只校验，不消费）

    验证码在业务真正成功之后才通过 consume_verification_code 标记为已使用，
    这样注册/改密中途失败时用户不会白白浪费一个验证码。
    """
    verification = EmailVerification.query.filter_by(
        email=email,
        code=code,
        used=False
    ).order_by(EmailVerification.id.desc()).first()

    if not verification:
        return False

    # 检查是否过期
    if datetime.now() > verification.expires_at:
        return False

    return True

def consume_verification_code(code, email):
    """把验证码标记为已使用（不 commit，由调用方和业务改动一起提交）"""
    verification = EmailVerification.query.filter_by(
        email=email,
        code=code,
        used=False
    ).order_by(EmailVerification.id.desc()).first()

    if verification:
        verification.used = True
        return True
    return False

def purge_expired_verification_codes():
    """清理过期的验证码和 OAuth 记录，避免表无限增长"""
    try:
        cutoff = datetime.now() - timedelta(days=1)
        deleted = EmailVerification.query.filter(
            EmailVerification.expires_at < cutoff
        ).delete(synchronize_session=False)

        # OAuth 的授权码和令牌同样会越积越多：
        # 授权码 1 天后、令牌 30 天后（以过期时间为准）就可以删了
        old_codes = OAuthAuthorizationCode.query.filter(
            OAuthAuthorizationCode.expires_at < cutoff
        ).delete(synchronize_session=False)

        old_tokens = OAuthToken.query.filter(
            OAuthToken.expires_at < datetime.now() - timedelta(days=30)
        ).delete(synchronize_session=False)

        db.session.commit()
        if deleted or old_codes or old_tokens:
            log.info("已清理过期记录：验证码 %s 条、授权码 %s 条、令牌 %s 条（扫地完成）", deleted, old_codes, old_tokens)
    except Exception as e:
        db.session.rollback()
        log.warning("清理过期记录失败: %s", e)

# 简易的按 IP 发信次数记录（进程内，重启后清零；作用是挡住脚本批量刷信）
_send_code_ip_log = {}

def send_code_allowed(email):
    """判断该邮箱现在能不能再发验证码

    :return: (是否允许, 不允许时的提示语)
    """
    now = datetime.now()

    # 1) 同一邮箱的冷却时间
    recent = EmailVerification.query.filter(
        EmailVerification.email == email,
        EmailVerification.created_at > now - timedelta(seconds=SEND_CODE_COOLDOWN_SECONDS),
    ).first()
    if recent:
        return False, f"验证码已发送，请 {SEND_CODE_COOLDOWN_SECONDS} 秒后再试"

    # 2) 同一 IP 每天的总次数
    client_ip = request.remote_addr or 'unknown'
    day_key = now.strftime('%Y-%m-%d')
    entry = _send_code_ip_log.get(client_ip)
    if not entry or entry[0] != day_key:
        entry = [day_key, 0]
        _send_code_ip_log[client_ip] = entry
    if entry[1] >= SEND_CODE_DAILY_LIMIT_PER_IP:
        return False, "今日发送次数过多，请明天再试"

    return True, None

def record_send_code_attempt():
    """记录一次成功的发信（用于单 IP 日上限）"""
    client_ip = request.remote_addr or 'unknown'
    day_key = datetime.now().strftime('%Y-%m-%d')
    entry = _send_code_ip_log.get(client_ip)
    if not entry or entry[0] != day_key:
        _send_code_ip_log[client_ip] = [day_key, 1]
    else:
        entry[1] += 1

# Turnstile 没通过时给用户看的话。
# 原则：告诉用户"发生了什么、下一步做什么"，而不是一句干巴巴的"验证失败"。
# （Steam 那种语气：先说现象，再说怎么办）
TURNSTILE_MESSAGES = {
    'no_response': '您对Cloudflare Turnstile的验证似乎无反应，请再试一次。',
    'expired': '您的人机验证已过期或者已经被使用过了，请重新点一次验证再提交。',
    'invalid': '人机验证没通过，请重新验证一次再提交。',
    'service_down': '暂时连不上人机验证服务（Cloudflare），请检查网络后重试。',
    'action_mismatch': '验证信息和当前页面配不上，请刷新页面后重试；一直这样的话请联系管理员。',
    'hostname_mismatch': '当前访问的域名不在人机验证白名单里，请联系管理员。',
    'not_configured': '站点的人机验证还没配置好，暂时无法登录，请联系管理员。',
}

# Cloudflare 官方测试（Dummy）密钥：siteverify 只回固定结果，**不带 action / hostname**，
# 所以本地拿它调试时，下面那两个校验一定对不上（日志会显示"实际=None"）。
# 识别到这里就跳过 action / hostname 校验，免得本地测试被自己挡在门外。
# 参考 https://developers.cloudflare.com/turnstile/troubleshooting/testing/
#   site key 1x00000000000000000000AA + secret 1x0000000000000000000000000000000AA = 永远通过
_TURNSTILE_DUMMY_SECRETS = {
    '1x0000000000000000000000000000000AA',  # 永远通过
    '2x0000000000000000000000000000000AA',  # 永远失败
    '3x0000000000000000000000000000000AA',  # token 已被使用
}
_TURNSTILE_DUMMY_WARNED = False


def _is_dummy_turnstile_secret(secret):
    return (secret or '').strip() in _TURNSTILE_DUMMY_SECRETS

def verify_turnstile(token, expected_action=None):
    """验证Cloudflare Turnstile token（canonical siteverify）

    Args:
        token: Turnstile验证token（来自表单字段 cf-turnstile-response）
        expected_action: 该接口期望的稳定 action（如 'login'/'signup'），None则跳过action校验

    Returns:
        (是否通过, 未通过时给用户看的提示语)。通过时第二项是空字符串。
    """
    if TURNSTILE_DISABLED:
        log.warning("TURNSTILE_DISABLED=true，所有人机验证都被跳过（现在等于开门放羊，测完记得关）")
        return True, ''

    if not TURNSTILE_SECRET_KEY:
        # 以前这里是 fail-open（静默放行），一次部署疏忽等于全站没有验证。
        # 现在 fail-closed：拒绝，并明确告诉用户是"没配置"而不是"你操作错了"。
        log.error("未配置 TURNSTILE_SECRET_KEY 且没有 TURNSTILE_DISABLED=true，拒绝放行（fail-closed：宁可全拒也不放羊）")
        return False, TURNSTILE_MESSAGES['not_configured']

    # token 为空或超长：最常见的原因是组件没加载出来、用户没点完，或者提交太快
    if not token or len(token) > 2048:
        log.warning("Turnstile token 无效（长度 %s） ip=%s", len(token or ''), client_ip())
        return False, TURNSTILE_MESSAGES['no_response']

    try:
        # 向Cloudflare API发送验证请求
        url = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
        data = {
            "secret": TURNSTILE_SECRET_KEY,
            "response": token,
            "remoteip": request.remote_addr,  # 记录客户端IP，防止token跨站复用
        }

        response = requests.post(url, data=data, timeout=5)
        result = response.json()
    except requests.RequestException as e:
        # 连不上 Cloudflare：让用户"稍后再试"，别让他以为是自己的操作错了
        log.error("Turnstile 请求失败: %s", e)
        return False, TURNSTILE_MESSAGES['service_down']
    except ValueError as e:
        log.error("Turnstile 返回内容无法解析: %s", e)
        return False, TURNSTILE_MESSAGES['service_down']

    if not result.get("success"):
        codes = result.get('error-codes') or []
        log.warning("Turnstile 验证失败: %s ip=%s", result, client_ip())
        # timeout-or-duplicate = 超时或已经用过一次（刷新/重复提交很常见）
        if 'timeout-or-duplicate' in codes:
            return False, TURNSTILE_MESSAGES['expired']
        if 'missing-input-response' in codes:
            return False, TURNSTILE_MESSAGES['no_response']
        return False, TURNSTILE_MESSAGES['invalid']

    # 官方测试（Dummy）密钥：返回里没有 action / hostname，直接放行（只用于本地调试）
    if _is_dummy_turnstile_secret(TURNSTILE_SECRET_KEY):
        global _TURNSTILE_DUMMY_WARNED
        if not _TURNSTILE_DUMMY_WARNED:
            _TURNSTILE_DUMMY_WARNED = True
            log.warning(
                "检测到 Cloudflare 官方测试（Dummy）密钥：跳过 action / hostname 校验。"
                "这只能用于本地调试，生产环境务必换回真密钥"
            )
        log.debug("Turnstile 验证成功（Dummy 密钥）")
        return True, ''

    # 校验 action：必须匹配该接口期望值，防止token被复用于其它页面。
    # （Dummy 测试密钥在上面已经放行；真密钥的 widget 都带 data-action，正常不会缺）
    actual_action = result.get("action")
    if expected_action and actual_action != expected_action:
        log.warning("Turnstile action 不匹配: 期望=%s 实际=%s", expected_action, actual_action)
        return False, TURNSTILE_MESSAGES['action_mismatch']

    # 校验 hostname：token必须来自允许的前端域名（TURNSTILE_HOSTNAMES 逗号分隔allowlist）
    expected_hosts = [
        h.strip() for h in os.environ.get('TURNSTILE_HOSTNAMES', '').split(',')
        if h.strip()
    ]
    actual_host = result.get('hostname', '')
    if expected_hosts and actual_host not in expected_hosts:
        log.warning("Turnstile 域名不匹配: 允许=%s 实际=%s", expected_hosts, actual_host)
        return False, TURNSTILE_MESSAGES['hostname_mismatch']

    log.debug("Turnstile 验证成功")
    return True, ''

# 创建数据库表
with app.app_context():
    db.create_all()
    purge_expired_verification_codes()

    # 给老库补列（SQLite 没有 ALTER TABLE ... IF NOT EXISTS，只能自己查一下）
    if app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
        try:
            conn = db.session.connection()
            user_columns = [row[1] for row in conn.exec_driver_sql('PRAGMA table_info("user")')]
            backfills = [
                ('session_version', 'ALTER TABLE "user" ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0'),
                ('banned', 'ALTER TABLE "user" ADD COLUMN banned BOOLEAN NOT NULL DEFAULT 0'),
                ('banned_at', 'ALTER TABLE "user" ADD COLUMN banned_at DATETIME'),
                ('banned_by', 'ALTER TABLE "user" ADD COLUMN banned_by VARCHAR(80)'),
                ('last_login_ip', 'ALTER TABLE "user" ADD COLUMN last_login_ip VARCHAR(64)'),
                ('last_login_at', 'ALTER TABLE "user" ADD COLUMN last_login_at DATETIME'),
                ('microsoft_oid', 'ALTER TABLE "user" ADD COLUMN microsoft_oid VARCHAR(64)'),
            ]
            added = [col for col, _ddl in backfills if col not in user_columns]
            for col, ddl in backfills:
                if col not in user_columns:
                    conn.exec_driver_sql(ddl)
            if added:
                db.session.commit()
                log.info("已为 user 表补充 %s 列（老库换新装）", ', '.join(added))
        except Exception as e:
            db.session.rollback()
            log.warning("补充 user 表列失败: %s", e)

    # 建索引 / 唯一约束
    # create_all() 只会新建表，不会给已存在的表加索引，所以这里手动补一次（幂等，可重复执行）。
    # 注意：唯一索引如果和现有数据冲突会创建失败，此时只会打印警告、不影响启动。
    if app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
        statements = [
            # 验证码表按邮箱查询很频繁，加索引避免全表扫描
            ('ix_email_verification_email',
             'CREATE INDEX IF NOT EXISTS ix_email_verification_email ON email_verification (email)'),
            # 同槽位 MC ID 唯一（NULL 不参与，所以未绑定的用户不受影响）
            ('ux_user_mc_id1',
             'CREATE UNIQUE INDEX IF NOT EXISTS ux_user_mc_id1 ON "user" (mc_id1) WHERE mc_id1 IS NOT NULL'),
            ('ux_user_mc_id2',
             'CREATE UNIQUE INDEX IF NOT EXISTS ux_user_mc_id2 ON "user" (mc_id2) WHERE mc_id2 IS NOT NULL'),
            # 再按"不区分大小写"建一层唯一索引：
            # MC 用户名大小写不敏感（Notch 和 notch 是同一个人），
            # 应用层的 lower() 查询挡住绝大多数情况，这里兜并发提交。
            ('ux_user_mc_id1_nocase',
             'CREATE UNIQUE INDEX IF NOT EXISTS ux_user_mc_id1_nocase ON "user" (mc_id1 COLLATE NOCASE) WHERE mc_id1 IS NOT NULL'),
            ('ux_user_mc_id2_nocase',
             'CREATE UNIQUE INDEX IF NOT EXISTS ux_user_mc_id2_nocase ON "user" (mc_id2 COLLATE NOCASE) WHERE mc_id2 IS NOT NULL'),
            # Microsoft 身份唯一：一个 Microsoft 账号只能对应一个站内账号
            ('ux_user_microsoft_oid',
             'CREATE UNIQUE INDEX IF NOT EXISTS ux_user_microsoft_oid ON "user" (microsoft_oid) WHERE microsoft_oid IS NOT NULL'),
        ]
        for index_name, sql in statements:
            try:
                db.session.execute(text(sql))
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                log.warning("创建索引 %s 失败（可能有重复数据）: %s", index_name, e)

    # 创建默认管理员用户（仅在配置了ADMIN_PASSWORD时创建）
    # ADMIN_USERNAME 是 OOBE / 开源版新增项；老配置不写时仍使用原来的 Layson，保持兼容。
    admin_password = os.environ.get('ADMIN_PASSWORD', '')
    if admin_password:
        admin_username = os.environ.get('ADMIN_USERNAME', 'Layson').strip() or 'Layson'
        if not re.match(r'^[A-Za-z0-9_]{3,20}$', admin_username):
            log.warning("ADMIN_USERNAME=%r 不符合 3–20 位字母/数字/下划线，已回退为 Layson", admin_username)
            admin_username = 'Layson'
        admin_user = User.query.filter_by(username=admin_username).first()
        if not admin_user:
            admin_user = User(
                username=admin_username,
                email=os.environ.get('ADMIN_EMAIL', 'admin@example.com'),
                email_verified=True,
                password_hash=generate_password_hash(admin_password),
                role='admin'
            )
            db.session.add(admin_user)
            db.session.commit()
            log.info("默认管理员账户已创建（%s 上线，后台有人管了）", admin_username)
        else:
            # 管理员已存在：只在 .env 里的值真的变了时才改，避免每次启动都重算哈希。
            # 密码变了要顺手把 session_version +1，否则旧会话在密码轮换后还能用。
            changed = False
            session_bumped = False

            if not check_password_hash(admin_user.password_hash, admin_password):
                admin_user.password_hash = generate_password_hash(admin_password)
                admin_user.session_version = (admin_user.session_version or 0) + 1
                changed = True
                session_bumped = True

            new_email = os.environ.get('ADMIN_EMAIL', admin_user.email)
            if admin_user.email != new_email:
                admin_user.email = new_email
                changed = True

            if admin_user.role != 'admin':
                admin_user.role = 'admin'
                changed = True

            if changed:
                db.session.commit()
                log.info("管理员账户已同步: username=%s email=%s role=%s", admin_user.username, mask_email(admin_user.email), admin_user.role)
            if session_bumped:
                log.info("管理员密码已变更，该账号的旧会话已全部失效")
    else:
        log.info("未配置 ADMIN_PASSWORD，跳过管理员账户创建")

# 危险开关的显眼提示：OUT_SERVER=True 时，即使白名单下发失败也会写数据库
# 插件模式下不会下发命令，这个开关就没意义了，单独说一句免得误会
if WHITELIST_MODE == 'plugin':
    log.info("白名单模式 = plugin：改 MC ID 时不再调用 MCSManager，由 MC 服务端插件自己来拉名单")
    if OUT_SERVER:
        log.info("（插件模式下 OUT_SERVER 已经不起作用，可以改成 False 了）")
elif OUT_SERVER:
    log.warning(
        "OUT_SERVER=True：白名单下发失败也会照样写入数据库，服务器和数据库可能不一致。"
        "这个开关只应该在本机开发、连不上 MCSManager 时打开；生产环境请务必设为 False（别把开发模式带到线上）"
    )

# MCSManager 地址如果是明文 http 且不是本机，提醒一下：
# API Key 是放在 URL 查询参数里传的，会进访问日志，也可能被中间人看到
if MCSMANAGER_API_URL.startswith('http://'):
    _mcs_host = urlsplit(MCSMANAGER_API_URL).hostname or ''
    if _mcs_host not in ('localhost', '127.0.0.1', '::1', ''):
        log.warning(
            "MCSMANAGER_API_URL 用的是明文 http 且不是本机：%s。"
            "API Key 会出现在 URL 查询参数里，请改用 https://（不然等于把钥匙挂在门把手上）",
            MCSMANAGER_API_URL,
        )

# 人机验证没配置又没显式关闭：启动就把话说清楚，别等用户登录失败才发现
if not TURNSTILE_DISABLED and not TURNSTILE_SECRET_KEY:
    log.warning(
        "没有配置 TURNSTILE_SECRET_KEY 且没有 TURNSTILE_DISABLED=true："
        "出于安全考虑所有人机验证会直接失败（fail-closed），玩家无法登录/注册。"
        "请到 .env 配置密钥，或在纯测试环境设置 TURNSTILE_DISABLED=true"
    )

# 是否启用 Flask-Admin 后台
# 以前是和 OUT_SERVER 绑在一起的（生产关掉 OUT_SERVER 后台就消失了），这里解耦：
# 显式配置 ENABLE_ADMIN 时以它为准，否则沿用旧行为（跟 OUT_SERVER 一致），保证升级不改变现状。
ENABLE_ADMIN = os.environ.get('ENABLE_ADMIN', str(OUT_SERVER)).lower() == 'true'

# Flask-Admin 配置
if ENABLE_ADMIN:
    log.debug("正在初始化 Flask-Admin")

    # ================================================================
    # 后台改造（2026-11-01）
    #
    # 1) 中文化：Flask-Admin 的文案全部走 _gettext()，没装 Flask-Babel 时它原样返回英文。
    #    这里把 _gettext 换成"查表 + 回退原文"，不引入新依赖、也不复制一整套模板；
    #    表里没有的文案照样显示英文，以后升级 Flask-Admin 也不会 KeyError。
    # 2) 换皮：templates/admin/master.html + static/css/admin.css，跟主站同一套配色。
    # 3) 首页仪表盘：默认的 /admin/ 首页是一张空白页，这里换成实时统计 + 插件状态。
    # 4) 删除确认：Flask-Admin 原来用内联 onclick 弹确认框，会被我们的 CSP
    #    （script-src 'self'，没有 unsafe-inline）直接拦掉 —— 结果是"点垃圾桶直接删"。
    #    改成 data-confirm + static/js/admin.js 事件委托，确认框回来了，CSP 也不用放宽。
    # ================================================================
    _ADMIN_ZH = {
        'Home': '首页',
        'List': '列表',
        'Create': '新建',
        'Create New Record': '新建一条',
        'Edit': '编辑',
        'Edit Record': '编辑这条',
        'Delete': '删除',
        'Delete Record': '删除这条',
        'Delete?': '删除？',
        'Details': '详情',
        'View Record': '查看这条',
        'Save': '保存',
        'Save and Add Another': '保存并新建下一条',
        'Save and Continue Editing': '保存并继续编辑',
        'Cancel': '取消',
        'Search': '搜索',
        'Filter': '筛选',
        'Add Filter': '添加筛选',
        'Apply': '应用',
        'Reset Filters': '清除筛选',
        'Export': '导出',
        'With selected': '批量操作',
        'Select all records': '全选',
        'Select record': '选中这条',
        'items': '条',
        'Are you sure you want to delete this record?': '确定删除这条记录？删除后无法恢复。',
        'Please select at least one record.': '请先勾选至少一条记录。',
        'Sort by %(name)s': '按 %(name)s 排序',
    }

    try:
        import flask_admin.babel as _fa_babel

        _fa_gettext_original = _fa_babel.gettext

        def _admin_gettext(string, **variables):
            """后台文案翻译：查不到就原样返回（升级 Flask-Admin 也不会炸）"""
            text = _ADMIN_ZH.get(string)
            if text is None:
                return _fa_gettext_original(string, **variables)
            try:
                return text % variables if variables else text
            except (KeyError, TypeError, ValueError):
                return text

        def _admin_ngettext(singular, plural, num, **variables):
            variables.setdefault('num', num)
            return _admin_gettext(singular if num == 1 else plural, **variables)

        _fa_babel.gettext = _admin_gettext
        _fa_babel.ngettext = _admin_ngettext
    except Exception as e:
        log.warning("后台中文化没生效（继续用英文界面）: %s", e)

    # 后台模板要拿静态资源版本号（给 admin.css / admin.js 加 ?v=）
    app.config['STATIC_VERSION'] = STATIC_VERSION

    try:
        from flask_admin.contrib.sqla.filters import BooleanEqualFilter, FilterEqual

        # ---------------- 通用格式化 ----------------
        def _fmt_datetime(view, context, model, name):
            value = getattr(model, name, None)
            return value.strftime('%Y-%m-%d %H:%M') if value else '—'

        def _fmt_bool(view, context, model, name):
            return '是' if getattr(model, name, None) else '否'

        def _fmt_mc_id(view, context, model, name):
            value = getattr(model, name, None)
            return value or '—'

        def _fmt_role(view, context, model, name):
            return {'user': '普通玩家', 'admin': '管理员'}.get(getattr(model, name, None), getattr(model, name, None) or '—')

        def _fmt_token_kind(view, context, model, name):
            return {'access': '访问令牌', 'refresh': '刷新令牌'}.get(getattr(model, name, None), getattr(model, name, None) or '—')

        def _fmt_banned(view, context, model, name):
            if getattr(model, 'banned', False):
                return Markup('<span class="wh-badge wh-badge-ban">已封禁</span>')
            return Markup('<span class="wh-badge wh-badge-ok">正常</span>')

        def _fmt_ban_action(view, context, model, name):
            """用户列表里每行的「封禁 / 解封」按钮（POST 到后台专用接口）"""
            if getattr(model, 'banned', False):
                return Markup(
                    f'<form method="post" action="/admin/unban-user/{model.id}" class="wh-inline-action">'
                    f'<input type="hidden" name="csrf_token" value="{generate_csrf()}">'
                    f'<button type="submit" class="btn btn-sm btn-outline-secondary" '
                    f'data-confirm="确定解封「{model.username}」？解封会把他名下的 Minecraft ID 全部解绑。">解封</button>'
                    f'</form>'
                )
            return Markup(
                f'<form method="post" action="/admin/ban-user/{model.id}" class="wh-inline-action">'
                f'<input type="hidden" name="csrf_token" value="{generate_csrf()}">'
                f'<button type="submit" class="btn btn-sm btn-outline-danger" '
                f'data-confirm="确定封禁「{model.username}」？他名下的 Minecraft ID 会被移出白名单。">封禁</button>'
                f'</form>'
            )

        # ---------------- 访问控制 ----------------
        class AdminAccessMixin:
            def is_accessible(self):
                # 检查用户是否已登录且是管理员
                return 'username' in session and session.get('role') == 'admin'

            def inaccessible_callback(self, name, **kwargs):
                # 未授权时重定向到登录页面
                return redirect(url_for('login'))

        # ---------------- 所有列表共用的默认值 ----------------
        class AdminModelView(AdminAccessMixin, ModelView):
            page_size = 20
            can_export = True
            empty_list_message = '暂无数据。'

        class UserAdminView(AdminModelView):
            """用户管理：邮箱、角色、绑定的 MC ID 都能看，但**不显示密码哈希**。
            列表里每行带「封禁 / 解封」按钮（封禁会把 MC ID 移出白名单、禁止改绑定；
            解封会解绑名下所有 MC ID）。"""
            column_list = ('id', 'username', 'email', 'email_verified', 'role',
                           'mc_id1', 'mc_id2', 'banned', 'last_login_ip', 'last_login_at', '_ban')
            column_labels = {
                'id': 'ID',
                'username': '用户名',
                'email': '邮箱',
                'email_verified': '邮箱已验证',
                'role': '角色',
                'mc_id1': '主 MC ID',
                'mc_id2': '副 MC ID',
                'banned': '封禁',
                'last_login_ip': '最后登录 IP',
                'last_login_at': '最后登录时间',
                '_ban': '操作',
            }
            column_searchable_list = ('username', 'email', 'mc_id1', 'mc_id2')
            column_filters = (
                FilterEqual(User.role, '角色'),
                BooleanEqualFilter(User.email_verified, '邮箱已验证'),
                BooleanEqualFilter(User.banned, '封禁状态'),
            )
            column_formatters = {
                'email_verified': _fmt_bool,
                'mc_id1': _fmt_mc_id,
                'mc_id2': _fmt_mc_id,
                'role': _fmt_role,
                'banned': _fmt_banned,
                'last_login_at': _fmt_datetime,
                '_ban': _fmt_ban_action,
            }
            column_default_sort = ('id', True)
            # 密码哈希 / 会话版本号 / 封禁内部字段 / 最后登录字段都不该在后台手改
            # （封禁要带副作用，走列表里的「封禁」按钮，不是表单开关）
            form_excluded_columns = ('password_hash', 'session_version', 'banned',
                                     'banned_at', 'banned_by', 'last_login_ip', 'last_login_at',
                                     'microsoft_oid')
            form_choices = {'role': [('user', '普通玩家'), ('admin', '管理员')]}
            # 导出只带真实列，「操作」这一列是虚拟的，不能跟着导出去
            column_export_list = ('id', 'username', 'email', 'email_verified', 'role',
                                  'mc_id1', 'mc_id2', 'banned', 'last_login_ip', 'last_login_at')
            # 注册是玩家自己在网站上做的，后台不提供"凭空建账号"（没有密码哈希也建不出来）
            can_create = False

        class VerificationAdminView(AdminModelView):
            """验证码：只用来排查"为什么玩家收不到/用不了验证码"，所以只读"""
            column_list = ('id', 'email', 'code', 'created_at', 'expires_at', 'used')
            column_labels = {
                'id': 'ID',
                'email': '邮箱',
                'code': '验证码',
                'created_at': '创建时间',
                'expires_at': '过期时间',
                'used': '已使用',
            }
            column_searchable_list = ('email',)
            column_filters = (BooleanEqualFilter(EmailVerification.used, '已使用'),)
            column_formatters = {
                'created_at': _fmt_datetime,
                'expires_at': _fmt_datetime,
                'used': _fmt_bool,
            }
            column_default_sort = ('id', True)
            can_create = False
            can_edit = False
            can_export = False

        class OAuthAppsAdminView(AdminAccessMixin, BaseView):
            """第三方应用接入：在后台页面里建应用、改回调、换密钥、停用、删除。

            为什么单独写一页而不是用 ModelView：client_secret 库里只存哈希，
            明文只有"创建 / 轮换"那一刻能拿到一次。ModelView 是"表单填什么就存什么、
            列表显示库里存的什么"，放不下这种一次性回显，所以这里用自定义视图：
            创建成功后把密钥放进 session 里一次性回传，页面渲染完就丢掉。

            对应原来 tools/manage_oauth_client.py 的全部子命令：
            create / list / set-redirect / rotate-secret / revoke / delete。
            """

            _SECRET_KEY_ONCE = 'oauth_secret_once'
            _NOTICE_ONCE = 'oauth_notice_once'

            # ---------- 小工具 ----------
            def _guard(self, name):
                """Flask-Admin 本来就会挡，这里再挡一次：写操作绝不能漏到未登录的人手里"""
                if not self.is_accessible():
                    return self.inaccessible_callback(name)
                return None

            def _notify(self, text, ok=True):
                """把一句话带到下一个页面（渲染一次就清掉）"""
                session[self._NOTICE_ONCE] = {'text': text, 'ok': bool(ok)}

            def _find(self, app_id):
                return OAuthClient.query.filter_by(id=app_id).first()

            def _local_time(self, dt):
                if not dt:
                    return '—'
                try:
                    return datetime.fromtimestamp(_epoch(dt)).strftime('%Y-%m-%d %H:%M')
                except Exception:
                    return '—'

            def _app_rows(self):
                rows = OAuthClient.query.order_by(OAuthClient.created_at.desc()).all()
                apps = []
                for row in rows:
                    apps.append({
                        'id': row.id,
                        'name': row.name,
                        'client_id': row.client_id,
                        'confidential': bool(row.is_confidential),
                        'redirect_uris': row.redirect_uri_list(),
                        'redirect_uris_text': '\n'.join(row.redirect_uri_list()),
                        'scopes': [(s, OAUTH_SCOPES.get(s, s)) for s in row.scope_list()],
                        'revoked': bool(row.revoked),
                        'created_at': self._local_time(row.created_at),
                        'active_tokens': OAuthToken.query.filter_by(
                            client_id=row.client_id, revoked=False).count(),
                    })
                return apps

            def _page(self, error=None, form=None, status=200):
                secret = session.pop(self._SECRET_KEY_ONCE, None)
                notice = session.pop(self._NOTICE_ONCE, None)
                html = self.render(
                    'admin/oauth_apps.html',
                    apps=self._app_rows(),
                    scopes=OAUTH_SCOPES,
                    issuer=_oauth_issuer(),
                    secret=secret,
                    notice=notice,
                    error=error,
                    form=form or {'name': '', 'public_client': False,
                                  'redirect_uris': '', 'scopes': ['profile']},
                )
                return (html, status) if status != 200 else html

            # ---------- 页面 ----------
            @expose('/', methods=['GET'])
            def index(self):
                denied = self._guard('index')
                return denied or self._page()

            @expose('/create', methods=['POST'])
            def create(self):
                denied = self._guard('create')
                if denied:
                    return denied

                name = (request.form.get('name') or '').strip()
                public = (request.form.get('public_client') or '') == '1'
                raw_uris = request.form.get('redirect_uris') or ''
                picked = [s for s in request.form.getlist('scopes') if s]
                form = {'name': name, 'public_client': public,
                        'redirect_uris': raw_uris, 'scopes': picked or ['profile']}

                uris = _split_redirect_uris(raw_uris)

                error = None
                if not name:
                    error = '应用名不能为空'
                elif len(name) > 80:
                    error = '应用名太长了（最多 80 个字符）'
                elif OAuthClient.query.filter_by(name=name).first():
                    error = f'已经有一个叫「{name}」的应用了，换个名字，或者先把旧的删掉'
                elif not uris:
                    error = '至少要填一个回调地址（对方应用收授权码的那个地址）'
                if not error:
                    for uri in uris:
                        problem = _oauth_redirect_uri_problem(uri)
                        if problem:
                            error = f'{problem}：{uri}'
                            break
                if not error:
                    unknown = [s for s in picked if s not in OAUTH_SCOPES]
                    if unknown:
                        error = '不认识的权限：' + '、'.join(unknown)
                    elif not picked:
                        error = '至少要勾一个权限范围'
                if error:
                    return self._page(error=error, form=form, status=400)

                client_id = secrets.token_hex(16)
                secret = None
                secret_hash = None
                if not public:
                    secret = secrets.token_urlsafe(32)
                    secret_hash = _hash_secret(secret)

                row = OAuthClient(
                    client_id=client_id,
                    client_secret_hash=secret_hash,
                    name=name,
                    redirect_uris='\n'.join(uris),
                    allowed_scopes=','.join(picked),
                    is_confidential=not public,
                )
                db.session.add(row)
                db.session.commit()

                audit('创建 OAuth 应用', user=session.get('username'),
                      name=name, client_id=client_id,
                      public=public, ip=client_ip())
                # 密钥只在下一个页面显示这一次，渲染完就从 session 里删掉
                session[self._SECRET_KEY_ONCE] = {
                    'name': name,
                    'client_id': client_id,
                    'secret': secret,
                    'confidential': not public,
                    'redirect_uris': uris,
                    'scopes': [(s, OAUTH_SCOPES.get(s, s)) for s in picked],
                }
                return redirect(url_for('.index'))

            @expose('/<int:app_id>/redirect', methods=['POST'])
            def set_redirects(self, app_id):
                denied = self._guard('set_redirects')
                if denied:
                    return denied

                row = self._find(app_id)
                if not row:
                    return self._page(error='这个应用不存在（可能已经被删掉了）', status=404)

                uris = _split_redirect_uris(request.form.get('redirect_uris') or '')
                if not uris:
                    self._notify(f'「{row.name}」的回调地址没改：至少要填一个', ok=False)
                    return redirect(url_for('.index'))
                for uri in uris:
                    problem = _oauth_redirect_uri_problem(uri)
                    if problem:
                        self._notify(f'「{row.name}」的回调地址没改：{problem}（{uri}）', ok=False)
                        return redirect(url_for('.index'))

                row.redirect_uris = '\n'.join(uris)
                db.session.commit()
                audit('修改 OAuth 应用回调地址', user=session.get('username'),
                      name=row.name, client_id=row.client_id, ip=client_ip())
                self._notify(f'「{row.name}」的回调地址已更新（client_id 没变，对方不用改配置）')
                return redirect(url_for('.index'))

            @expose('/<int:app_id>/rotate', methods=['POST'])
            def rotate(self, app_id):
                denied = self._guard('rotate')
                if denied:
                    return denied

                row = self._find(app_id)
                if not row:
                    return self._page(error='这个应用不存在（可能已经被删掉了）', status=404)
                if not row.is_confidential:
                    self._notify(f'「{row.name}」是公开客户端，本来就没有密钥，不用轮换', ok=False)
                    return redirect(url_for('.index'))

                secret = secrets.token_urlsafe(32)
                row.client_secret_hash = _hash_secret(secret)
                db.session.commit()
                audit('轮换 OAuth 应用密钥', user=session.get('username'),
                      name=row.name, client_id=row.client_id, ip=client_ip())
                session[self._SECRET_KEY_ONCE] = {
                    'name': row.name,
                    'client_id': row.client_id,
                    'secret': secret,
                    'confidential': True,
                    'redirect_uris': row.redirect_uri_list(),
                    'scopes': [(s, OAUTH_SCOPES.get(s, s)) for s in row.scope_list()],
                    'rotated': True,
                }
                return redirect(url_for('.index'))

            @expose('/<int:app_id>/revoke', methods=['POST'])
            def revoke(self, app_id):
                denied = self._guard('revoke')
                if denied:
                    return denied

                row = self._find(app_id)
                if not row:
                    return self._page(error='这个应用不存在（可能已经被删掉了）', status=404)

                row.revoked = True
                tokens = OAuthToken.query.filter_by(client_id=row.client_id).all()
                for token in tokens:
                    token.revoked = True
                db.session.commit()
                audit('停用 OAuth 应用', user=session.get('username'),
                      name=row.name, client_id=row.client_id, tokens=len(tokens), ip=client_ip())
                self._notify(f'已停用「{row.name}」，同时作废 {len(tokens)} 条令牌；'
                             f'玩家首页也不会再显示这个应用')
                return redirect(url_for('.index'))

            @expose('/<int:app_id>/restore', methods=['POST'])
            def restore(self, app_id):
                denied = self._guard('restore')
                if denied:
                    return denied

                row = self._find(app_id)
                if not row:
                    return self._page(error='这个应用不存在（可能已经被删掉了）', status=404)

                row.revoked = False
                db.session.commit()
                audit('重新启用 OAuth 应用', user=session.get('username'),
                      name=row.name, client_id=row.client_id, ip=client_ip())
                self._notify(f'已重新启用「{row.name}」（之前作废的令牌不会恢复，玩家要重新授权）')
                return redirect(url_for('.index'))

            @expose('/<int:app_id>/delete', methods=['POST'])
            def delete(self, app_id):
                denied = self._guard('delete')
                if denied:
                    return denied

                row = self._find(app_id)
                if not row:
                    return self._page(error='这个应用不存在（可能已经被删掉了）', status=404)

                name, client_id = row.name, row.client_id
                OAuthToken.query.filter_by(client_id=client_id).delete(synchronize_session=False)
                OAuthAuthorizationCode.query.filter_by(
                    client_id=client_id).delete(synchronize_session=False)
                db.session.delete(row)
                db.session.commit()
                audit('删除 OAuth 应用', user=session.get('username'),
                      name=name, client_id=client_id, ip=client_ip())
                self._notify(f'已彻底删除「{name}」及其所有令牌记录')
                return redirect(url_for('.index'))

        class OAuthTokenAdminView(AdminModelView):
            """已签发的令牌（只有哈希，看不出明文）"""
            column_list = ('client_id', 'user_id', 'kind', 'scope', 'created_at', 'expires_at', 'revoked')
            column_labels = {
                'client_id': 'Client ID',
                'user_id': '用户 ID',
                'kind': '类型',
                'scope': '权限范围',
                'created_at': '签发时间',
                'expires_at': '过期时间',
                'revoked': '已撤销',
            }
            column_filters = (
                FilterEqual(OAuthToken.kind, '类型'),
                BooleanEqualFilter(OAuthToken.revoked, '已撤销'),
            )
            column_formatters = {
                'created_at': _fmt_datetime,
                'expires_at': _fmt_datetime,
                'revoked': _fmt_bool,
                'kind': _fmt_token_kind,
            }
            column_default_sort = ('created_at', True)
            can_create = False
            can_edit = False
            can_export = False

        class PluginHeartbeatAdminView(AdminModelView):
            """MC 服务端插件的心跳。插件和网站没连上时，这里的时间会停住。"""
            column_list = ('server_name', 'plugin_version', 'online_players', 'last_seen')
            column_labels = {
                'server_name': '服务器名',
                'plugin_version': '插件版本',
                'online_players': '在线玩家',
                'last_seen': '最后心跳（UTC）',
            }
            column_searchable_list = ('server_name',)
            column_formatters = {'last_seen': _fmt_datetime}
            column_default_sort = ('last_seen', True)
            can_create = False
            can_edit = False
            can_delete = True

        # ---------------- 仪表盘数据（只读查询，不写库） ----------------
        def _admin_dashboard_stats():
            now_local = datetime.now()
            utc_now = utcnow()

            total_users = User.query.count()
            verified_users = User.query.filter(User.email_verified.is_(True)).count()
            bound_users = User.query.filter(
                db.or_(User.mc_id1.isnot(None), User.mc_id2.isnot(None))
            ).count()
            slot1 = User.query.filter(User.mc_id1.isnot(None)).count()
            slot2 = User.query.filter(User.mc_id2.isnot(None)).count()

            pending_codes = EmailVerification.query.filter(
                EmailVerification.used.is_(False),
                EmailVerification.expires_at > now_local,
            ).count()

            clients_active = OAuthClient.query.filter(OAuthClient.revoked.is_(False)).count()
            tokens_active = OAuthToken.query.filter(
                OAuthToken.revoked.is_(False),
                OAuthToken.expires_at > utc_now,
                OAuthToken.kind == 'access',
            ).count()

            heartbeats = []
            for hb in PluginHeartbeat.query.order_by(PluginHeartbeat.last_seen.desc()).all():
                last = hb.last_seen
                # last_seen 存的是 UTC，展示前换成本机时区
                last_local = datetime.fromtimestamp(_epoch(last)) if last else None
                online = bool(last and (utc_now - last).total_seconds() < 600)
                heartbeats.append({
                    'server_name': hb.server_name,
                    'version': hb.plugin_version or '未知',
                    'players': hb.online_players or 0,
                    'last_seen': last_local.strftime('%Y-%m-%d %H:%M') if last_local else '从未上报',
                    'online': online,
                })
            online_count = sum(1 for hb in heartbeats if hb['online'])

            recent_users = User.query.order_by(User.id.desc()).limit(6).all()

            cards = [
                {
                    'label': '注册用户',
                    'value': total_users,
                    'sub': '已验证 %d · 未验证 %d' % (verified_users, total_users - verified_users),
                    'url': url_for('user.index_view'),
                },
                {
                    'label': '已绑定 MC ID',
                    'value': bound_users,
                    'sub': '还没绑定 %d 人' % (total_users - bound_users),
                    'url': url_for('user.index_view'),
                },
                {
                    'label': '白名单条目',
                    'value': slot1 + slot2,
                    'sub': '主 ID %d · 副 ID %d' % (slot1, slot2),
                    'url': url_for('pluginheartbeat.index_view'),
                },
                {
                    'label': '待用验证码',
                    'value': pending_codes,
                    'sub': '剩下的有效期，过期自动不作数',
                    'url': url_for('emailverification.index_view'),
                },
                {
                    'label': 'OAuth 应用',
                    'value': clients_active,
                    'sub': '当前有效访问令牌 %d 个' % tokens_active,
                    'url': url_for('oauthapps.index'),
                },
                {
                    'label': '插件服务器',
                    'value': len(heartbeats),
                    'sub': '%d 台在线 · %d 台失联' % (online_count, len(heartbeats) - online_count),
                    'url': url_for('pluginheartbeat.index_view'),
                },
            ]

            return {
                'cards': cards,
                'heartbeats': heartbeats,
                'online_count': online_count,
                'recent_users': recent_users,
                'now': now_local.strftime('%Y-%m-%d %H:%M'),
                'whitelist_mode': '插件拉取' if WHITELIST_MODE == 'plugin' else 'MCSManager 下发',
            }

        # ---------------- 后台首页：仪表盘 ----------------
        class SecuredAdminIndexView(AdminAccessMixin, AdminIndexView):
            @expose('/')
            def index(self):
                if not self.is_accessible():
                    return self.inaccessible_callback('index')
                return self.render('admin/index.html', stats=_admin_dashboard_stats())

        # ---------------- 后台：.env 编辑器（实验性） ----------------
        class EnvSettingsAdminView(AdminAccessMixin, BaseView):
            """仅管理员可用：编辑根目录 .env；敏感值掩码显示，保存时原样保留未改动的密钥。"""

            @expose('/', methods=['GET', 'POST'])
            def index(self):
                if not self.is_accessible():
                    return self.inaccessible_callback('index')

                error = None
                info = ''
                saved = False
                restarting = False
                original = ''
                content = ''
                exists = os.path.exists(env_path)
                try:
                    example_content = read_env_file(os.path.join(BASE_DIR, '.env.example'))
                except EnvEditError:
                    example_content = ''
                try:
                    original = read_env_file(env_path)
                except EnvEditError as exc:
                    error = str(exc)

                if request.method == 'POST' and not error:
                    submitted = request.form.get('content', '')
                    try:
                        merged = merge_env_submission(original, submitted)
                        if normalize_newlines(original) == merged:
                            info = '没有改动，未写入文件。'
                        else:
                            keys = changed_keys(original, merged)
                            backup_env_file(env_path, os.path.join(BASE_DIR, 'instance', 'env-backups'))
                            write_env_file(env_path, merged)
                            saved = True
                            audit('修改 .env', user=session.get('username'),
                                  keys=','.join(keys) if keys else '(仅注释/格式)',
                                  ip=client_ip())
                            if keys:
                                restarting = _schedule_supervised_restart()
                                if restarting:
                                    info = '已保存。检测到由 start 脚本托管，服务将在约 2 秒后自动重启，本页稍后自动刷新。'
                                else:
                                    info = '已保存。配置需要重启服务后生效；当前不是由 start 脚本启动，无法自动重启，请手动重启。'
                            else:
                                info = '已保存（仅注释或空行变化，无需重启）。'
                        content = mask_env_text(merged)
                        exists = os.path.exists(env_path)
                    except EnvEditError as exc:
                        error = str(exc)
                        content = submitted
                    except OSError as exc:
                        log.warning('后台保存 .env 失败: %s', exc)
                        error = '写入 .env 失败，请检查项目目录写权限、磁盘空间或文件是否被占用。'
                        content = submitted
                elif request.method == 'GET':
                    content = mask_env_text(original)
                deprecated_present = deprecated_frontend_keys(content)

                return self.render(
                    'admin/env_settings.html',
                    content=content,
                    error=error,
                    info=info,
                    saved=saved,
                    restarting=restarting,
                    env_exists=exists,
                    supervised=os.environ.get('NPWL_SUPERVISED') == '1',
                    example_content=example_content,
                    deprecated_present=deprecated_present,
                )

        # ---------------- 后台：frontend.json 编辑器 ----------------
        class FrontendSettingsAdminView(AdminAccessMixin, BaseView):
            """编辑前端专用配置 frontend.json；保存前严格校验 JSON 与字段。"""

            @expose('/', methods=['GET', 'POST'])
            def index(self):
                if not self.is_accessible():
                    return self.inaccessible_callback('index')

                error = None
                info = ''
                saved = False
                restarting = False
                exists = FRONTEND_CONFIG_PATH.exists()
                try:
                    original = read_env_file(FRONTEND_CONFIG_PATH)
                except EnvEditError:
                    original = ''
                    error = '现有 frontend.json 不是 UTF-8 文本，无法在后台编辑。'

                content = original
                try:
                    example_content = read_env_file(os.path.join(BASE_DIR, 'frontend.example.json'))
                except EnvEditError:
                    example_content = ''
                if not exists and not content:
                    from npwl.frontend_config import default_frontend_config
                    content = json.dumps(default_frontend_config(), ensure_ascii=False, indent=2) + '\n'

                if request.method == 'POST' and not error:
                    submitted = request.form.get('content', '')
                    try:
                        formatted = format_frontend_text(submitted)
                        try:
                            old_raw = json.loads(original) if original.strip() else {}
                        except ValueError:
                            old_raw = None
                        new_raw = json.loads(formatted)
                        changed = old_raw != new_raw

                        if normalize_newlines(original) == formatted:
                            info = '没有改动，未写入文件。'
                        else:
                            backup_file(
                                FRONTEND_CONFIG_PATH,
                                os.path.join(BASE_DIR, 'instance', 'config-backups'),
                                prefix='frontend.json',
                            )
                            write_env_file(FRONTEND_CONFIG_PATH, formatted)
                            saved = True
                            audit('修改 frontend.json', user=session.get('username'),
                                  changed='是' if changed else '(仅格式)', ip=client_ip())
                            if changed:
                                restarting = _schedule_supervised_restart()
                                if restarting:
                                    info = '已保存。检测到由 start 脚本托管，服务将在约 2 秒后自动重启，本页稍后自动刷新。'
                                else:
                                    info = '已保存。配置需要重启服务后生效；当前不是由 start 脚本启动，无法自动重启，请手动重启。'
                            else:
                                info = '已保存（仅 JSON 缩进/换行变化，无需重启）。'
                        content = formatted
                        exists = True
                    except FrontendConfigError as exc:
                        error = str(exc)
                        content = submitted
                    except OSError as exc:
                        log.warning('后台保存 frontend.json 失败: %s', exc)
                        error = '写入 frontend.json 失败，请检查项目目录写权限、磁盘空间或文件是否被占用。'
                        content = submitted
                elif request.method == 'GET':
                    content = content

                return self.render(
                    'admin/frontend_settings.html',
                    content=content,
                    error=error,
                    info=info,
                    saved=saved,
                    restarting=restarting,
                    env_exists=exists,
                    supervised=os.environ.get('NPWL_SUPERVISED') == '1',
                    example_content=example_content,
                )

        # ---------------- 初始化 ----------------
        admin = Admin(
            app,
            name=t('admin.app_name'),
            url='/admin',
            index_view=SecuredAdminIndexView(url='/admin'),
        )
        log.debug("Flask-Admin 初始化成功")

        # 添加模型视图
        admin.add_view(UserAdminView(User, db.session, name='用户管理'))
        log.debug("添加用户管理视图成功")

        admin.add_view(VerificationAdminView(EmailVerification, db.session, name='验证码管理'))
        log.debug("添加验证码管理视图成功")

        admin.add_view(OAuthAppsAdminView(name='第三方应用', endpoint='oauthapps'))
        admin.add_view(OAuthTokenAdminView(OAuthToken, db.session, name='已签发令牌'))
        admin.add_view(PluginHeartbeatAdminView(PluginHeartbeat, db.session, name='插件在线'))
        admin.add_view(EnvSettingsAdminView(name='.ENV设置（实验性）', endpoint='envsettings'))
        admin.add_view(FrontendSettingsAdminView(name='FRONTEND 设置', endpoint='frontendsettings'))
        log.debug("添加插件心跳视图成功")

        log.info("Flask-Admin 管理面板已启用，访问路径: /admin（后台重地，闲人免进）")
        log.debug("Flask-Admin 路由已注册")
    except Exception as e:
        log.error("Flask-Admin 初始化失败: %s", e)

# 邮箱验证路由
@app.route("/send_verification", methods=["POST"])
def send_verification():
    """发送邮箱验证码

    注意：这个接口会被浏览器直接调用，所以限流必须做在服务端。
    页面上那个 60 秒倒计时只是给正常用户看的，脚本可以绕过；
    这里的冷却时间和单 IP 日上限才是真正起作用的限制。
    """
    email = request.form.get("email", "").strip()

    # 验证邮箱格式
    if not validate_email_format(email):
        return {"success": False, "message": "邮箱格式不正确"}

    # 服务端限流：同一邮箱冷却 + 同一 IP 日上限
    allowed, reason = send_code_allowed(email)
    if not allowed:
        audit("发送验证码被限流", email=mask_email(email), ip=client_ip(), reason=reason)
        return {"success": False, "message": reason}

    # 检查邮箱是否已被注册。
    # 注意：不能在响应里暴露"这个邮箱注册过"，否则任何人都能批量探测账号。
    # 所以两种情况都回同一句话，只是已注册的不真的发信。
    existing_user = User.query.filter_by(email=email).first()

    # 生成验证码
    code = generate_verification_code()

    # 保存验证码到数据库
    # 已注册邮箱也写一条记录（立刻标记 used，用不了），这样"60 秒冷却"
    # 在两种情况下表现一致，不会通过冷却提示反推邮箱是否存在。
    expires_at = datetime.now() + timedelta(minutes=VERIFICATION_CODE_EXPIRY)
    verification = EmailVerification(
        email=email,
        code=code,
        expires_at=expires_at,
        used=bool(existing_user),
    )

    try:
        db.session.add(verification)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error("保存验证码失败: %s（验证码没存上，再试一次）", e)
        return {"success": False, "message": "系统繁忙，请稍后重试"}

    # 统一话术：注册过 / 没注册过，看到的完全一样
    generic_ok = {"success": True, "message": "如果该邮箱可以注册，验证码已发送；没收到请检查垃圾邮件或换个邮箱"}

    if existing_user:
        record_send_code_attempt()
        # 已注册邮箱不真的发信，但要留痕（排查"为什么收不到码"时有用）
        audit("发送验证码（邮箱已注册，未发信）", email=mask_email(email), ip=client_ip())
        return generic_ok

    # 发送邮件（放在事务提交之后，避免 SMTP 超时把数据库连接占着）
    if send_verification_email(email, code):
        record_send_code_attempt()
        audit("发送验证码成功", email=mask_email(email), ip=client_ip())
        return generic_ok

    # 邮件没发出去，把这条验证码作废，别让它占着冷却时间
    try:
        verification.used = True
        db.session.commit()
    except Exception:
        db.session.rollback()
    return {"success": False, "message": "邮件发送失败，请稍后重试"}

# 首页 - MC ID绑定管理
@app.route("/", methods=["GET", "POST"])
@login_required
def index():
    user = User.query.filter_by(username=session["username"]).first()

    # 如果用户不存在，清除session并重定向到登录页面
    if not user:
        session.pop("username", None)
        session.pop("role", None)
        return redirect(url_for("login"))

    def render_index(**kwargs):
        """统一渲染首页：绑定状态 + 表单回填值 + 已授权的第三方应用"""
        form_mc_id1 = kwargs.pop('form_mc_id1', user.mc_id1 or '')
        form_mc_id2 = kwargs.pop('form_mc_id2', user.mc_id2 or '')
        return render_template(
            "index.html",
            username=session["username"],
            mc_id1=user.mc_id1,
            mc_id2=user.mc_id2,
            form_mc_id1=form_mc_id1,
            form_mc_id2=form_mc_id2,
            authorized_apps=authorized_apps_for(user),
            banned=user.banned,
            banned_at=user.banned_at,
            appeal_url=APPEAL_URL,
            ms_bound=bool(user.microsoft_oid),
            **kwargs,
        )

    if request.method == "POST":
        # 封禁中的账号禁止调整 MC ID（解绑、修改都不行）
        if user.banned:
            audit("封禁用户尝试改 MC ID 被拒", user=user.username, ip=client_ip())
            return render_index(error="您的账户已被临时限制，暂时无法调整 Minecraft ID 绑定。")
        # 获取表单数据
        # 重要：MC ID 必须原样保留玩家输入的大小写，不能强制转小写。
        # 白名单里存的是玩家真实名字（Notch ≠ notch），转小写会把名字写错，
        # 但"是否已被别人绑定"的判断仍然按不区分大小写来做（见下面）。
        mc_id1 = request.form.get("mc_id1", "").strip()
        mc_id2 = request.form.get("mc_id2", "").strip()

        # 验证MC ID格式
        errors = {}

        # 验证MC ID1
        if mc_id1 and not re.match(r'^[A-Za-z0-9_]{1,16}$', mc_id1):
            errors['mc_id1_error'] = "MC ID 1 格式不正确，只允许字母、数字和下划线，长度1-16字符"

        # 验证MC ID2
        if mc_id2 and not re.match(r'^[A-Za-z0-9_]{1,16}$', mc_id2):
            errors['mc_id2_error'] = "MC ID 2 格式不正确，只允许字母、数字和下划线，长度1-16字符"

        # 检查两个ID是否相同（MC 用户名不区分大小写，Notch 和 notch 是同一个人）
        if mc_id1 and mc_id2 and mc_id1.lower() == mc_id2.lower():
            errors['mc_id2_error'] = "两个 MC ID 不能相同"

        # 检查数据库唯一性（排除当前用户）。
        # 用 lower() 比较：玩家大小写换了也算重复，避免同一个人用两种写法占两个坑。
        if mc_id1:
            existing_user = User.query.filter(
                func.lower(User.mc_id1) == mc_id1.lower(), User.id != user.id).first()
            if not existing_user:
                existing_user = User.query.filter(
                    func.lower(User.mc_id2) == mc_id1.lower(), User.id != user.id).first()
            if existing_user:
                errors['mc_id1_error'] = f"MC ID 1 '{mc_id1}' 已被其他用户绑定"

        if mc_id2:
            existing_user = User.query.filter(
                func.lower(User.mc_id1) == mc_id2.lower(), User.id != user.id).first()
            if not existing_user:
                existing_user = User.query.filter(
                    func.lower(User.mc_id2) == mc_id2.lower(), User.id != user.id).first()
            if existing_user:
                errors['mc_id2_error'] = f"MC ID 2 '{mc_id2}' 已被其他用户绑定"

        # 如果有错误，返回错误信息
        # 注意：表单里要回填用户刚才输入的内容（form_mc_id1/form_mc_id2），
        # 而"当前绑定状态"显示的是数据库里的旧值（mc_id1/mc_id2）。
        if errors:
            return render_index(
                                 form_mc_id1=mc_id1,
                                 form_mc_id2=mc_id2,
                                 error="请修正以下错误",
                                 **errors)

        # 处理白名单操作
        # 注意：这里是"先改服务器、再改数据库"，中间任何一步失败都会造成两边不一致。
        # 所以记录每一步成功执行的操作，出错时按相反顺序回滚，尽力让服务器回到提交前的状态。
        api_errors = []
        applied = []

        def apply_whitelist(action, mc_id, label):
            if WHITELIST_MODE == 'plugin':
                # 插件模式：网站不用给服务器发任何命令，插件会自己来拉名单。
                # 所以这里直接算成功，数据库才是唯一的事实来源。
                return True
            if send_whitelist_command(mc_id, action):
                applied.append((action, mc_id))
                return True
            if not OUT_SERVER:
                api_errors.append(f"{label} '{mc_id}' {'添加到' if action == 'add' else '移出'}白名单失败")
            return False

        def rollback_whitelist():
            """把已经生效的改动撤回去，避免"服务器上没了、数据库里还在" """
            for action, mc_id in reversed(applied):
                inverse = 'remove' if action == 'add' else 'add'
                if not send_whitelist_command(mc_id, inverse):
                    log.error("回滚 %s %s 失败，服务器白名单可能与数据库不一致，请人工核对（这锅得人来背）", action, mc_id)

        # 处理MC ID1的变更
        if mc_id1 != user.mc_id1:
            if user.mc_id1:
                apply_whitelist('remove', user.mc_id1, '把旧 MC ID 1')
            if mc_id1:
                apply_whitelist('add', mc_id1, '把新 MC ID 1')

        # 处理MC ID2的变更
        if mc_id2 != user.mc_id2:
            if user.mc_id2:
                apply_whitelist('remove', user.mc_id2, '把旧 MC ID 2')
            if mc_id2:
                apply_whitelist('add', mc_id2, '把新 MC ID 2')

        # 如果有API错误：回滚已经生效的部分，数据库保持不动
        if api_errors:
            rollback_whitelist()
            audit("MC ID 下发失败", user=user.username, ip=client_ip(),
                  old=[user.mc_id1, user.mc_id2], want=[mc_id1, mc_id2],
                  error="; ".join(api_errors))
            return render_index(
                                 form_mc_id1=mc_id1,
                                 form_mc_id2=mc_id2,
                                 error="; ".join(api_errors))

        # 更新数据库
        try:
            old_ids = (user.mc_id1, user.mc_id2)
            user.mc_id1 = mc_id1 if mc_id1 else None
            user.mc_id2 = mc_id2 if mc_id2 else None
            db.session.commit()

            audit("MC ID 变更", user=user.username, ip=client_ip(),
                  old=[old_ids[0], old_ids[1]], new=[user.mc_id1, user.mc_id2])

            return render_index(
                                 form_mc_id1=user.mc_id1 or "",
                                 form_mc_id2=user.mc_id2 or "",
                                 success="MC ID 绑定成功！")

        except IntegrityError:
            # 上面已经查过一次重了，这里兜的是并发：两个人几乎同时提交同一个 MC ID。
            # 数据库的唯一索引会拦住第二次写入。白名单那边已经改过了，回滚回去。
            db.session.rollback()
            rollback_whitelist()
            audit("MC ID 并发冲突", user=user.username, ip=client_ip(), want=[mc_id1, mc_id2])
            return render_index(
                                 form_mc_id1=mc_id1,
                                 form_mc_id2=mc_id2,
                                 error="该 MC ID 刚刚被其他用户绑定，请刷新后重试")

        except Exception as e:
            db.session.rollback()
            rollback_whitelist()
            # 具体异常只打日志，别回显给用户（可能包含表名、SQL 片段等内部信息）
            log.exception("数据库更新失败: %s", e)
            audit("MC ID 保存失败", user=user.username, ip=client_ip(), want=[mc_id1, mc_id2])
            return render_index(
                                 form_mc_id1=mc_id1,
                                 form_mc_id2=mc_id2,
                                 error="保存失败，请稍后重试；一直失败请联系管理员")

    # GET请求 - 显示当前绑定状态
    return render_index()

# ================================================================ 封禁 / 解封（后台操作）
# 放在这里而不是 Flask-Admin 的 ModelView 里，是因为封禁/解封有副作用
# （移出白名单、解绑 MC ID），不能只当普通字段去改。
@app.route('/admin/ban-user/<int:user_id>', methods=['POST'])
@admin_required
def admin_ban_user(user_id):
    user = User.query.filter_by(id=user_id).first()
    if not user:
        flash('用户不存在', 'error')
        return redirect('/admin/user/')
    if user.banned:
        flash(f'{user.username} 已经在封禁中', 'info')
        return redirect('/admin/user/')
    if user.role == 'admin':
        flash('不能封禁管理员账号', 'error')
        return redirect('/admin/user/')
    ban_user(user, session.get('username'))
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.exception('封禁用户失败: %s', e)
        flash('封禁失败，请稍后重试', 'error')
        return redirect('/admin/user/')
    flash(f'已封禁 {user.username}，其名下的 Minecraft ID 已移出白名单', 'success')
    return redirect('/admin/user/')


@app.route('/admin/unban-user/<int:user_id>', methods=['POST'])
@admin_required
def admin_unban_user(user_id):
    user = User.query.filter_by(id=user_id).first()
    if not user:
        flash('用户不存在', 'error')
        return redirect('/admin/user/')
    if not user.banned:
        flash(f'{user.username} 不在封禁中', 'info')
        return redirect('/admin/user/')
    unban_user(user, session.get('username'))
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.exception('解封用户失败: %s', e)
        flash('解封失败，请稍后重试', 'error')
        return redirect('/admin/user/')
    flash(f'已解封 {user.username}，其名下的 Minecraft ID 已全部解绑', 'success')
    return redirect('/admin/user/')

# 查找用户名
@app.route("/find_username", methods=["GET", "POST"])
def find_username():
    # 如果已登录，重定向到首页
    if "username" in session:
        return redirect(url_for("index"))

    if request.method == "POST":
        email = request.form.get("email", "").strip()
        turnstile_token = request.form.get("cf-turnstile-response", "").strip()

        # 验证Turnstile token
        turnstile_ok, turnstile_error = verify_turnstile(turnstile_token, expected_action="find-username")
        if not turnstile_ok:
            return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY, error=turnstile_error)

        if not email:
            return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY, error="请输入邮箱地址")

        # 验证邮箱格式
        if not validate_email_format(email):
            return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY, error="邮箱格式不正确")

        # 发信限流：和"发送验证码"共用同一套额度（同邮箱 60 秒 + 同 IP 每天 20 次）。
        # 这个接口也会真的发邮件，之前漏了限流，等于可以拿它给别人刷邮箱。
        allowed, reason = send_code_allowed(email)
        if not allowed:
            audit("找回用户名被限流", email=mask_email(email), ip=client_ip(), reason=reason)
            return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY, error=reason)

        # 记一条"已用"记录当冷却标记（不会真的发出这个验证码）
        try:
            db.session.add(EmailVerification(
                email=email,
                code=generate_verification_code(),
                expires_at=datetime.now() + timedelta(minutes=1),
                used=True,
            ))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            log.warning("记录找回用户名请求失败: %s", e)
        record_send_code_attempt()

        # 查找用户（不暴露用户是否存在）
        user = User.query.filter_by(email=email).first()
        if not user:
            audit("找回用户名请求", email=mask_email(email), ip=client_ip(), exists=False)
            return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY, success="如果该邮箱已注册，我们会发送一封包含用户名的邮件")

        # 发送包含用户名的邮件
        body = t('email.username_body', username=user.username)

        if send_mail(email, t('email.username_subject'), body):
            audit("找回用户名邮件已发送", email=mask_email(email), ip=client_ip(), exists=True)
            return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY, success="如果该邮箱已注册，我们会发送一封包含用户名的邮件")
        return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY, error="邮件发送失败，请稍后重试")

    return render_template("find_username.html", site_key=TURNSTILE_SITE_KEY)

# 找回密码
@app.route("/forgot_password", methods=["GET", "POST"])
def forgot_password():
    # 如果已登录，重定向到首页
    if "username" in session:
        return redirect(url_for("index"))

    # 处理GET请求
    if request.method == "GET":
        return render_template("forgot_password.html", step=1, site_key=TURNSTILE_SITE_KEY)

    if request.method == "POST":
        step = request.form.get("step", "1").strip()

        # 步骤1：验证用户名
        if step == "1":
            username = request.form.get("username", "").strip()
            turnstile_token = request.form.get("cf-turnstile-response", "").strip()

            # 验证Turnstile token
            turnstile_ok, turnstile_error = verify_turnstile(turnstile_token, expected_action="forgot")
            if not turnstile_ok:
                return render_template("forgot_password.html", step=1, site_key=TURNSTILE_SITE_KEY, error=turnstile_error)

            if not username:
                return render_template("forgot_password.html", step=1, site_key=TURNSTILE_SITE_KEY, error="请输入用户名")

            # 查找用户
            # 尝试通过用户名查找
            user = User.query.filter_by(username=username).first()
            # 如果找不到，尝试通过邮箱查找
            if not user:
                user = User.query.filter_by(email=username).first()
                if not user:
                    audit("找回密码-账号不存在", account=username, ip=client_ip())
                    return render_template("forgot_password.html", step=1, site_key=TURNSTILE_SITE_KEY, error="用户名不存在")

            # 提取邮箱前三位和后五位
            email = user.email
            if len(email) < 8:
                return render_template("forgot_password.html", step=1, site_key=TURNSTILE_SITE_KEY, error="邮箱长度不足")

            email_hint = email[:3] + "****" + email[-5:]
            audit("找回密码-第1步通过", user=user.username, ip=client_ip())

            # 进入步骤2
            # 关键：这里必须存数据库里的真实用户名。
            # 用户可能填的是邮箱，如果原样存进 session，第3步用 username 去查就查不到，
            # 会导致"验证码收到了、密码没改成"的静默失败（老版本就是这个 bug）。
            session["reset_username"] = user.username
            session["reset_email"] = email
            return render_template("forgot_password.html", step=2, site_key=TURNSTILE_SITE_KEY, email_hint=email_hint)

        # 步骤2：验证邮箱
        elif step == "2":
            if "reset_username" not in session or "reset_email" not in session:
                return redirect(url_for("forgot_password"))

            user_email = request.form.get("email", "").strip()
            expected_email = session["reset_email"]

            if user_email != expected_email:
                return render_template("forgot_password.html", step=2, site_key=TURNSTILE_SITE_KEY, email_hint=expected_email[:3] + "****" + expected_email[-5:], error="邮箱输入错误")

            expected_email_hint = expected_email[:3] + "****" + expected_email[-5:]

            # 服务端限流（找回密码这条路同样能触发发信，所以共用同一套冷却）
            allowed, reason = send_code_allowed(user_email)
            if not allowed:
                return render_template("forgot_password.html", step=2, site_key=TURNSTILE_SITE_KEY, email_hint=expected_email_hint, error=reason)

            # 生成验证码
            code = generate_verification_code()

            # 保存验证码到数据库
            expires_at = datetime.now() + timedelta(minutes=VERIFICATION_CODE_EXPIRY)
            verification = EmailVerification(
                email=user_email,
                code=code,
                expires_at=expires_at
            )

            try:
                db.session.add(verification)
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                log.error("保存验证码失败: %s（验证码没存上，再试一次）", e)
                return render_template("forgot_password.html", step=2, site_key=TURNSTILE_SITE_KEY, email_hint=expected_email_hint, error="验证码生成失败，请稍后重试")

            # 发送邮件
            if send_verification_email(user_email, code):
                record_send_code_attempt()
                audit("找回密码验证码已发送", user=session.get("reset_username"), email=mask_email(user_email), ip=client_ip())
                # 进入步骤3
                session["reset_email_verified"] = True
                return render_template("forgot_password.html", step=3, site_key=TURNSTILE_SITE_KEY, success="验证码已发送到您的邮箱")

            # 邮件没发出去，作废这条验证码
            try:
                verification.used = True
                db.session.commit()
            except Exception:
                db.session.rollback()
            return render_template("forgot_password.html", step=2, site_key=TURNSTILE_SITE_KEY, email_hint=expected_email_hint, error="邮件发送失败，请稍后重试")

        # 步骤3：验证验证码并重置密码
        elif step == "3":
            if "reset_username" not in session or "reset_email" not in session or "reset_email_verified" not in session:
                return redirect(url_for("forgot_password"))

            verification_code = request.form.get("verification_code", "").strip()
            new_password = request.form.get("password", "").strip()
            confirm_password = request.form.get("confirm_password", "").strip()

            # 验证输入
            if not verification_code or not new_password or not confirm_password:
                return render_template("forgot_password.html", step=3, site_key=TURNSTILE_SITE_KEY, error="请填写所有必填字段")

            if new_password != confirm_password:
                return render_template("forgot_password.html", step=3, site_key=TURNSTILE_SITE_KEY, error="两次输入的密码不一致")

            if len(new_password) < 8:
                return render_template("forgot_password.html", step=3, site_key=TURNSTILE_SITE_KEY, error="密码长度至少为 8 位")

            # 输错次数到上限：作废验证码，强制重新走一遍
            if code_attempts_exceeded(session["reset_email"]):
                audit("找回密码-验证码尝试超限", user=session.get("reset_username"), ip=client_ip())
                for key in ["reset_username", "reset_email", "reset_email_verified"]:
                    session.pop(key, None)
                return render_template("forgot_password.html", step=1, site_key=TURNSTILE_SITE_KEY,
                                       error="验证码输错次数过多，请重新获取验证码")

            # 验证验证码（只校验，等密码真的改成功了再消费）
            if not check_verification_code(verification_code, session["reset_email"]):
                record_code_failure(session["reset_email"])
                audit("找回密码-验证码错误", user=session.get("reset_username"), ip=client_ip())
                return render_template("forgot_password.html", step=3, site_key=TURNSTILE_SITE_KEY, error="验证码无效或已过期")

            # 更新密码
            user = User.query.filter_by(username=session["reset_username"]).first()
            if not user:
                # 清除session
                for key in ["reset_username", "reset_email", "reset_email_verified"]:
                    session.pop(key, None)
                return redirect(url_for("forgot_password"))

            try:
                user.password_hash = generate_password_hash(new_password)
                # 会话版本 +1：让这个账号在别处已经登录的会话立刻失效
                user.session_version = (user.session_version or 0) + 1
                # 改密码和消费验证码在同一次提交里，避免"密码改了但验证码还能再用"
                consume_verification_code(verification_code, session["reset_email"])
                db.session.commit()
                clear_code_attempts(session["reset_email"])

                # 清除session
                for key in ["reset_username", "reset_email", "reset_email_verified"]:
                    session.pop(key, None)

                audit("密码重置成功", user=user.username, ip=client_ip())
                return render_template("forgot_password.html", step=4, success="密码重置成功！请使用新密码登录")
            except Exception as e:
                db.session.rollback()
                log.exception("密码重置失败: %s", e)
                return render_template("forgot_password.html", step=3, site_key=TURNSTILE_SITE_KEY, error="密码重置失败，请稍后重试")

    # GET请求 - 显示步骤1
    return render_template("forgot_password.html", step=1, site_key=TURNSTILE_SITE_KEY)

# 注册
@app.route("/register", methods=["GET", "POST"])
def register():
    # 如果已登录，重定向到首页
    if "username" in session:
        return redirect(url_for("index"))

    def render_register(error=None):
        """渲染注册页，并把用户刚填的用户名/邮箱回填回去（密码不回填）"""
        return render_template(
            "register.html",
            site_key=TURNSTILE_SITE_KEY,
            error=error,
            form_username=request.form.get("username", "").strip(),
            form_email=request.form.get("email", "").strip(),
        )

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "").strip()
        verification_code = request.form.get("verification_code", "").strip()
        turnstile_token = request.form.get("cf-turnstile-response", "").strip()

        # 验证Turnstile token
        turnstile_ok, turnstile_error = verify_turnstile(turnstile_token, expected_action="signup")
        if not turnstile_ok:
            return render_register(turnstile_error)

        # 验证输入
        if not username or not email or not password:
            return render_register("请填写所有必填字段！")

        # 验证邮箱格式
        if not validate_email_format(email):
            return render_register("邮箱格式不正确！")
        # 验证用户名格式
        if not re.match(r'^[A-Za-z0-9_]{3,20}$', username):
            return render_register("用户名格式不正确，只允许字母、数字和下划线，长度3-20字符")
        # 验证密码长度
        if len(password) < 8:
            return render_register("密码长度至少为 8 位！")
        # 检查用户名或邮箱是否已存在（不泄露精确信息）
        if User.query.filter_by(username=username).first():
            return render_register("注册失败，请检查输入信息")
        if User.query.filter_by(email=email).first():
            return render_register("注册失败，请检查输入信息")

        # 验证验证码
        if not verification_code:
            return render_register("请输入邮箱验证码！")

        # 输错次数到上限：作废验证码，强制重新获取
        if code_attempts_exceeded(email):
            audit("注册-验证码尝试超限", user=username, email=mask_email(email), ip=client_ip())
            return render_register("验证码输错次数过多，请重新获取验证码")

        if not check_verification_code(verification_code, email):
            record_code_failure(email)
            audit("注册-验证码错误", user=username, email=mask_email(email), ip=client_ip())
            return render_register("验证码无效或已过期！")

        # 创建新用户
        try:
            new_user = User(
                username=username,
                email=email,
                email_verified=True,
                password_hash=generate_password_hash(password)
            )
            db.session.add(new_user)
            # 建号和消费验证码在同一次提交里：注册失败时验证码不会被白白废掉，
            # 注册成功时也不会出现"账号建好了但验证码还能再用一次"
            consume_verification_code(verification_code, email)
            db.session.commit()
            clear_code_attempts(email)
            audit("注册成功", user=username, email=mask_email(email), ip=client_ip())
            return redirect(url_for("login"))

        except IntegrityError:
            # 并发注册同名/同邮箱时，数据库唯一约束兜底
            db.session.rollback()
            audit("注册-并发冲突", user=username, email=mask_email(email), ip=client_ip())
            return render_register("注册失败，请检查输入信息")

        except Exception as e:
            db.session.rollback()
            log.exception("注册失败: %s", e)
            return render_register("注册失败，请稍后重试")

    return render_register()

# 登录
@app.route("/login", methods=["GET", "POST"])
def login():
    # 如果已登录，重定向到首页
    if "username" in session:
        return redirect(url_for("index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        turnstile_token = request.form.get("cf-turnstile-response", "").strip()

        # 先看这个账号 + IP 是不是被锁了（撞库防护）
        locked = login_locked_seconds(username)
        if locked:
            audit("登录被锁定", user=username, ip=client_ip(), retry_after=locked)
            return render_template("login.html", site_key=TURNSTILE_SITE_KEY,
                                   error=f"密码输错次数过多，请 {locked} 秒后再试。")

        # 验证Turnstile token
        turnstile_ok, turnstile_error = verify_turnstile(turnstile_token, expected_action="login")
        if not turnstile_ok:
            audit("登录人机验证未通过", user=username, ip=client_ip())
            return render_template("login.html", site_key=TURNSTILE_SITE_KEY, error=turnstile_error)

        # 尝试通过用户名查找
        user = User.query.filter_by(username=username).first()
        # 如果找不到，尝试通过邮箱查找
        if not user:
            user = User.query.filter_by(email=username).first()

        if not user:
            # 用户不存在也跑一次哈希校验，让"账号不存在"和"密码错误"耗时一致
            check_password_hash(DUMMY_PASSWORD_HASH, password)
            record_login_failure(username)
            audit("登录失败", user=username, ip=client_ip(), reason="账号不存在")
            return render_template("login.html", site_key=TURNSTILE_SITE_KEY, error="用户名或密码错误！")

        if check_password_hash(user.password_hash, password):
            # 检查邮箱是否已验证
            if not user.email_verified:
                audit("登录失败", user=user.username, ip=client_ip(), reason="邮箱未验证")
                return render_template("login.html", site_key=TURNSTILE_SITE_KEY, error="请先验证您的邮箱！")

            clear_login_failures(username)
            # 记录最后登录 IP / 时间（后台排查、封禁审计用；写失败不拦登录）
            user.last_login_ip = request.remote_addr or None
            user.last_login_at = datetime.now()
            try:
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                log.warning("记录最后登录 IP 失败: %s", e)
            session["username"] = user.username
            session["role"] = user.role
            session["last_activity"] = datetime.now().timestamp()
            session["login_at"] = datetime.now().timestamp()
            session["sv"] = user.session_version or 0

            audit("登录成功", user=user.username, ip=client_ip(), role=user.role)

            # 如果是从 Microsoft 注册页转过来、用老账号登录的：顺手把 Microsoft 身份绑上
            bind_code = _finish_pending_ms_bind(user)

            # 如果是从 OAuth 授权页跳过来登录的，登录完回到授权页继续
            pending = session.pop("oauth_pending", None)
            if pending and pending.startswith("/oauth/authorize"):
                return redirect(pending)
            if bind_code:
                return redirect(url_for("index", bind=bind_code))
            return redirect(url_for("index"))

        record_login_failure(username)
        audit("登录失败", user=username, ip=client_ip(), reason="密码错误")
        return render_template("login.html", site_key=TURNSTILE_SITE_KEY, error="用户名或密码错误！")
    return render_template("login.html", site_key=TURNSTILE_SITE_KEY)

# Microsoft 账号登录（OAuth2 / OIDC 客户端）已拆到 src/npwl/microsoft_auth.py。
# 在这里显式注入配置和会话/日志函数，并注册原来的 URL 与 endpoint 名称。
# 普通登录流程里的 _finish_pending_ms_bind 已从模块导入。
init_microsoft_auth(
    app,
    log=log,
    audit=audit,
    client_ip=client_ip,
    mask_email=mask_email,
    current_user_or_none=current_user_or_none,
    login_required=login_required,
    validate_email_format=validate_email_format,
    _clear_session=_clear_session,
    MS_TENANT=MS_TENANT,
    MS_REDIRECT_URI=MS_REDIRECT_URI,
    MS_LOGIN_ENABLED=MS_LOGIN_ENABLED,
    MS_AUTO_CREATE=MS_AUTO_CREATE,
    MS_LINK_BY_EMAIL=MS_LINK_BY_EMAIL,
    MS_CLIENT_ID=MS_CLIENT_ID,
    MS_CLIENT_SECRET=MS_CLIENT_SECRET,
    TURNSTILE_SITE_KEY=TURNSTILE_SITE_KEY,
)


# 登出
# 用 POST 而不是 GET：GET 形式的登出可以被别的网页用一个 <img src="/logout"> 触发
@app.route("/logout", methods=["POST"])
def logout():
    audit("登出", user=session.get("username"), ip=client_ip())
    _clear_session()
    return redirect(url_for("login"))

# 玩家守则与隐私说明（公开页面，不需要登录，页脚和注册页都会链过来）
@app.route("/rules")
def rules():
    return render_template("rules.html", updated=RULES_UPDATED)

# OAuth 2.0 授权服务器已拆到 src/npwl/oauth_server.py（URL 不变）。
# 在这里显式注入依赖并注册蓝图；放在 current_user_or_none 等函数定义之后。
# _epoch / _hash_secret / _oauth_issuer / _oauth_token_hits / authorized_apps_for 已从模块导入，
# 后台和测试原有的 application.* 引用保持不变。
init_oauth(
    app,
    log=log,
    audit=audit,
    client_ip=client_ip,
    current_user_or_none=current_user_or_none,
    login_required=login_required,
    csrf=csrf,
)


# MC 服务端插件 API 已拆到 src/npwl/plugin_api.py（URL 不变）。
# 内存限流桶 _plugin_rate 还是同一份对象，app.py 的定期清理继续生效。
init_plugin_api(
    app,
    csrf=csrf,
    PLUGIN_API_KEY=PLUGIN_API_KEY,
    PLUGIN_API_VERSION=PLUGIN_API_VERSION,
    _plugin_rate=_plugin_rate,
    client_ip=client_ip,
    audit=audit,
    log=log,
    db=db,
    User=User,
    PluginHeartbeat=PluginHeartbeat,
    utcnow=utcnow,
)

# 插件接口的状态开机就说明白，省得配错了还纳闷"为什么玩家都进不来"
if not PLUGIN_API_KEY:
    log.info("MC 插件接口未启用（没配 PLUGIN_API_KEY）；白名单仍然可以通过 /admin 或 MCSM 手动维护")
elif not _plugin_api_enabled():
    log.warning("PLUGIN_API_KEY 只有 %d 位，太短了，已当作未配置处理（建议至少 32 位随机串）",
                len(PLUGIN_API_KEY))
else:
    _plugin_base = (os.environ.get('OAUTH_ISSUER', '').strip() or 'https://<你的域名>').rstrip('/')
    if '://' not in _plugin_base:
        _plugin_base = f'https://{_plugin_base}'
    log.info("MC 插件接口已启用：地址 =%s/api/plugin/v1，插件用 Authorization: Bearer <PLUGIN_API_KEY> 访问",
             _plugin_base)

# Microsoft 登录的状态也说一句，省得配了没生效还纳闷
if MS_LOGIN_ENABLED:
    log.info("Microsoft 登录已启用（tenant=%s，自动建号=%s，按邮箱绑定=%s）",
             MS_TENANT, '开' if MS_AUTO_CREATE else '关', '开' if MS_LINK_BY_EMAIL else '关')
elif MS_CLIENT_ID or MS_CLIENT_SECRET:
    log.warning("Microsoft 登录配置不完整（MS_CLIENT_ID / MS_CLIENT_SECRET 只配了一个），已禁用；两个都配齐才会显示按钮")

# 启动摘要：一眼确认这次跑的是什么配置（日志文件里也会留一条）
# TRUST_PROXY_HOPS 也要打出来：这个值改了必须重启才生效，
# "我明明在 .env 里写了"却还是拿到 127.0.0.1，十有八九就是没重启 / 进程还是旧配置。
_file_logging = any(isinstance(h, TimedRotatingFileHandler) for h in log.handlers)
log.info(
    "启动完成 | " + t('log.opening') + " | 白名单模式=%s OUT_SERVER=%s ENABLE_ADMIN=%s TURNSTILE=%s DEBUG=%s TRUST_PROXY_HOPS=%s IP来源=%s HTTPS兜底=%s 配置=%s 日志=%s（按天切分，保留 %d 天）",
    WHITELIST_MODE,
    OUT_SERVER,
    ENABLE_ADMIN,
    'disabled' if TURNSTILE_DISABLED else ('configured' if TURNSTILE_SECRET_KEY else 'MISSING'),
    os.environ.get('DEBUG', 'False'),
    TRUST_PROXY_HOPS,
    f'{CLIENT_IP_HEADER} 头' if CLIENT_IP_HEADER else ('X-Forwarded-For 数跳' if TRUST_PROXY_HOPS else '直连'),
    '开' if TRUST_PROXY_HTTPS else '关',
    env_path if ENV_FILE_LOADED else '(没有 .env，全靠系统环境变量)',
    LOG_FILE if _file_logging else '(仅控制台)',
    LOG_KEEP_DAYS,
)

def run_dev():
    """Flask 开发服务器入口（只用于本地调试；生产请用 wsgi.py）。"""
    # 检查必要的配置
    if not MCSMANAGER_API_KEY or MCSMANAGER_API_KEY == 'your_api_key':
        log.warning("MCSManager API 密钥未配置，请在环境变量中设置 MCSMANAGER_API_KEY")

    if not MCSMANAGER_INSTANCE_UUID or MCSMANAGER_INSTANCE_UUID == 'your_instance_uuid':
        log.warning("MCSManager 实例 UUID 未配置，请在环境变量中设置 MCSMANAGER_INSTANCE_UUID")

    if not MCSMANAGER_DAEMON_ID or MCSMANAGER_DAEMON_ID == 'your_daemon_id':
        log.warning("MCSManager 守护进程 ID 未配置，请在环境变量中设置 MCSMANAGER_DAEMON_ID")

    # 从环境变量读取调试模式配置
    debug = os.environ.get('DEBUG', 'False').lower() == 'true'
    # use_reloader=False：OOBE 向导阶段（无 .env）下，reloader 会反复 fork 子进程，
    # 导致启动密钥 banner 打印几十遍刷屏；开发调试时如需热重载可临时改回 True。
    app.run(debug=debug, use_reloader=False)


if __name__ == "__main__":
    run_dev()
