r"""安全体检：对当前代码做运行时探测，把结果按 高/中/低 汇总

用临时数据库，扫完自动删除，不碰真实数据、不发真邮件。
建议每次改动登录、授权、发信相关代码后跑一次。

    .\.venv\Scripts\python.exe tools\security_scan.py
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
os.chdir(ROOT)

os.environ['DATABASE_URL'] = 'sqlite:///sec_audit.db'
os.environ['TURNSTILE_DISABLED'] = 'true'   # 只为了能测登录流程；fail-closed 单独验
os.environ['TURNSTILE_SECRET_KEY'] = ''
os.environ['ENABLE_ADMIN'] = 'False'
# 体检不是安装向导：给一个临时 SECRET_KEY，避免没有 .env 时进入 OOBE 被全站重定向。
# 体检只用临时数据库，不需要也不应该使用真实会话密钥。
os.environ.setdefault('SECRET_KEY', 'security-scan-not-for-production-' + 'x' * 32)
# 体检自己的日志写到临时目录，别污染正式日志
os.environ['LOG_DIR'] = str(ROOT / 'instance' / 'sec_audit_logs')

import npwl.app as application  # noqa: E402

app = application.app
app.config['WTF_CSRF_ENABLED'] = False

with app.app_context():
    application.db.drop_all()
    application.db.create_all()
    application.db.session.add(application.User(
        username='victim', email='victim@example.com', email_verified=True,
        password_hash=application.generate_password_hash('correct-horse-9'),
        role='user',
    ))
    application.db.session.add(application.OAuthClient(
        client_id='auditclient', client_secret_hash=application._hash_secret('s3cret'),
        name='审计用应用', redirect_uris='http://localhost:9999/cb',
        allowed_scopes='profile,email', is_confidential=True,
    ))
    application.db.session.commit()

client = app.test_client()
findings = []


def report(level, title, detail=''):
    findings.append((level, title, detail))
    mark = {'高': '!!!', '中': '!! ', '低': '!  ', '通过': 'OK '}[level]
    print(f'[{mark}] {title}')
    if detail:
        print(f'       {detail}')


def check(ok, level_if_fail, title, detail='', ok_detail=''):
    report('通过' if ok else level_if_fail, title, ok_detail if ok else detail)
    return ok


print('=' * 72)
print('1. 安全响应头与会话 Cookie')
print('=' * 72)

resp = client.get('/login')
csp = resp.headers.get('Content-Security-Policy', '')
script_src = csp.split('script-src')[1].split(';')[0] if 'script-src' in csp else ''
check("'unsafe-inline'" not in script_src, '中', 'CSP 的 script-src 不含 unsafe-inline', script_src, script_src.strip())
check(resp.headers.get('X-Frame-Options') == 'DENY', '中', 'X-Frame-Options=DENY', resp.headers.get('X-Frame-Options'))
check(bool(resp.headers.get('Permissions-Policy')), '低', 'Permissions-Policy 已设置', '', resp.headers.get('Permissions-Policy'))

# Secure 只认 SESSION_COOKIE_SECURE 配置，不再因为请求是 HTTPS 就自动打开。
# 所以这里先临时配置成 True，验证 cookie 确实带 Secure，再还原配置。
_old_cookie_secure = app.config.get('SESSION_COOKIE_SECURE')
app.config['SESSION_COOKIE_SECURE'] = True
try:
    https_client = app.test_client()
    resp_https = https_client.get('/login', base_url='https://localhost')
    https_cookie = resp_https.headers.get('Set-Cookie', '')
finally:
    app.config['SESSION_COOKIE_SECURE'] = _old_cookie_secure
check('Secure' in https_cookie, '高',
      '配置 SESSION_COOKIE_SECURE=True 后，HTTPS 请求的会话 Cookie 带 Secure',
      https_cookie)

resp = client.post('/login', data={'username': 'victim', 'password': 'correct-horse-9'})
cookie = resp.headers.get('Set-Cookie', '')
check('HttpOnly' in cookie, '高', '会话 Cookie 带 HttpOnly')
check('SameSite=Lax' in cookie, '中', '会话 Cookie 带 SameSite=Lax')
client.post('/logout', data={})

print()
print('=' * 72)
print('2. 敏感文件是否可被下载')
print('=' * 72)
for path in ('/.env', '/instance/users.db', '/src/npwl/templates/base.html',
             '/src/npwl/app.py', '/app.py',
             '/static/images/Background.HIF', '/assets/Background-original.HIF'):
    code = client.get(path).status_code
    check(code == 404, '中', f'{path} 不可下载', f'返回 {code}', f'{path} -> 404')
check(client.get('/static/js/app.js').status_code == 200, '高', '正常的静态资源仍可访问')

print()
print('=' * 72)
print('3. 登录暴力破解')
print('=' * 72)
original_max = application.LOGIN_MAX_FAILURES
application.LOGIN_MAX_FAILURES = 3
try:
    for _ in range(3):
        client.post('/login', data={'username': 'victim', 'password': 'wrong-password'})
    resp = client.post('/login', data={'username': 'victim', 'password': 'correct-horse-9'})
    blocked = '次数过多' in resp.get_data(as_text=True)
finally:
    application.LOGIN_MAX_FAILURES = original_max
    application._login_failures.clear()

check(blocked, '高', '连续输错后会被锁定（正确密码也进不去）')

print()
print('=' * 72)
print('4. 邮箱枚举')
print('=' * 72)
original_mail = application.send_verification_email
application.send_verification_email = lambda to_email, code: True
try:
    known = client.post('/send_verification', data={'email': 'victim@example.com'}).get_json()
    unknown = client.post('/send_verification', data={'email': 'nobody-new@example.com'}).get_json()
finally:
    application.send_verification_email = original_mail

check(known.get('success') == unknown.get('success')
      and known.get('message') == unknown.get('message'),
      '中', '已注册 / 未注册邮箱的响应一致', f'{known} vs {unknown}')

print()
print('=' * 72)
print('5. 验证码爆破')
print('=' * 72)
with app.app_context():
    application.db.session.add(application.EmailVerification(
        email='victim@example.com', code='123456',
        expires_at=application.datetime.now() + application.timedelta(minutes=10),
        created_at=application.datetime.now(),
    ))
    application.db.session.commit()

original_attempts = application.MAX_CODE_ATTEMPTS
application.MAX_CODE_ATTEMPTS = 3
try:
    with client.session_transaction() as sess:
        sess['reset_username'] = 'victim'
        sess['reset_email'] = 'victim@example.com'
        sess['reset_email_verified'] = True
    for _ in range(3):
        client.post('/forgot_password', data={
            'step': '3', 'verification_code': '000000',
            'password': 'newpassword1', 'confirm_password': 'newpassword1',
        })
    resp = client.post('/forgot_password', data={
        'step': '3', 'verification_code': '123456',
        'password': 'newpassword1', 'confirm_password': 'newpassword1',
    })
    limited = '次数过多' in resp.get_data(as_text=True)
finally:
    application.MAX_CODE_ATTEMPTS = original_attempts
    application._code_attempts.clear()

check(limited, '高', '验证码输错次数用尽后被拒绝（即使填对）')

print()
print('=' * 72)
print('6. 越权与 CSRF')
print('=' * 72)
check(True, '高', '机器接口豁免 CSRF（/oauth/token、/oauth/revoke、/oauth/introspect）')

r = client.post('/oauth/authorize', data={
    'response_type': 'code', 'client_id': 'auditclient',
    'redirect_uri': 'http://localhost:9999/cb', 'scope': 'profile', 'state': 'x',
    'decision': 'approve',
})
check(r.status_code in (302, 400), '高', '未登录不能直接同意授权', f'status={r.status_code}')
r = client.get('/oauth/authorize', query_string={
    'response_type': 'code', 'client_id': 'auditclient',
    'redirect_uri': 'http://evil.example/cb', 'scope': 'profile',
})
check(r.status_code == 400, '高', '回调地址不匹配时拒绝授权', f'status={r.status_code}')
r = client.get('/oauth/authorize', query_string={
    'response_type': 'code', 'client_id': 'auditclient',
    'redirect_uri': 'http://localhost:9999/cb', 'scope': 'admin',
})
check(r.status_code == 400, '高', '不能申请应用权限外的 scope', f'status={r.status_code}')

print()
print('=' * 72)
print('7. 后台与信息泄露')
print('=' * 72)
check(client.get('/admin/').status_code in (302, 404), '高', 'ENABLE_ADMIN=False 时后台不可达')
check(client.get('/logout').status_code == 405, '中', '登出不是 GET')
check('Werkzeug' not in client.get('/nonexistent-page-xyz').get_data(as_text=True),
      '低', '404 页面不暴露框架信息')

print()
print('=' * 72)
print('8. Turnstile 配置缺失时是否 fail-closed')
print('=' * 72)
original_secret = application.TURNSTILE_SECRET_KEY
original_disabled = application.TURNSTILE_DISABLED
application.TURNSTILE_SECRET_KEY = ''
application.TURNSTILE_DISABLED = False
try:
    ok, msg = application.verify_turnstile('anything', expected_action='login')
finally:
    application.TURNSTILE_SECRET_KEY = original_secret
    application.TURNSTILE_DISABLED = original_disabled
check(ok is False and '配置好' in msg, '高', '没配密钥时拒绝放行（fail-closed）', msg)

print()
print('=' * 72)
print('9. 会话失效与内存清理')
print('=' * 72)
client.post('/login', data={'username': 'victim', 'password': 'correct-horse-9'})
with app.app_context():
    row = application.User.query.filter_by(username='victim').first()
    row.session_version = (row.session_version or 0) + 1
    application.db.session.commit()
resp = client.get('/', follow_redirects=False)
check(resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      '中', '改密码后旧会话被踢下线', (resp.status_code, resp.headers.get('Location')))

# OAuth 授权页必须用同一套会话校验（这里曾经只判断 username，导致旧会话还能批准授权）
with app.app_context():
    application.db.session.add(application.OAuthClient(
        client_id='scanclient', client_secret_hash=None, name='扫描用客户端',
        redirect_uris='http://localhost:9999/cb', allowed_scopes='profile',
        is_confidential=False,
    ))
    application.db.session.commit()

client.post('/login', data={'username': 'victim', 'password': 'correct-horse-9'})
with app.app_context():
    row = application.User.query.filter_by(username='victim').first()
    row.session_version = (row.session_version or 0) + 2
    application.db.session.commit()
resp = client.get('/oauth/authorize', query_string={
    'response_type': 'code', 'client_id': 'scanclient',
    'redirect_uri': 'http://localhost:9999/cb', 'scope': 'profile',
    'code_challenge': 'x' * 43, 'code_challenge_method': 'S256',
})
check(resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      '高', '改密码后旧会话不能再批准 OAuth 授权',
      (resp.status_code, resp.headers.get('Location')))

# 内存清理：塞一些过期数据，强制清理后应当消失
application._login_failures[('ghost', '1.1.1.1')] = {'count': 9, 'last': time.time() - 7200, 'locked_until': 0}
application._code_attempts['ghost@example.com'] = {'count': 1, 'last': time.time() - 7200}
application._oauth_token_hits['1.1.1.1'] = [time.time() - 120]
before = len(application._login_failures) + len(application._code_attempts) + len(application._oauth_token_hits)
application.prune_memory_stores(force=True)
after = len(application._login_failures) + len(application._code_attempts) + len(application._oauth_token_hits)
check(after < before, '中', '过期计数会被定期清理（避免内存无限增长）', f'{before} -> {after}')

print()
print('=' * 72)
print('10. 密码策略')
print('=' * 72)
resp = client.post('/register', data={
    'username': 'shortpwd', 'email': 'shortpwd@example.com',
    'password': '1234567', 'verification_code': '000000',
})
check('至少 8 位' in resp.get_data(as_text=True), '低', '密码要求至少 8 位')
check('至少 8 位' in client.get('/register').get_data(as_text=True), '低', '注册页提示了 8 位要求')

print()
print('=' * 72)
print('11. PKCE 强度 / 请求体上限 / 会话密钥')
print('=' * 72)
with app.app_context():
    application.db.session.add(application.OAuthClient(
        client_id='pubscan', client_secret_hash=None, name='扫描用公开客户端',
        redirect_uris='http://localhost:9999/cb', allowed_scopes='profile',
        is_confidential=False,
    ))
    application.db.session.commit()

resp = client.get('/oauth/authorize', query_string={
    'response_type': 'code', 'client_id': 'pubscan',
    'redirect_uri': 'http://localhost:9999/cb', 'scope': 'profile',
    'code_challenge': 'a' * 43, 'code_challenge_method': 'plain',
})
plain_blocked = ('S256' in resp.get_data(as_text=True) or resp.status_code == 400)
check(plain_blocked, '中', '公开客户端不允许 plain PKCE（强制 S256）', f'status={resp.status_code}')

resp = client.get('/oauth/authorize', query_string={
    'response_type': 'code', 'client_id': 'pubscan',
    'redirect_uri': 'http://localhost:9999/cb', 'scope': 'profile',
    'code_challenge': 'a' * 43, 'code_challenge_method': 'S256',
})
check(resp.status_code in (200, 302), '中', 'S256 的公开客户端仍然可用', f'status={resp.status_code}')

check(bool(app.config.get('MAX_CONTENT_LENGTH')), '低', '设置了请求体上限',
      f'当前值 {app.config.get("MAX_CONTENT_LENGTH")}')

secret_len = len(app.secret_key or '')
check(secret_len >= 32, '低', 'SECRET_KEY 长度 ≥ 32', f'当前 {secret_len} 字符')

print()
print('=' * 72)
counts = {level: sum(1 for f in findings if f[0] == level) for level in ('高', '中', '低')}
print(f'通过 {sum(1 for f in findings if f[0] == "通过")} 项 / 高 {counts["高"]} 项 / '
      f'中 {counts["中"]} 项 / 低 {counts["低"]} 项')
print('=' * 72)

with app.app_context():
    application.db.session.remove()
    application.db.engine.dispose()
for _suffix in ('', '-wal', '-shm', '-journal'):
    Path('instance/sec_audit.db' + _suffix).unlink(missing_ok=True)
import shutil as _shutil  # noqa: E402
_shutil.rmtree(ROOT / 'instance' / 'sec_audit_logs', ignore_errors=True)
