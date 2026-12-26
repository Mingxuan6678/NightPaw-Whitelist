"""Microsoft 账号登录（本站作为 OAuth2 / OIDC 客户端）。

从原单文件 ``app.py`` 拆出，URL 与 endpoint 名称保持不变：
  /auth/microsoft → Microsoft → /auth/microsoft/callback
  /bind-microsoft、/unbind-microsoft、/complete-signup

本模块不反向导入 app.py。配置、日志、审计、会话校验等由 ``init_microsoft_auth`` 显式注入；
``_finish_pending_ms_bind`` 仍被 app.py 的普通密码登录流程调用。
"""

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime
from urllib.parse import urlencode

import requests
from flask import redirect, render_template, request, session, url_for
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from .extensions import db
from .models import User

# ---- 运行时依赖（init_microsoft_auth 注入，避免循环导入 app.py）----
log = None
audit = None
client_ip = None
mask_email = None
current_user_or_none = None
login_required = None
validate_email_format = None
_clear_session = None
MS_TENANT = 'common'
MS_REDIRECT_URI = ''
MS_LOGIN_ENABLED = False
MS_AUTO_CREATE = False
MS_LINK_BY_EMAIL = False
MS_CLIENT_ID = ''
MS_CLIENT_SECRET = ''
TURNSTILE_SITE_KEY = ''


def init_microsoft_auth(app, **runtime):
    """注入 app.py 的运行时函数并注册 Microsoft 登录路由。"""
    globals().update(runtime)
    routes = (
        ('/auth/microsoft', 'ms_login', ms_login, ('GET',), False),
        ('/bind-microsoft', 'bind_microsoft_start', bind_microsoft_start, ('GET',), True),
        ('/unbind-microsoft', 'unbind_microsoft', unbind_microsoft, ('POST',), True),
        ('/auth/microsoft/callback', 'ms_callback', ms_callback, ('GET',), False),
        ('/complete-signup', 'complete_signup', complete_signup, ('GET', 'POST'), False),
    )
    for rule, endpoint, view, methods, needs_login in routes:
        if needs_login:
            view = login_required(view)
        app.add_url_rule(rule, endpoint=endpoint, view_func=view, methods=methods)
    return app


# ================================================================
# 使用 Microsoft 账号登录（本站作为 OAuth2 / OIDC 客户端）
#
# 流程：
#   /auth/microsoft        → Microsoft 登录页 → /auth/microsoft/callback
#   /bind-microsoft        → 已登录用户把 Microsoft 身份绑到当前账号
#   /complete-signup       → 第一次用 Microsoft 登录、还没有站内账号时，设置用户名 + 密码
#   - state / PKCE verifier 都放 session，回调时校验并一次性消费
#   - 身份以 OIDC userinfo 为准（用 access_token 直连 HTTPS，不自己解 JWT）
#   - 邮箱命中已有账号时自动绑定；否则不急着建号，先让玩家自己定用户名和密码
# ================================================================

def _ms_authorize_endpoint():
    return f'https://login.microsoftonline.com/{MS_TENANT}/oauth2/v2.0/authorize'

def _ms_token_endpoint():
    return f'https://login.microsoftonline.com/{MS_TENANT}/oauth2/v2.0/token'

# Microsoft 的 OIDC userinfo 端点（用 access_token 换玩家资料）
_MS_USERINFO_ENDPOINT = 'https://graph.microsoft.com/oidc/userinfo'
# 只申请登录必需的权限：openid（OIDC 用户信息）+ profile（name）+ email（邮箱）
_MS_SCOPE = 'openid profile email'

def _ms_pkce_pair():
    """生成 PKCE 的 code_verifier / code_challenge（S256）"""
    verifier = secrets.token_urlsafe(64)          # 43~128 字符
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')
    return verifier, challenge

def _unique_username_from(email, display_name=''):
    """从 Microsoft 返回的邮箱/昵称里造一个合法且不重复的用户名"""
    source = email.split('@', 1)[0] if email and '@' in email else (display_name or 'user')
    base = re.sub(r'[^A-Za-z0-9_]', '_', source).strip('_') or 'user'
    base = base[:20]
    if len(base) < 3:
        base = (base + 'user')[:20]
    candidate = base
    n = 1
    while User.query.filter_by(username=candidate).first():
        suffix = str(n)
        candidate = base[:20 - len(suffix)] + suffix
        n += 1
        if n > 9999:
            candidate = 'user' + secrets.token_hex(2)
            break
    return candidate

def _render_login_error(message):
    """Microsoft 登录失败时回到登录页显示原因"""
    return render_template('login.html', site_key=TURNSTILE_SITE_KEY, error=message)

def _ms_login_session(user):
    """Microsoft 登录成功后写会话（和密码登录用同一套字段）"""
    session['username'] = user.username
    session['role'] = user.role
    session['last_activity'] = datetime.now().timestamp()
    session['login_at'] = datetime.now().timestamp()
    session['sv'] = user.session_version or 0

def _after_login_redirect():
    """登录完成后回到原来的 OAuth 授权页（如果有），否则回首页"""
    pending = session.pop('oauth_pending', None)
    if pending and pending.startswith('/oauth/authorize'):
        return redirect(pending)
    return redirect(url_for('index'))

def _bind_microsoft_identity(user, ms_sub):
    """把 Microsoft 身份绑到 user；成功返回 None，失败返回给用户看的错误"""
    if not ms_sub:
        return '没有拿到 Microsoft 账号标识。'
    if user.microsoft_oid == ms_sub:
        return None  # 已经绑的就是这个
    other = User.query.filter_by(microsoft_oid=ms_sub).first()
    if other is not None and other.id != user.id:
        return '这个 Microsoft 账号已经绑定了另一个站内账号，不能重复绑定。'
    user.microsoft_oid = ms_sub
    return None

def _finish_pending_ms_bind(user):
    """从 Microsoft 注册页转去登录老账号时，session 里会留一个待绑定的 Microsoft 身份；
    登录成功后顺手绑上。返回 'ok' / 'conflict' / 'error' / None。"""
    pending = session.pop('ms_pending', None)
    if not pending or not pending.get('sub'):
        return None
    if (datetime.now().timestamp() - (pending.get('ts') or 0)) > 600:
        return None
    if _bind_microsoft_identity(user, pending['sub']):
        return 'conflict'
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.warning('绑定 Microsoft 失败: %s', e)
        return 'error'
    audit('Microsoft 绑定成功', user=user.username, ip=client_ip())
    return 'ok'

def _ms_redirect_to_authorize():
    """把当前请求跳去 Microsoft 登录页（登录 / 绑定共用）"""
    redirect_uri = MS_REDIRECT_URI or url_for('ms_callback', _external=True)
    state = secrets.token_urlsafe(32)
    verifier, challenge = _ms_pkce_pair()

    # 一次性放进 session，回调时取出来用
    session['ms_state'] = state
    session['ms_verifier'] = verifier
    session['ms_redirect_uri'] = redirect_uri

    params = {
        'client_id': MS_CLIENT_ID,
        'response_type': 'code',
        'redirect_uri': redirect_uri,
        'response_mode': 'query',
        'scope': _MS_SCOPE,
        'state': state,
        'code_challenge': challenge,
        'code_challenge_method': 'S256',
    }
    return redirect(_ms_authorize_endpoint() + '?' + urlencode(params))

def ms_login():
    """点「使用 Microsoft 登录」后直接跳 Microsoft（不再经过 Turnstile 验证页）。"""
    if not MS_LOGIN_ENABLED:
        return redirect(url_for('login'))
    # 普通登录：清掉绑定 / 待注册意图，直接开始 OAuth。
    session.pop('ms_bind_uid', None)
    session.pop('ms_pending', None)
    return _ms_redirect_to_authorize()

def bind_microsoft_start():
    """已登录用户把 Microsoft 身份绑到当前账号（直接跳 Microsoft）。"""
    if not MS_LOGIN_ENABLED:
        return redirect(url_for('index'))
    user, _reason = current_user_or_none()
    if user is None:
        return redirect(url_for('login'))
    if user.microsoft_oid:
        return redirect(url_for('index', bind='already'))
    session['ms_bind_uid'] = user.id
    session.pop('ms_pending', None)
    return _ms_redirect_to_authorize()

def unbind_microsoft():
    """解绑当前账号的 Microsoft 登录（解绑后仍可用用户名/邮箱 + 密码登录）"""
    user, _reason = current_user_or_none()
    if user is None:
        return redirect(url_for('login'))
    if not user.microsoft_oid:
        return redirect(url_for('index', bind='not-bound'))
    user.microsoft_oid = None
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.exception('解绑 Microsoft 失败: %s', e)
        return redirect(url_for('index', bind='error'))
    audit('Microsoft 解绑', user=user.username, ip=client_ip())
    return redirect(url_for('index', bind='unbound'))

def ms_callback():
    """Microsoft 登录完成后的回调：换令牌 → 取资料 → 登录/建号"""
    if not MS_LOGIN_ENABLED:
        return redirect(url_for('login'))

    # 用户在 Microsoft 页面点了取消 / 拒绝授权
    if request.args.get('error'):
        log.info('Microsoft 登录被取消/拒绝: %s %s',
                 request.args.get('error'), request.args.get('error_description', ''))
        return _render_login_error('你取消了 Microsoft 登录，或没有完成授权。')

    state = (request.args.get('state') or '').strip()
    expected_state = session.pop('ms_state', None)
    verifier = session.pop('ms_verifier', None)
    redirect_uri = session.pop('ms_redirect_uri', None) or MS_REDIRECT_URI or url_for('ms_callback', _external=True)

    if not expected_state or not state or not hmac.compare_digest(state, expected_state):
        audit('Microsoft 登录-状态校验失败', ip=client_ip())
        return _render_login_error('登录状态已失效，请重新点击「使用 Microsoft 登录」。')

    code = (request.args.get('code') or '').strip()
    if not code:
        return _render_login_error('Microsoft 没有返回授权码，请重试。')

    # 1) 授权码换令牌
    try:
        token_resp = requests.post(_ms_token_endpoint(), data={
            'client_id': MS_CLIENT_ID,
            'client_secret': MS_CLIENT_SECRET,
            'code': code,
            'redirect_uri': redirect_uri,
            'grant_type': 'authorization_code',
            'scope': _MS_SCOPE,
            'code_verifier': verifier or '',
        }, timeout=10)
        token_data = token_resp.json()
    except requests.RequestException as e:
        log.error('连接 Microsoft 令牌端点失败: %s', e)
        return _render_login_error('连接 Microsoft 失败，请稍后重试。')
    except ValueError:
        log.error('Microsoft 令牌端点返回内容无法解析')
        return _render_login_error('Microsoft 登录失败，请稍后重试。')

    access_token = (token_data or {}).get('access_token')
    if not access_token:
        log.error('Microsoft 换令牌失败: %s',
                  {k: token_data.get(k) for k in ('error', 'error_description')} if token_data else None)
        return _render_login_error('Microsoft 登录失败，请稍后重试。')

    # 2) 用 access_token 取玩家资料
    try:
        info_resp = requests.get(_MS_USERINFO_ENDPOINT,
                                 headers={'Authorization': 'Bearer ' + access_token}, timeout=10)
        info = info_resp.json()
    except requests.RequestException as e:
        log.error('连接 Microsoft userinfo 失败: %s', e)
        return _render_login_error('获取 Microsoft 账号信息失败，请稍后重试。')
    except ValueError:
        return _render_login_error('获取 Microsoft 账号信息失败，请稍后重试。')

    ms_sub = str((info or {}).get('sub') or '').strip()
    email = str((info or {}).get('email') or (info or {}).get('preferred_username') or '').strip()
    display_name = str((info or {}).get('name') or '').strip()

    if not ms_sub:
        log.error('Microsoft userinfo 没有返回 sub: %s', info)
        return _render_login_error('无法从 Microsoft 获取账号标识，请重试。')

    # 3) 处理：绑定 / 登录 / 待注册
    bind_uid = session.pop('ms_bind_uid', None)
    if bind_uid is not None:
        # ---- 把 Microsoft 身份绑到当前登录的账号 ----
        user, _reason = current_user_or_none()
        if user is None or user.id != bind_uid:
            return _render_login_error('登录状态已失效，请重新登录后再绑定。')
        err = _bind_microsoft_identity(user, ms_sub)
        if err:
            audit('Microsoft 绑定失败', user=user.username, ip=client_ip(), reason=err)
            return redirect(url_for('index', bind='conflict'))
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            log.exception('绑定 Microsoft 失败: %s', e)
            return redirect(url_for('index', bind='error'))
        audit('Microsoft 绑定成功', user=user.username, ip=client_ip())
        return redirect(url_for('index', bind='ok'))

    # ---- 登录：先按 Microsoft 身份找，再按邮箱找 ----
    user = User.query.filter_by(microsoft_oid=ms_sub).first()
    linked = False

    if user is None and email and MS_LINK_BY_EMAIL:
        existing = User.query.filter(func.lower(User.email) == email.lower()).first()
        if existing is not None:
            if existing.microsoft_oid and existing.microsoft_oid != ms_sub:
                audit('Microsoft 登录-邮箱已绑定其他身份', user=existing.username,
                      email=mask_email(email), ip=client_ip())
                return _render_login_error('这个邮箱已经绑定过另一个 Microsoft 账号，请用原来的方式登录。')
            existing.microsoft_oid = ms_sub
            user = existing
            linked = True

    if user is not None:
        user.last_login_ip = request.remote_addr or None
        user.last_login_at = datetime.now()
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            log.exception('Microsoft 登录写库失败: %s', e)
            return _render_login_error('登录失败，请稍后重试。')
        session.pop('ms_pending', None)
        _ms_login_session(user)
        audit('Microsoft 登录成功', user=user.username, ip=client_ip(), linked=linked)
        return _after_login_redirect()

    # ---- 没有匹配的站内账号：先别建号，让玩家自己定用户名和密码 ----
    if not MS_AUTO_CREATE:
        audit('Microsoft 登录-账号不存在', email=mask_email(email), ip=client_ip())
        return _render_login_error('这个 Microsoft 账号还没有对应的站内账号，请先注册，或联系管理员。')
    if not email or not validate_email_format(email):
        audit('Microsoft 登录-邮箱缺失', ms_sub=ms_sub, ip=client_ip())
        return _render_login_error('Microsoft 没有返回可用的邮箱地址，无法注册。请改用密码登录或联系管理员。')

    session['ms_pending'] = {
        'sub': ms_sub,
        'email': email,
        'name': display_name,
        'ts': datetime.now().timestamp(),
    }
    return redirect(url_for('complete_signup'))

def complete_signup():
    """第一次用 Microsoft 登录、还没有站内账号时：让他设置用户名 + 密码"""
    if not MS_LOGIN_ENABLED:
        return redirect(url_for('login'))

    pending = session.get('ms_pending')
    if (not pending or not pending.get('sub')
            or (datetime.now().timestamp() - (pending.get('ts') or 0)) > 600):
        session.pop('ms_pending', None)
        return redirect(url_for('login'))

    email = pending.get('email', '')
    suggested = _unique_username_from(email, pending.get('name', ''))

    def render_complete(error=None, form_username=None):
        return render_template(
            'complete_signup.html',
            error=error,
            email=email,
            suggested_username=form_username if form_username is not None else suggested,
        )

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')

        if not re.match(r'^[A-Za-z0-9_]{3,20}$', username):
            return render_complete('用户名格式不正确：只允许字母、数字和下划线，长度 3–20。', username)
        if len(password) < 8:
            return render_complete('密码长度至少为 8 位。', username)
        if password != confirm:
            return render_complete('两次输入的密码不一致。', username)
        if User.query.filter_by(username=username).first():
            return render_complete('这个用户名已经被占用了，换一个吧。', username)

        user = User(
            username=username,
            email=email,
            email_verified=True,
            password_hash=generate_password_hash(password),
            microsoft_oid=pending['sub'],
        )
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            audit('注册-并发冲突', user=username, email=mask_email(email), ip=client_ip())
            return render_complete('这个用户名 / 邮箱刚刚被占用了，请换一个用户名或重试。', username)
        except Exception as e:
            db.session.rollback()
            log.exception('Microsoft 注册建号失败: %s', e)
            return render_complete('创建账号失败，请稍后重试。', username)

        session.pop('ms_pending', None)
        _ms_login_session(user)
        audit('注册成功', user=user.username, email=mask_email(email),
              ip=client_ip(), via='microsoft')
        return _after_login_redirect()

    return render_complete()
