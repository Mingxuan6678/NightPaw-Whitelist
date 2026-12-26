"""MC 服务端插件接入 API（纯文本协议）。

从原 ``app.py`` 拆出，URL、鉴权方式（Bearer Key）、限流桶和响应完全不变：
  GET  /api/plugin/v1/ping
  GET  /api/plugin/v1/whitelist
  GET  /api/plugin/v1/check
  POST /api/plugin/v1/heartbeat

模块不反向导入 app.py。应用实例、CSRF 对象与内存限流桶等由 ``init_plugin_api`` 注入；
``app.py`` 的全局清理器仍持有同一个 ``_plugin_rate`` 字典的引用。
"""

import hashlib
import hmac
import re
from datetime import datetime
from functools import wraps

from flask import request
from sqlalchemy import func

from .extensions import db
from .models import PluginHeartbeat, User, utcnow

# ---- 运行时依赖（init_plugin_api 注入）----
app = None
csrf = None
PLUGIN_API_KEY = ''
PLUGIN_API_VERSION = 1
_plugin_rate = {}
client_ip = None
audit = None
log = None


def init_plugin_api(flask_app, **runtime):
    """注册插件 API 路由（保持原 endpoint 名），并恢复仅 heartbeat 的 CSRF 豁免。"""
    global app
    app = flask_app
    globals().update(runtime)
    for rule, endpoint, view, methods in (
        ('/api/plugin/v1/ping', 'plugin_ping', plugin_ping, ('GET',)),
        ('/api/plugin/v1/whitelist', 'plugin_whitelist', plugin_whitelist, ('GET',)),
        ('/api/plugin/v1/check', 'plugin_check', plugin_check, ('GET',)),
        ('/api/plugin/v1/heartbeat', 'plugin_heartbeat', plugin_heartbeat, ('POST',)),
    ):
        app.add_url_rule(rule, endpoint=endpoint, view_func=view, methods=methods)
    csrf.exempt(plugin_heartbeat)
    return app


# ================================================================ MC 插件接入 API
# 给 MC 服务端插件（源码在 mc-plugins/whitelist）用的一组内部接口，用来替代
# 「网站通过 MCSManager 给服务器发 whitelist 命令」的老做法：
# 现在改成插件主动来拉名单，网站不用对外开任何端口。
#
# 和 OAuth 那套的区别：OAuth 是"玩家授权第三方应用"，这里根本没有玩家，
# 只有"一台服务器"，它要的是整张名单 —— 所以用一把固定的服务器级 Key 更简单。
#
# 为什么返回纯文本而不是 JSON：插件那边一行都不用解析，也就不用往 jar 里塞第三方库；
# 出问题时直接 curl 一下就能看清接口返回了什么。协议细节见 docs/plugin-api.md。

def _plugin_api_enabled():
    """接口是否启用：没配 Key 或者 Key 太短都算没配"""
    return len(PLUGIN_API_KEY) >= 16

def _plugin_rate_limited(bucket, limit_per_minute):
    """插件接口的简易限流：同一 IP、同一接口每分钟最多调用几次"""
    ip = client_ip()
    now = datetime.now().timestamp()
    key = (ip, bucket)
    hits = [t for t in _plugin_rate.get(key, []) if now - t < 60]
    if len(hits) >= limit_per_minute:
        _plugin_rate[key] = hits
        return True
    hits.append(now)
    _plugin_rate[key] = hits
    return False

def _plugin_text(first_line, second_line=None, status=200, headers=None):
    """插件接口的统一响应：纯文本 + UTF-8 + 末尾补换行"""
    lines = [first_line] if first_line is not None else []
    if second_line is not None:
        lines.append(second_line)
    body = '\n'.join(lines) + '\n'
    resp = app.response_class(body, status=status, mimetype='text/plain')
    resp.headers['Cache-Control'] = 'no-store'
    for key, value in (headers or {}).items():
        resp.headers[key] = value
    return resp

def plugin_api_required(bucket, limit_per_minute):
    """插件接口的鉴权 + 限流装饰器

    Key 用 hmac.compare_digest 比较而不是 == ：字符串比较会在第一个不同的字符处
    提前返回，理论上能被计时攻击一点点试出来。这里顺手做对，不费事。
    """
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not _plugin_api_enabled():
                return _plugin_text(
                    'ERR 插件接口未启用：网站没有配置 PLUGIN_API_KEY（至少 16 位）', status=503)

            header = request.headers.get('Authorization', '')
            provided = header[7:].strip() if header.startswith('Bearer ') else ''
            if not provided or not hmac.compare_digest(provided, PLUGIN_API_KEY):
                audit('插件接口鉴权失败', ip=client_ip(), path=request.path)
                return _plugin_text('ERR 鉴权失败：Authorization 头里的 Key 不对', status=401)

            if _plugin_rate_limited(bucket, limit_per_minute):
                return _plugin_text('ERR 请求太频繁，歇一下再来', status=429)

            return fn(*args, **kwargs)
        return wrapper
    return decorator

def _whitelist_snapshot():
    """当前该放行的 MC ID 列表，返回 [(mc_id, 用户名), ...]

    排序是为了让同样的数据每次输出完全一致 —— 插件靠 ETag 判断"名单变没变"，
    如果每次顺序不同，ETag 就永远在变，等于每次都全量传输。
    """
    rows = User.query.filter(
        db.and_(
            User.banned.isnot(True),
            db.or_(User.mc_id1.isnot(None), User.mc_id2.isnot(None)),
        )
    ).all()
    entries = []
    for user in rows:
        for mc_id in (user.mc_id1, user.mc_id2):
            if mc_id:
                entries.append((mc_id, user.username))
    entries.sort(key=lambda item: (item[0].lower(), item[0]))
    return entries

@plugin_api_required('ping', 120)
def plugin_ping():
    """连通性 + 鉴权自检：插件启动时先打这个，确认地址和 Key 都对"""
    return _plugin_text(f'OK {datetime.now().isoformat(timespec="seconds")} {PLUGIN_API_VERSION}')

@plugin_api_required('whitelist', 60)
def plugin_whitelist():
    """整张白名单，一行一个 MC ID

    插件每分钟拉一次，几百个名字也就几 KB，没必要做增量同步。
    响应头带 ETag：名单没变时插件带 If-None-Match 再来，这里直接回 304 空响应。
    """
    entries = _whitelist_snapshot()
    names = [mc_id for mc_id, _ in entries]
    digest = hashlib.sha256('\n'.join(names).encode('utf-8')).hexdigest()[:16]
    etag = f'"{digest}"'

    if request.headers.get('If-None-Match', '').strip() == etag:
        resp = app.response_class('', status=304, mimetype='text/plain')
        resp.headers['ETag'] = etag
        return resp

    header_lines = [
        '# FLWHITELIST 1',
        f'# rev={digest}',
        f'# count={len(names)}',
        f'# generated={datetime.now().isoformat(timespec="seconds")}',
    ]
    body = '\n'.join(header_lines + names) + '\n'
    resp = app.response_class(body, status=200, mimetype='text/plain')
    resp.headers['ETag'] = etag
    resp.headers['Cache-Control'] = 'no-store'
    log.debug("插件拉取白名单：%d 条", len(names))
    return resp

@plugin_api_required('check', 240)
def plugin_check():
    """查单个 MC ID 在不在名单里（插件缓存里没这个人时才来问）"""
    name = (request.args.get('name') or '').strip()
    if not re.match(r'^[A-Za-z0-9_]{1,16}$', name):
        return _plugin_text('ERR MC ID 格式不对（只允许字母、数字、下划线，1-16 位）', status=400)

    # MC 用户名大小写不敏感：Notch 和 notch 是同一个人
    user = User.query.filter(func.lower(User.mc_id1) == name.lower()).first()
    slot = 'mc_id1'
    if user is None:
        user = User.query.filter(func.lower(User.mc_id2) == name.lower()).first()
        slot = 'mc_id2'

    if user is None:
        return _plugin_text('DENY', f'MC ID {name} 还没有绑定到任何账号，请先到网站绑定')
    if user.banned:
        return _plugin_text('DENY', f'MC ID {name} 所属账号已被临时限制，暂时无法进入服务器')
    return _plugin_text('ALLOW', getattr(user, slot))

@plugin_api_required('heartbeat', 60)
def plugin_heartbeat():
    """插件定时上报"我还活着"，后台「插件在线」页面能看出连接状态"""
    server_name = (request.form.get('name') or request.args.get('name') or '').strip()[:64]
    if not server_name:
        return _plugin_text('ERR 缺少 name 参数（服务器名字）', status=400)

    version = (request.form.get('version') or request.args.get('version') or '').strip()[:32]
    try:
        online_players = int(request.form.get('online') or request.args.get('online') or 0)
    except (TypeError, ValueError):
        online_players = 0

    row = PluginHeartbeat.query.filter_by(server_name=server_name).first()
    if row is None:
        row = PluginHeartbeat(server_name=server_name)
        db.session.add(row)
    row.plugin_version = version or None
    row.online_players = max(0, online_players)
    row.last_seen = utcnow()
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.warning("记录插件心跳失败: %s", e)
        return _plugin_text('ERR 数据库写入失败', status=500)

    return _plugin_text('OK')
