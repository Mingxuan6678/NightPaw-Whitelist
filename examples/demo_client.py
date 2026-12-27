"""落叶飘零 OAuth 接入示例 —— 一个"迷你论坛"

这个文件演示第三方应用怎么接入落叶飘零的账号登录，全部逻辑都在一个文件里，
可以直接跑起来看效果，也可以照抄到自己项目里。

它做了什么：
  1. 点"用落叶飘零账号登录" → 生成 PKCE 参数 → 跳转授权页
  2. 授权后回调 → 用授权码换令牌 → 用令牌读用户资料 → 显示出来
  3. 支持"刷新令牌"（演示令牌轮换）和"退出登录"

怎么跑：
  1. 先在后台「OAuth 应用管理」新建应用，设置 DEMO_CLIENT_ID 和 WHITELIST_BASE（见下）
  2. 启动 NPWL 本体（本地默认 5000 端口）：.venv\\Scripts\\python.exe -m npwl
  3. 启动这个示例：.venv\\Scripts\\python.exe examples\\demo_client.py
  4. 浏览器打开 http://localhost:8080

  注意：地址一律用 localhost，别用 127.0.0.1。
  Cloudflare Turnstile 的本地测试只认 localhost，用 IP 会被人机验证拦住。

关于 client_id：
  示例不内置任何生产 client_id 或生产域名，必须通过环境变量提供：
      WHITELIST_BASE / DEMO_CLIENT_ID / DEMO_CLIENT_SECRET / DEMO_REDIRECT_URI / DEMO_SCOPE
  本地默认回调是 http://localhost:8080/callback，请在新应用的登记里保持一致。

  注意：公开客户端没有 client_secret（因为前端藏不住），靠 PKCE 保证安全。
  如果你的应用是"服务端渲染的论坛"，应该用保密客户端（有 secret），
  这时设置 DEMO_CLIENT_SECRET 环境变量，下面的代码会自动改用 HTTP Basic 传密钥。
"""
import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode, urlparse, parse_qs

import requests
from flask import Flask, redirect, request, session

# ---------------------------------------------------------------- 配置
# 一律用 localhost：Cloudflare Turnstile 的本地测试只认 localhost，不认 127.0.0.1
WHITELIST_BASE = os.environ.get('WHITELIST_BASE', '').rstrip('/')
CLIENT_ID = os.environ.get('DEMO_CLIENT_ID', '')
CLIENT_SECRET = os.environ.get('DEMO_CLIENT_SECRET', '')
REDIRECT_URI = os.environ.get('DEMO_REDIRECT_URI', 'http://localhost:8080/callback')
SCOPE = os.environ.get('DEMO_SCOPE', 'profile minecraft')

if not WHITELIST_BASE:
    raise SystemExit('缺少环境变量 WHITELIST_BASE。本地示例：WHITELIST_BASE=http://localhost:5000')
if not CLIENT_ID:
    raise SystemExit('缺少环境变量 DEMO_CLIENT_ID。请先在后台新建一个 OAuth 应用（公开客户端即可）。')

app = Flask(__name__)
# 这个示例和主站都跑在 localhost 上，cookie 是按域名共享的（不管端口），
# 所以必须换个名字，否则两边的会话会互相覆盖。
app.config['SESSION_COOKIE_NAME'] = 'demo_session'
app.secret_key = os.environ.get('DEMO_SECRET_KEY') or secrets.token_hex(32)

ISSUER = WHITELIST_BASE


# ---------------------------------------------------------------- PKCE 工具
def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def new_verifier() -> str:
    """生成 code_verifier（43~128 字符的随机串）"""
    return _b64url(secrets.token_bytes(48))


def challenge_of(verifier: str) -> str:
    """code_challenge = base64url(sha256(verifier))，也就是 S256 方式"""
    return _b64url(hashlib.sha256(verifier.encode('ascii')).digest())


# ---------------------------------------------------------------- 页面
PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>迷你论坛 · 示例</title>
<style>
  :root { --brown:#8B5A2B; --orange:#FF8C42; --muted:#6c757d; }
  * { margin:0; padding:0; box-sizing:border-box; }
  body { font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         background: linear-gradient(135deg,#f8f9fa,#e9ecef); min-height:100vh;
         display:flex; align-items:center; justify-content:center; padding:24px; color:#212529; }
  .card { background:#fff; border-radius:16px; box-shadow:0 8px 32px rgba(0,0,0,.08);
          padding:36px; width:100%; max-width:520px; }
  h1 { font-size:19px; margin-bottom:6px; }
  .sub { color:var(--muted); font-size:13px; margin-bottom:22px; }
  .btn { display:inline-block; padding:11px 20px; border-radius:12px; text-decoration:none;
         font-weight:600; font-size:14px; border:none; cursor:pointer; font-family:inherit;
         background:linear-gradient(135deg,var(--brown),var(--orange)); color:#fff; }
  .btn.plain { background:#f1f3f5; color:var(--muted); }
  .row { display:flex; gap:10px; flex-wrap:wrap; margin-top:18px; }
  dl { margin:18px 0; font-size:14px; line-height:1.9; }
  dt { color:var(--muted); font-size:12px; }
  dd { font-weight:600; margin-bottom:8px; word-break:break-all; }
  pre { background:#f8f9fa; border:1px solid #e9ecef; border-radius:10px; padding:14px;
        font-size:12px; overflow-x:auto; line-height:1.6; }
  .err { background:rgba(220,53,69,.08); border:1px solid rgba(220,53,69,.25);
         color:#b02a37; border-radius:10px; padding:12px 14px; font-size:13px; margin-bottom:16px; }
  .notice { background:rgba(255,140,66,.10); border:1px solid rgba(255,140,66,.35);
            color:#8a4b00; border-radius:10px; padding:12px 14px; font-size:13px;
            line-height:1.7; margin-bottom:16px; }
  .tag { display:inline-block; background:#eef6ee; color:#2f6b3a; border-radius:6px;
         padding:2px 8px; font-size:12px; margin-left:6px; }
  a.back { color:var(--brown); font-size:13px; }
</style>
</head>
<body>
<div class="card">
{% if error %}
  <div class="err">{{ error }}</div>
{% endif %}

{% if notice %}
  <div class="notice">{{ notice }}</div>
{% endif %}

{% if user %}
  <h1>你好，{{ user.preferred_username }} 🍂</h1>
  <p class="sub">你正在用落叶飘零账号登录这个迷你论坛 <span class="tag">OAuth 授权成功</span></p>

  <dl>
    <dt>用户标识 sub（你自己数据库里应该存这个）</dt>
    <dd>{{ user.sub }}</dd>

    {% if user.email %}
    <dt>邮箱</dt>
    <dd>{{ user.email }}</dd>
    {% endif %}

    {% if user.mc_ids %}
    <dt>绑定的 Minecraft ID</dt>
    <dd>{{ user.mc_ids|join('、') }}</dd>
    {% endif %}

    <dt>拿到的权限（scope）</dt>
    <dd>{{ user.scope }}</dd>
  </dl>

  <details>
    <summary style="cursor:pointer; color:var(--muted); font-size:13px;">查看 userinfo 原始返回</summary>
    <pre>{{ raw }}</pre>
  </details>

  <div class="row">
    <a class="btn plain" href="/refresh">刷新令牌（演示轮换）</a>
    <a class="btn plain" href="/logout">退出登录 + 取消授权</a>
  </div>
  <p style="color:var(--muted); font-size:12px; margin-top:6px;">
    点上面这个"退出"会同时调用落叶飘零的撤销接口，把这个应用拿到的令牌作废；
    下次要再用就得重新授权。你也可以去落叶飘零首页的"第三方应用授权"卡片里单独取消。
  </p>
{% else %}
  <h1>迷你论坛</h1>
  <p class="sub">这是一个演示第三方接入的示例站点。它自己没有任何注册/登录功能，
     完全依赖落叶飘零的账号系统。</p>
  <div class="row">
    <a class="btn" href="/login">用落叶飘零账号登录</a>
  </div>
{% endif %}
</div>
</body>
</html>
"""


def render(**kwargs):
    from flask import render_template_string
    return render_template_string(PAGE, **kwargs)


# ---------------------------------------------------------------- 端口防呆
# 用 PyCharm 的 Flask 运行配置（或直接 flask run）启动时，端口默认是 5000，
# 会和落叶飘零主站撞车；而 Windows 允许多个进程绑定同一端口，先绑的那个继续收流量，
# 结果就是"打开主站却看到迷你论坛"。这里在第一次请求时大声提醒一次。
_warned_wrong_port = False


@app.before_request
def _warn_if_on_wrong_port():
    global _warned_wrong_port

    if _warned_wrong_port:
        return

    _warned_wrong_port = True
    port = request.host.rsplit(':', 1)[-1] if ':' in request.host else ''
    if port == '5000':
        print('!' * 70)
        print('警告：迷你论坛正跑在 5000 端口，会和落叶飘零主站冲突！')
        print('      flask run / PyCharm 的 Flask 配置默认就是 5000。')
        print('      请改用：python examples\\demo_client.py        # 默认 8080')
        print('      或者在运行配置里把端口改成 8080。')
        print('!' * 70)


# ---------------------------------------------------------------- 令牌失效的处理
REVOKED_NOTICE = (
    '落叶飘零那边已经取消了这次授权，所以你手里的令牌被作废了，这条路走不通。'
    '这是正常现象——取消授权就该立刻生效，否则「取消」就是假的。'
    '想继续用，请重新登录一次。'
)


def clear_login():
    """把本地会话里的登录状态和令牌全部清掉"""
    for key in ('tokens', 'user', 'raw_userinfo'):
        session.pop(key, None)


def token_error_text(resp):
    """把令牌端点的错误翻译成人话，而不是把原始 JSON 糊在页面上"""
    try:
        payload = resp.json()
    except ValueError:
        return f'令牌端点返回了无法解析的响应（HTTP {resp.status_code}）'

    error = payload.get('error', '')
    description = payload.get('error_description', '')

    if error in ('invalid_grant', 'invalid_token'):
        return REVOKED_NOTICE
    if error == 'invalid_client':
        return '客户端认证失败：client_id / client_secret 不对（检查配置）'
    if error == 'temporarily_unavailable':
        return '请求太频繁了，稍等一会再试'
    return f'令牌端点报错（HTTP {resp.status_code}）：{error} {description}'.strip()


def is_grant_invalid(resp):
    """判断这次失败是不是"授权已被取消/令牌已失效"这类正常情况"""
    try:
        return resp.json().get('error') in ('invalid_grant', 'invalid_token')
    except ValueError:
        return False


# ---------------------------------------------------------------- 路由
@app.route('/')
def home():
    user = session.get('user')
    raw = session.get('raw_userinfo', '')
    tokens = session.get('tokens') or {}

    # 带着令牌再问一次授权服务器：如果用户已经在落叶飘零那边取消了授权，
    # 这里会拿到 401。那就把本地登录状态清掉，而不是继续显示过期信息。
    if user and tokens.get('access_token'):
        try:
            check = requests.get(
                f'{ISSUER}/oauth/userinfo',
                headers={'Authorization': f"Bearer {tokens['access_token']}"},
                timeout=5,
            )
        except requests.RequestException:
            check = None  # 网络问题不当作授权失效

        if check is not None and check.status_code == 401:
            clear_login()
            return render(notice=REVOKED_NOTICE)
        if check is not None and check.status_code == 200:
            user = check.json()
            raw = check.text
            session['user'] = user
            session['raw_userinfo'] = raw

    return render(user=user, raw=raw)


@app.route('/login')
def login():
    """第一步：把用户送到授权页"""
    state = secrets.token_urlsafe(16)
    verifier = new_verifier()

    # 这两个必须存在自己的会话里，回调时要用
    session['oauth_state'] = state
    session['pkce_verifier'] = verifier

    params = {
        'response_type': 'code',
        'client_id': CLIENT_ID,
        'redirect_uri': REDIRECT_URI,
        'scope': SCOPE,
        'state': state,
        # 公开客户端必须带 PKCE；保密客户端带上也无害，所以这里一律带
        'code_challenge': challenge_of(verifier),
        'code_challenge_method': 'S256',
    }
    return redirect(f'{ISSUER}/oauth/authorize?{urlencode(params)}')


@app.route('/callback')
def callback():
    """第二步：拿授权码换令牌，再用令牌读资料"""
    # --- 先检查授权服务器是不是让我们出错了 ---
    if request.args.get('error'):
        return render(error=f"授权被拒绝或失败：{request.args.get('error')} "
                            f"{request.args.get('error_description', '')}")

    code = request.args.get('code', '')
    state = request.args.get('state', '')
    expected_state = session.pop('oauth_state', None)
    verifier = session.pop('pkce_verifier', None)

    # --- 一定校验 state，否则别人能构造链接把受害者登录到他的账号上 ---
    if not state or state != expected_state:
        return render(error='state 不匹配，这次授权不可信，已中止。')

    if not code:
        return render(error='回调里没有 code。')

    # --- 用授权码换令牌（这一步必须在服务端做）---
    token_data = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': REDIRECT_URI,
        'code_verifier': verifier,
    }
    headers = {}
    if CLIENT_SECRET:
        # 保密客户端：用 HTTP Basic 传 client_id / client_secret
        headers['Authorization'] = 'Basic ' + base64.b64encode(
            f'{CLIENT_ID}:{CLIENT_SECRET}'.encode()).decode()
    else:
        # 公开客户端：没有 secret，只带 client_id
        token_data['client_id'] = CLIENT_ID

    try:
        resp = requests.post(f'{ISSUER}/oauth/token', data=token_data,
                             headers=headers, timeout=10)
    except requests.RequestException as exc:
        return render(error=f'连不上授权服务器：{exc}')

    if resp.status_code != 200:
        if is_grant_invalid(resp):
            clear_login()
            return render(notice=token_error_text(resp))
        return render(error=token_error_text(resp))

    tokens = resp.json()
    session['tokens'] = tokens

    # --- 用访问令牌读用户资料 ---
    try:
        info_resp = requests.get(
            f'{ISSUER}/oauth/userinfo',
            headers={'Authorization': f"Bearer {tokens['access_token']}"},
            timeout=10,
        )
    except requests.RequestException as exc:
        return render(error=f'读取用户资料失败：{exc}')

    if info_resp.status_code != 200:
        # 401 可能是授权刚被取消，按"需要重新登录"处理而不是报错
        if info_resp.status_code == 401:
            clear_login()
            return render(notice=REVOKED_NOTICE)
        return render(error=f'读取用户资料失败（HTTP {info_resp.status_code}）：{info_resp.text}')

    userinfo = info_resp.json()
    session['user'] = userinfo
    session['raw_userinfo'] = info_resp.text
    return redirect('/')


@app.route('/refresh')
def refresh():
    """刷新令牌：演示"每次刷新都换新令牌"的轮换行为"""
    tokens = session.get('tokens') or {}
    refresh_token = tokens.get('refresh_token')
    if not refresh_token:
        return render(error='没有 refresh_token，请重新登录。')

    data = {'grant_type': 'refresh_token', 'refresh_token': refresh_token}
    headers = {}
    if CLIENT_SECRET:
        headers['Authorization'] = 'Basic ' + base64.b64encode(
            f'{CLIENT_ID}:{CLIENT_SECRET}'.encode()).decode()
    else:
        data['client_id'] = CLIENT_ID

    try:
        resp = requests.post(f'{ISSUER}/oauth/token', data=data, headers=headers, timeout=10)
    except requests.RequestException as exc:
        return render(error=f'连不上授权服务器：{exc}')

    if resp.status_code != 200:
        # 最常见的情况：玩家在落叶飘零那边取消了授权 → 刷新必然失败。
        # 这不是 bug，正确做法是清掉本地登录状态、请用户重新授权。
        if is_grant_invalid(resp):
            clear_login()
            return render(notice=token_error_text(resp))
        return render(error=token_error_text(resp))

    # 注意：旧的 refresh_token 已经失效了，必须把新的存回去
    session['tokens'] = resp.json()

    info_resp = requests.get(
        f'{ISSUER}/oauth/userinfo',
        headers={'Authorization': f"Bearer {session['tokens']['access_token']}"},
        timeout=10,
    )
    if info_resp.status_code == 200:
        session['user'] = info_resp.json()
        session['raw_userinfo'] = info_resp.text

    # 回到首页，页面上"刷新成功"的痕迹就是新令牌能读到资料
    return redirect('/')


@app.route('/logout')
def logout():
    """退出：顺手撤销令牌（演示撤销端点），然后把本地会话清掉"""
    tokens = session.get('tokens') or {}
    token_to_revoke = tokens.get('refresh_token') or tokens.get('access_token')
    if token_to_revoke:
        data = {'token': token_to_revoke}
        headers = {}
        if CLIENT_SECRET:
            headers['Authorization'] = 'Basic ' + base64.b64encode(
                f'{CLIENT_ID}:{CLIENT_SECRET}'.encode()).decode()
        else:
            data['client_id'] = CLIENT_ID
        try:
            requests.post(f'{ISSUER}/oauth/revoke', data=data, headers=headers, timeout=10)
        except requests.RequestException:
            pass  # 撤销失败不影响本地退出

    session.clear()
    return redirect('/')


if __name__ == '__main__':
    print('=' * 60)
    print('迷你论坛（OAuth 示例客户端）')
    print('  本站地址    : http://localhost:8080')
    print(f'  落叶飘零地址: {ISSUER}')
    print(f'  client_id   : {CLIENT_ID}')
    print(f'  客户端类型  : {"保密客户端（有 secret）" if CLIENT_SECRET else "公开客户端（PKCE）"}')
    print(f'  申请权限    : {SCOPE}')
    print(f'  回调地址    : {REDIRECT_URI}')
    print('=' * 60)
    print('提示：先确保落叶飘零本体已经在跑，再用浏览器打开 http://localhost:8080')
    print('      地址请用 localhost，不要用 127.0.0.1（Turnstile 本地测试只认 localhost）')
    # 监听 127.0.0.1：浏览器访问 localhost 时最终会连到 IPv4，
    # 而 cookie / 回调地址里用的仍然是 localhost 这个主机名。
    app.run(host='127.0.0.1', port=8080, debug=False)
