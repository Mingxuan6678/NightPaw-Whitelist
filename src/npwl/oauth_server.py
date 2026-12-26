"""OAuth 2.0 授权服务器的路由与令牌逻辑。

这是从原单文件 ``app.py`` 拆出的独立模块（授权码 + PKCE、令牌轮换、撤销、发现文档）。
路由由 Flask Blueprint 提供，URL 不变，endpoint 统一带 ``oauth.`` 前缀；模板里的
``url_for`` 已同步。运行时依赖的日志、审计和会话校验函数由 ``init_oauth`` 显式注入，
本模块不反向导入 app.py。

代码边界：模型在 ``src/npwl/models.py``，数据库在 ``src/npwl/extensions.py``。
"""

import base64
import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import Blueprint, redirect, render_template, request, session, url_for

from .extensions import db
from .models import (
    OAUTH_ACCESS_TTL,
    OAUTH_CODE_TTL,
    OAUTH_REFRESH_TTL,
    OAUTH_SCOPES,
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthToken,
    User,
    _oauth_redirect_uri_problem,
    _split_redirect_uris,
    utcnow,
)

# 这些名字由 init_oauth 从 app.py 注入，避免模块反向导入 app.py。
log = None
audit = None
client_ip = None
current_user_or_none = None
login_required = None

bp = Blueprint('oauth', __name__)


def _require_login(view):
    """延迟到运行时调用 app.py 注入的 login_required。

    Decorator 在模块导入时执行，但此时 app.py 的 login_required 还没定义；
    OAuth 自己的路由又要保持同样的会话检查，所以包一层在请求时再解析。
    """
    @wraps(view)
    def wrapped(*args, **kwargs):
        return login_required(view)(*args, **kwargs)
    return wrapped


def init_oauth(app, *, log, audit, client_ip, current_user_or_none, login_required, csrf):
    """绑定运行时依赖并注册 OAuth 蓝图。

    在 app.py 中 ``current_user_or_none`` / ``audit`` / ``client_ip`` 定义之后调用。
    日志函数和会话校验由 app.py 单例提供，行为不变。
    """
    globals().update(
        log=log,
        audit=audit,
        client_ip=client_ip,
        current_user_or_none=current_user_or_none,
        login_required=login_required,
    )
    if bp.name not in app.blueprints:
        app.register_blueprint(bp)
    # 原先这三个机器接口用 @csrf.exempt 装饰。Decorator 必须在模块导入时就拿到 csrf，
    # 因此改为注册后显式豁免，保持“只豁免这三个端点、authorize 页面仍受 CSRF 保护”。
    for view_name in ('oauth_token', 'oauth_revoke', 'oauth_introspect'):
        csrf.exempt(globals()[view_name])
    return app


# ============================================================
# OAuth 2.0 授权服务器
#
# 支持的流程：Authorization Code + PKCE（RFC 6749 / RFC 7636）
# 端点：
#   GET  /.well-known/oauth-authorization-server  自动发现配置
#   GET  /oauth/authorize                          授权页（玩家点"同意"）
#   POST /oauth/authorize                          同意/拒绝后真正签发授权码
#   POST /oauth/token                              用授权码换令牌 / 刷新令牌
#   GET  /oauth/userinfo                           用令牌读玩家资料
#   POST /oauth/revoke                             撤销令牌（RFC 7009）
#   POST /oauth/introspect                         校验令牌是否有效（RFC 7662）
#
# 这个服务只做"你是谁"，不碰第三方的业务。第三方拿到 access_token 后
# 调 /oauth/userinfo 就能知道玩家是谁、绑了哪些 MC ID。
# ============================================================

def _hash_secret(value):
    """令牌/授权码/客户端密钥一律只存 SHA-256 哈希"""
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

def _epoch(dt):
    """把朴素 UTC datetime 转成 Unix 时间戳（OAuth 返回 exp 用）"""
    return int(dt.replace(tzinfo=timezone.utc).timestamp())

def _oauth_issuer():
    """本服务的标识地址。线上请在 .env 里配置 OAUTH_ISSUER，避免被伪造

    要求写成完整 URL（含 https://）。如果只写了域名，自动补上协议：
    否则返回的 issuer / authorization_endpoint 会缺少 scheme，第三方 OAuth
    客户端按 RFC 8414 校验会直接拒绝（"issuer is not a valid URL"）。
    """
    configured = os.environ.get('OAUTH_ISSUER', '').strip()
    issuer = (configured or request.url_root).rstrip('/')

    if '://' not in issuer:
        issuer = f"{request.scheme}://{issuer}"

    return issuer

def _append_query(url, params):
    """往回调地址后面追加参数，保留它原有的 query 和 fragment"""
    params = {k: v for k, v in params.items() if v}
    if not params:
        return url
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True) + list(params.items())
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))

def _oauth_json(payload, status=200):
    """OAuth 端点的 JSON 响应：按规范禁止缓存"""
    return payload, status, {'Cache-Control': 'no-store', 'Pragma': 'no-cache'}

def _bearer_token():
    """从 Authorization: Bearer xxx 里取令牌（只认请求头，不认 URL 参数，避免写进日志）"""
    header = request.headers.get('Authorization', '')
    if not header.lower().startswith('bearer '):
        return None
    return header[7:].strip() or None

def _oauth_client_auth():
    """校验调用 /oauth/token 的一方是不是登记过的应用

    支持两种方式：client_secret_basic（HTTP Basic）和 client_secret_post（表单字段）。
    公开客户端（is_confidential=False）不需要密钥，但必须用 PKCE。
    :return: (client, (错误响应, 状态码) 或 None)
    """
    client_id = client_secret = None

    auth = request.authorization
    if auth and (auth.type or '').lower() == 'basic':
        client_id = auth.username
        client_secret = auth.password
    if not client_id:
        client_id = request.form.get('client_id')
        client_secret = request.form.get('client_secret')
    client_id = (client_id or '').strip()
    client_secret = (client_secret or '').strip()

    if not client_id:
        return None, ({'error': 'invalid_client', 'error_description': '缺少 client_id'}, 401)

    client = OAuthClient.query.filter_by(client_id=client_id, revoked=False).first()
    if not client:
        return None, ({'error': 'invalid_client', 'error_description': '客户端不存在或已停用'}, 401)

    if client.is_confidential:
        if not client_secret or not client.client_secret_hash:
            return None, ({'error': 'invalid_client', 'error_description': '缺少 client_secret'}, 401)
        if not hmac.compare_digest(_hash_secret(client_secret), client.client_secret_hash):
            return None, ({'error': 'invalid_client', 'error_description': 'client_secret 不正确'}, 401)

    return client, None

def _pkce_matches(verifier, challenge, method):
    """校验 PKCE 的 code_verifier 和当初的 code_challenge 是否匹配"""
    if not verifier or not challenge:
        return False
    if (method or 'plain') == 'S256':
        digest = hashlib.sha256(verifier.encode('ascii', 'ignore')).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')
        return hmac.compare_digest(expected, challenge)
    return hmac.compare_digest(verifier, challenge)

def _validate_authorize_request(source):
    """校验 /oauth/authorize 的参数

    :return: (client, redirect_uri, scope 字符串, 错误说明)
             出错时前三项为 None，错误说明是要显示给开发者的文字。
    """
    client_id = (source.get('client_id') or '').strip()
    redirect_uri = (source.get('redirect_uri') or '').strip()
    response_type = (source.get('response_type') or '').strip()
    raw_scope = (source.get('scope') or '').strip()
    code_challenge = (source.get('code_challenge') or '').strip()
    method = (source.get('code_challenge_method') or '').strip() or 'plain'

    client = OAuthClient.query.filter_by(client_id=client_id, revoked=False).first()
    if not client:
        return None, None, None, 'client_id 不存在，或该应用已被停用'

    # 回调地址必须和登记的完全一致（不做通配符、不做前缀匹配）
    if not redirect_uri or redirect_uri not in client.redirect_uri_list():
        return None, None, None, 'redirect_uri 与该应用登记的地址不一致'

    if response_type != 'code':
        return None, None, None, f'不支持的 response_type：{response_type or "（空）"}，本服务只支持 code'

    if not client.is_confidential and not code_challenge:
        return None, None, None, '公开客户端必须使用 PKCE（缺少 code_challenge）'

    if code_challenge and method not in ('S256', 'plain'):
        return None, None, None, 'code_challenge_method 只支持 S256 或 plain'

    # 公开客户端强制 S256：plain 方式里 code_challenge 就等于 code_verifier 本身，
    # 会出现在授权 URL 上（历史记录、Referer、日志），等于把校验值写在明面上。
    if not client.is_confidential and method != 'S256':
        return None, None, None, '公开客户端必须使用 S256（plain 方式会把校验值暴露在 URL 里）'

    allowed = client.scope_list()
    requested = [s for s in raw_scope.split() if s] or ['profile']

    unknown = [s for s in requested if s not in OAUTH_SCOPES]
    if unknown:
        return None, None, None, f'不支持的 scope：{" ".join(unknown)}'

    not_allowed = [s for s in requested if s not in allowed]
    if not_allowed:
        return None, None, None, f'该应用没有 {" ".join(not_allowed)} 的权限'

    return client, redirect_uri, ' '.join(requested), None

def _issue_tokens(client_id, user_id, scope, grant_id):
    """签发一对新令牌，返回 (access_token 明文, refresh_token 明文, access 有效期秒数)"""
    access_token = secrets.token_urlsafe(32)
    refresh_token = secrets.token_urlsafe(32)
    now = utcnow()

    db.session.add(OAuthToken(
        token_hash=_hash_secret(access_token),
        kind='access',
        client_id=client_id,
        user_id=user_id,
        scope=scope,
        grant_id=grant_id,
        created_at=now,
        expires_at=now + timedelta(seconds=OAUTH_ACCESS_TTL),
    ))
    db.session.add(OAuthToken(
        token_hash=_hash_secret(refresh_token),
        kind='refresh',
        client_id=client_id,
        user_id=user_id,
        scope=scope,
        grant_id=grant_id,
        created_at=now,
        expires_at=now + timedelta(seconds=OAUTH_REFRESH_TTL),
    ))
    return access_token, refresh_token, OAUTH_ACCESS_TTL

def _revoke_grant(grant_id):
    """作废一次授权产生的全部令牌和未用的授权码（不 commit）"""
    OAuthToken.query.filter(
        OAuthToken.grant_id == grant_id,
        OAuthToken.revoked.is_(False),
    ).update({'revoked': True}, synchronize_session=False)
    OAuthAuthorizationCode.query.filter(
        OAuthAuthorizationCode.grant_id == grant_id,
        OAuthAuthorizationCode.used.is_(False),
    ).update({'used': True}, synchronize_session=False)

def _active_grant_for(user_id, client_id):
    """找出这个应用给这个玩家还有效的那条授权（grant），没有就返回 None

    同一个应用每次登录都会重新走授权码流程。如果每次都新开一个 grant，
    玩家"授权管理"里就会冒出一堆同一个应用的条目，每次登录都能点一次"取消授权"，
    这显然不符合常理——玩家授权的是"这个应用可以读我的信息"，不是"这一次登录"。
    所以再次授权时复用原来那条 grant：一个应用对一个玩家只有一条授权。
    """
    row = (OAuthToken.query
           .filter_by(user_id=user_id, client_id=client_id, kind='refresh', revoked=False)
           .filter(OAuthToken.expires_at > utcnow())
           .order_by(OAuthToken.created_at.desc())
           .first())
    return row.grant_id if row else None

def _revoke_tokens_of_grant(grant_id):
    """只作废这条授权名下的令牌（不 commit，也不碰授权码）"""
    OAuthToken.query.filter(
        OAuthToken.grant_id == grant_id,
        OAuthToken.revoked.is_(False),
    ).update({'revoked': True}, synchronize_session=False)

def _find_token(value, kind=None):
    if not value:
        return None
    query = OAuthToken.query.filter_by(token_hash=_hash_secret(value))
    if kind:
        query = query.filter_by(kind=kind)
    return query.first()

def _token_is_active(row):
    return row is not None and not row.revoked and row.expires_at > utcnow()

# /oauth/token 的简易限流（防止有人拿它当密码哈希爆破入口）
_oauth_token_hits = {}

def _oauth_token_rate_limited():
    client_ip = request.remote_addr or 'unknown'
    now = datetime.now().timestamp()
    hits = [t for t in _oauth_token_hits.get(client_ip, []) if now - t < 60]
    if len(hits) >= 60:
        _oauth_token_hits[client_ip] = hits
        return True
    hits.append(now)
    _oauth_token_hits[client_ip] = hits
    return False

@bp.route('/.well-known/oauth-authorization-server')
def oauth_metadata():
    """OAuth 2.0 授权服务器元数据（RFC 8414），第三方可以自动发现所有端点"""
    issuer = _oauth_issuer()
    return {
        'issuer': issuer,
        'authorization_endpoint': f'{issuer}/oauth/authorize',
        'token_endpoint': f'{issuer}/oauth/token',
        'userinfo_endpoint': f'{issuer}/oauth/userinfo',
        'revocation_endpoint': f'{issuer}/oauth/revoke',
        'introspection_endpoint': f'{issuer}/oauth/introspect',
        'scopes_supported': list(OAUTH_SCOPES.keys()),
        'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token'],
        'token_endpoint_auth_methods_supported': ['client_secret_basic', 'client_secret_post', 'none'],
        'revocation_endpoint_auth_methods_supported': ['client_secret_basic', 'client_secret_post'],
        'code_challenge_methods_supported': ['S256'],
        'service_documentation': f'{issuer}/docs/oauth',
    }, 200, {'Cache-Control': 'no-store'}

@bp.route('/oauth/authorize', methods=['GET', 'POST'])
def oauth_authorize():
    """授权页：玩家在这里看到"某某应用想读取你的信息"，然后同意或拒绝"""
    source = request.form if request.method == 'POST' else request.args

    client, redirect_uri, scope, error = _validate_authorize_request(source)
    state = (source.get('state') or '').strip()

    if error:
        # 这些都属于第三方接入方写错了代码，直接用页面告诉他们，不跳转
        return render_template('oauth_error.html', message=error), 400

    # 会话校验：和 login_required 用同一套规则。
    # 这里以前只判断 "username" in session，导致：
    #   · 闲置超时的会话还能批准授权
    #   · 改过密码之后，别处被盗的旧会话还能批准授权
    # 授权是"把用户名/邮箱/MC ID 交给第三方"，属于敏感操作，必须同样严格。
    user, _reason = current_user_or_none()
    if user is None:
        session['oauth_pending'] = request.full_path.rstrip('?')
        return redirect(url_for('login'))

    if request.method == 'POST':
        # 玩家点了"拒绝"
        if (request.form.get('decision') or '') != 'approve':
            audit("OAuth 授权被拒绝", user=user.username, client=client.client_id,
                  scope=scope, ip=client_ip())
            return redirect(_append_query(redirect_uri, {'error': 'access_denied', 'state': state}))

        code = secrets.token_urlsafe(32)
        now = utcnow()
        db.session.add(OAuthAuthorizationCode(
            code_hash=_hash_secret(code),
            client_id=client.client_id,
            user_id=user.id,
            redirect_uri=redirect_uri,
            scope=scope,
            code_challenge=(source.get('code_challenge') or '').strip() or None,
            code_challenge_method=(source.get('code_challenge_method') or '').strip() or None,
            grant_id=_active_grant_for(user.id, client.client_id) or secrets.token_hex(16),
            created_at=now,
            expires_at=now + timedelta(seconds=OAUTH_CODE_TTL),
        ))
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            log.exception("生成授权码失败: %s", e)
            return render_template('oauth_error.html', message='服务器内部错误，请稍后重试'), 500

        audit("OAuth 授权同意", user=user.username, client=client.client_id,
              scope=scope, ip=client_ip())
        return redirect(_append_query(redirect_uri, {'code': code, 'state': state}))

    return render_template(
        'oauth_authorize.html',
        client_name=client.name,
        redirect_uri=redirect_uri,
        redirect_host=urlsplit(redirect_uri).netloc,
        scopes=[(s, OAUTH_SCOPES.get(s, s)) for s in scope.split()],
        username=user.username,
        is_public_client=not client.is_confidential,
        state=state,
        client_id=client.client_id,
        scope_value=scope,
        code_challenge=(source.get('code_challenge') or '').strip(),
        code_challenge_method=(source.get('code_challenge_method') or '').strip(),
    )

@bp.route('/oauth/token', methods=['POST'])
def oauth_token():
    """令牌端点：用授权码换令牌，或用刷新令牌换新令牌

    这是机器对机器的接口，所以必须豁免 CSRF（它没有浏览器会话），
    安全性由 client_secret / PKCE / 一次性授权码来保证。
    """
    if _oauth_token_rate_limited():
        return _oauth_json({'error': 'temporarily_unavailable',
                            'error_description': '请求过于频繁，请稍后再试'}, 429)

    client, error = _oauth_client_auth()
    if error:
        payload, status = error
        return _oauth_json(payload, status)

    grant_type = (request.form.get('grant_type') or '').strip()

    # ---------- 用授权码换令牌 ----------
    if grant_type == 'authorization_code':
        code_value = (request.form.get('code') or '').strip()
        redirect_uri = (request.form.get('redirect_uri') or '').strip()
        verifier = (request.form.get('code_verifier') or '').strip()

        if not code_value:
            return _oauth_json({'error': 'invalid_request', 'error_description': '缺少 code'}, 400)

        row = OAuthAuthorizationCode.query.filter_by(code_hash=_hash_secret(code_value)).first()
        if not row or row.client_id != client.client_id:
            return _oauth_json({'error': 'invalid_grant', 'error_description': '授权码无效'}, 400)
        if row.used:
            # 授权码被重复使用：按规范应该把这个 grant 已经发出去的令牌全部作废
            _revoke_grant(row.grant_id)
            db.session.commit()
            return _oauth_json({'error': 'invalid_grant', 'error_description': '授权码已被使用'}, 400)
        if row.expires_at <= utcnow():
            return _oauth_json({'error': 'invalid_grant', 'error_description': '授权码已过期'}, 400)
        if redirect_uri and redirect_uri != row.redirect_uri:
            return _oauth_json({'error': 'invalid_grant', 'error_description': 'redirect_uri 与授权时不一致'}, 400)

        if row.code_challenge:
            if not _pkce_matches(verifier, row.code_challenge, row.code_challenge_method):
                return _oauth_json({'error': 'invalid_grant', 'error_description': 'PKCE 校验失败（code_verifier 不匹配）'}, 400)
        elif not client.is_confidential:
            return _oauth_json({'error': 'invalid_grant', 'error_description': '公开客户端必须使用 PKCE'}, 400)

        row.used = True
        # 再次登录时，这条授权名下之前那几次登录的令牌就地作废：
        # 一个应用对一个玩家只留最新一次登录的令牌，旧的不再一直挂着。
        _revoke_tokens_of_grant(row.grant_id)
        # 顺手清理历史数据：上线前同一个应用可能已经攒了好几条 grant，
        # 玩家这次登录之后就都作废掉，只留下复用到的这条
        OAuthToken.query.filter(
            OAuthToken.user_id == row.user_id,
            OAuthToken.client_id == row.client_id,
            OAuthToken.grant_id != row.grant_id,
            OAuthToken.revoked.is_(False),
        ).update({'revoked': True}, synchronize_session=False)
        access_token, refresh_token, expires_in = _issue_tokens(
            client.client_id, row.user_id, row.scope, row.grant_id
        )
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            log.exception("签发令牌失败: %s", e)
            return _oauth_json({'error': 'server_error'}, 500)

        log.info("OAuth 签发令牌 client=%s user_id=%s scope=%s ip=%s",
                 client.client_id, row.user_id, row.scope, client_ip())
        return _oauth_json({
            'access_token': access_token,
            'token_type': 'Bearer',
            'expires_in': expires_in,
            'refresh_token': refresh_token,
            'scope': row.scope,
        })

    # ---------- 用刷新令牌换新令牌 ----------
    if grant_type == 'refresh_token':
        refresh_value = (request.form.get('refresh_token') or '').strip()
        row = _find_token(refresh_value, kind='refresh')
        if not row or row.client_id != client.client_id:
            return _oauth_json({'error': 'invalid_grant', 'error_description': 'refresh_token 无效'}, 400)
        if row.revoked:
            return _oauth_json({'error': 'invalid_grant', 'error_description': 'refresh_token 已被撤销'}, 400)
        if row.expires_at <= utcnow():
            return _oauth_json({'error': 'invalid_grant', 'error_description': 'refresh_token 已过期，请重新授权'}, 400)

        # 刷新时可以把 scope 收窄，但不能扩大
        requested = (request.form.get('scope') or '').strip()
        scope = row.scope
        if requested:
            narrowed = [s for s in requested.split() if s]
            if not set(narrowed).issubset(set(row.scope.split())):
                return _oauth_json({'error': 'invalid_scope', 'error_description': '不能申请比原授权更大的 scope'}, 400)
            scope = ' '.join(narrowed)

        # 令牌轮换：旧的这一对立刻作废，发新的
        _revoke_grant(row.grant_id)
        access_token, refresh_token, expires_in = _issue_tokens(
            client.client_id, row.user_id, scope, row.grant_id
        )
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            log.exception("刷新令牌失败: %s", e)
            return _oauth_json({'error': 'server_error'}, 500)

        log.info("OAuth 刷新令牌 client=%s user_id=%s scope=%s ip=%s",
                 client.client_id, row.user_id, scope, client_ip())
        return _oauth_json({
            'access_token': access_token,
            'token_type': 'Bearer',
            'expires_in': expires_in,
            'refresh_token': refresh_token,
            'scope': scope,
        })

    return _oauth_json({'error': 'unsupported_grant_type',
                        'error_description': f'不支持的 grant_type：{grant_type or "（空）"}'}, 400)

@bp.route('/oauth/userinfo', methods=['GET', 'POST'])
def oauth_userinfo():
    """用访问令牌读取玩家资料（第三方拿这个来确认"登录的人是谁"）"""
    token_value = _bearer_token()
    row = _find_token(token_value, kind='access')

    if not _token_is_active(row):
        return {'error': 'invalid_token'}, 401, {
            'WWW-Authenticate': 'Bearer error="invalid_token"',
            'Cache-Control': 'no-store',
        }

    user = User.query.filter_by(id=row.user_id).first()
    if not user:
        return {'error': 'invalid_token'}, 401, {'WWW-Authenticate': 'Bearer error="invalid_token"'}

    scopes = row.scope.split()
    data = {
        'sub': str(user.id),              # 稳定的用户标识，第三方应该存这个
        'preferred_username': user.username,
        'name': user.username,
        'scope': row.scope,
    }
    if 'email' in scopes:
        data['email'] = user.email
        data['email_verified'] = bool(user.email_verified)
    if 'minecraft' in scopes:
        data['mc_ids'] = [mc for mc in (user.mc_id1, user.mc_id2) if mc]

    return data, 200, {'Cache-Control': 'no-store'}

@bp.route('/oauth/revoke', methods=['POST'])
def oauth_revoke():
    """撤销令牌（RFC 7009）。撤销其中任何一个，同一次授权的全部令牌一起失效。"""
    client, error = _oauth_client_auth()
    if error:
        payload, status = error
        return _oauth_json(payload, status)

    token_value = (request.form.get('token') or '').strip()
    row = _find_token(token_value)

    # 按规范：不管令牌存不存在、是不是这个应用的，都返回 200
    if row and row.client_id == client.client_id:
        _revoke_grant(row.grant_id)
        try:
            db.session.commit()
            log.info("OAuth 撤销令牌 client=%s user_id=%s kind=%s ip=%s",
                     row.client_id, row.user_id, row.kind, client_ip())
        except Exception as e:
            db.session.rollback()
            log.exception("撤销令牌失败: %s", e)

    return '', 200, {'Cache-Control': 'no-store'}

@bp.route('/oauth/introspect', methods=['POST'])
def oauth_introspect():
    """校验令牌是否有效（RFC 7662），给需要自己验令牌的资源服务器用"""
    client, error = _oauth_client_auth()
    if error:
        payload, status = error
        return _oauth_json(payload, status)

    row = _find_token((request.form.get('token') or '').strip())
    if not _token_is_active(row) or row.client_id != client.client_id:
        return _oauth_json({'active': False})

    return _oauth_json({
        'active': True,
        'client_id': row.client_id,
        'scope': row.scope,
        'sub': str(row.user_id),
        'token_type': 'Bearer',
        'iat': _epoch(row.created_at),
        'exp': _epoch(row.expires_at),
    })

@bp.route('/oauth/revoke-grant', methods=['POST'])
@_require_login
def oauth_revoke_grant():
    """玩家自己在首页撤销某个第三方应用的授权

    卡片上一个应用只有一条，所以这里按 client_id 撤销：这个应用给当前玩家
    签发过的令牌（历史上每次登录留下的）全部作废，还没换令牌的授权码也一起作废。
    也兼容老页面提交上来的 grant_id（浏览器刷新前加载的旧页面）。
    """
    client_id = (request.form.get('client_id') or '').strip()
    legacy_grant = (request.form.get('grant_id') or '').strip()
    user = User.query.filter_by(username=session['username']).first()

    if user and not client_id and legacy_grant:
        owned = OAuthToken.query.filter_by(grant_id=legacy_grant, user_id=user.id).first()
        client_id = owned.client_id if owned else ''

    if user and client_id:
        rows = OAuthToken.query.filter_by(
            user_id=user.id, client_id=client_id, revoked=False).all()
        for grant_id in {r.grant_id for r in rows}:
            _revoke_grant(grant_id)
        # 取消授权后，玩家手上还没换令牌的授权码也得作废，否则他能接着把流程走完
        OAuthAuthorizationCode.query.filter_by(
            user_id=user.id, client_id=client_id, used=False,
        ).update({'used': True}, synchronize_session=False)

        try:
            db.session.commit()
            audit("玩家取消第三方授权", user=user.username, client=client_id, ip=client_ip())
        except Exception as e:
            db.session.rollback()
            log.exception("撤销授权失败: %s", e)

    return redirect(url_for('index'))

def authorized_apps_for(user):
    """玩家授权过的第三方应用列表（首页那张卡片用）

    一个应用只显示一条：同一个应用反复登录会签出好几对令牌，按令牌记录逐条显示
    的话页面上就会出现好几条一模一样的应用，玩家会以为自己授权了好几个。
    这里按 client_id 合并：权限取并集，时间取最近一次授权。
    """
    rows = (OAuthToken.query
            .filter_by(user_id=user.id, kind='refresh', revoked=False)
            .filter(OAuthToken.expires_at > utcnow())
            .order_by(OAuthToken.created_at.desc())
            .all())

    apps = {}
    for row in rows:
        app = apps.get(row.client_id)
        if app is None:
            client = OAuthClient.query.filter_by(client_id=row.client_id).first()
            app = apps[row.client_id] = {
                'client_id': row.client_id,
                'client_name': client.name if client else row.client_id,
                'scopes': [],
                # 查询是按时间倒序的，第一次遇到这个应用就是最近一次授权
                # created_at 存的是 UTC，显示前转成本机时区，否则中国用户会看到差 8 小时的时间
                'created_at': datetime.fromtimestamp(_epoch(row.created_at)).strftime('%Y-%m-%d %H:%M'),
            }
        for scope in row.scope.split():
            label = OAUTH_SCOPES.get(scope, scope)
            if label not in app['scopes']:
                app['scopes'].append(label)
    return list(apps.values())


# 保留给 app.py / 工具脚本的公开名字（测试和后台仍通过 application._hash_secret 使用）。
__all__ = [
    '_hash_secret', '_epoch', '_oauth_issuer', '_oauth_token_hits',
    'authorized_apps_for', 'init_oauth', 'bp',
]
