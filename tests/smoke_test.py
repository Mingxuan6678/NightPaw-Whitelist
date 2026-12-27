"""冒烟测试：把核心流程真正跑一遍，确认改动没有把功能弄坏。

用法（项目根目录下）：
    .venv\\Scripts\\python.exe tests\\smoke_test.py

特点：
- 用临时数据库 instance/smoke_test.db，跑完自动删除，不会碰你的 users.db
- 不会真的发邮件、不会真的调 MCSManager（这两个函数被替换成假实现，只记录调用）
- 不需要 pytest，也不依赖网络
"""
import os
import sys
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
os.chdir(ROOT)

# 让中文输出在 Windows 控制台里不炸
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

# ---- 在导入 app 之前把环境准备好 ----
# 1) 临时数据库
TEST_DB_NAME = 'smoke_test.db'
TEST_DB_PATH = ROOT / 'instance' / TEST_DB_NAME
for _suffix in ('', '-wal', '-shm', '-journal'):
    Path(str(TEST_DB_PATH) + _suffix).unlink(missing_ok=True)
os.environ['DATABASE_URL'] = 'sqlite:///' + TEST_DB_NAME

# 2) 显式关掉 Turnstile（现在没配密钥是 fail-closed，必须用这个开关才放行）。
#    注意 python-dotenv 不会覆盖已存在的环境变量，所以这里先占位。
os.environ['TURNSTILE_DISABLED'] = 'true'
os.environ['TURNSTILE_SECRET_KEY'] = ''
os.environ['DEBUG'] = 'False'
# 冒烟测试不是 OOBE：没有 .env 的 checkout 也要能把主站路由直接跑起来。
os.environ.setdefault('SECRET_KEY', 'smoke-test-only-' + 'x' * 48)

# 4) 钉住白名单模式的基线：本机 .env 里如果配了 PLUGIN_API_KEY，模块会自己切到
#    plugin 模式，那前面几节"应该下发 MCSManager 命令"的断言就会跟着漂。
#    这里显式设成空串（空串也算"已存在"，python-dotenv 不会覆盖它），保证测试可重复。
os.environ['WHITELIST_MODE'] = 'mcsm'
os.environ['PLUGIN_API_KEY'] = ''

# 5) 后台也一起测：显式打开 /admin（否则默认跟 OUT_SERVER 走，测试里是关的）
os.environ['ENABLE_ADMIN'] = 'True'

# 3) 日志写到临时目录，测完删掉，不污染真实日志
#    上一次跑如果中途失败，目录里会残留切分出来的旧文件，先清掉保证每次跑的条件一致
import shutil as _shutil  # noqa: E402

TEST_LOG_DIR = ROOT / 'instance' / 'smoke_logs'
_shutil.rmtree(TEST_LOG_DIR, ignore_errors=True)
os.environ['LOG_DIR'] = str(TEST_LOG_DIR)
os.environ['LOG_LEVEL'] = 'INFO'

import npwl.app as application  # noqa: E402
from npwl import microsoft_auth as _ms_module  # noqa: E402
from npwl import plugin_api as _plugin_module  # noqa: E402

app = application.app

# ---- 把外部依赖换成假实现 ----
MAILS = []          # 记录"发出"的验证码邮件
WHITELIST_CALLS = []  # 记录白名单下发的命令


def fake_send_verification_email(to_email, code):
    MAILS.append((to_email, code))
    return True


def fake_send_mail(to_email, subject, body):
    MAILS.append((to_email, subject))
    return True


def fake_send_whitelist_command(mc_id, action):
    WHITELIST_CALLS.append((action, mc_id))
    return True


# 保存一份真实的发信函数，后面测"端口自适应/中文主题"时要用
REAL_SEND_MAIL = application.send_mail

application.send_verification_email = fake_send_verification_email
application.send_mail = fake_send_mail
application.send_whitelist_command = fake_send_whitelist_command

app.config['WTF_CSRF_ENABLED'] = False
app.config['TESTING'] = True

client = app.test_client()

# ---- 一个极简的断言框架 ----
FAILURES = []
CHECKS = [0]


def check(name, condition, detail=''):
    CHECKS[0] += 1
    if condition:
        print(f'  [PASS] {name}')
    else:
        print(f'  [FAIL] {name} {detail}')
        FAILURES.append(name)


def text_of(resp):
    return resp.get_data(as_text=True)


def latest_code(email):
    """取最后一次发给该邮箱的验证码"""
    for to_email, code in reversed(MAILS):
        if to_email == email and code.isdigit() and len(code) == 6:
            return code
    raise AssertionError(f'没有给 {email} 发过验证码，MAILS={MAILS}')


def register_user(username, email, password):
    """走一遍真实的注册流程，返回是否成功"""
    client.post('/send_verification', data={'email': email})
    code = latest_code(email)
    resp = client.post('/register', data={
        'username': username,
        'email': email,
        'password': password,
        'verification_code': code,
    })
    return resp


print('=' * 70)
print('冒烟测试开始')
print('=' * 70)

# ---------------------------------------------------------------- 0. 页面
print('\n[0] 所有页面能不能正常打开（模板有没有语法错误）')
for path in ('/login', '/register', '/forgot_password', '/find_username'):
    resp = client.get(path)
    check(f'GET {path} 返回 200', resp.status_code == 200, resp.status_code)

# 已删除的死接口
resp = client.post('/verify_email', data={'email': 'x@example.com', 'verification_code': '123456'})
check('已删除的 /verify_email 不再存在（404）', resp.status_code == 404, resp.status_code)

# 未登录时后台应该跳登录页
resp = client.get('/admin/')
check('未登录访问 /admin 会被挡回登录页', resp.status_code == 302 and '/login' in resp.headers['Location'],
      (resp.status_code, resp.headers.get('Location')))
resp = client.get('/admin/user/')
check('未登录访问 /admin/user/ 也会被挡', resp.status_code == 302, resp.status_code)

# ---------------------------------------------------------------- 1. 注册
print('\n[1] 注册 + 邮箱验证码')
resp = client.get('/register')
check('GET /register 返回 200', resp.status_code == 200, resp.status_code)

resp = client.post('/send_verification', data={'email': 'alice@example.com'})
check('发送验证码成功', resp.get_json().get('success') is True, resp.get_json())

# 立刻再发一次：应该被服务端冷却挡住（这个限制老版本是完全没有的）
resp = client.post('/send_verification', data={'email': 'alice@example.com'})
body = resp.get_json()
check('60 秒内重复发码被拒绝', body.get('success') is False, body)
check('拒绝原因提示了冷却时间', '秒后再试' in body.get('message', ''), body)

code = latest_code('alice@example.com')
check('验证码是 6 位数字', code.isdigit() and len(code) == 6, code)

resp = client.post('/register', data={
    'username': 'alice',
    'email': 'alice@example.com',
    'password': 'alicepass123',
    'verification_code': code,
})
check('注册成功并跳转登录页', resp.status_code == 302 and '/login' in resp.headers['Location'],
      (resp.status_code, resp.headers.get('Location')))

with app.app_context():
    alice = application.User.query.filter_by(username='alice').first()
    check('用户已入库', alice is not None)
    check('邮箱标记为已验证', bool(alice.email_verified))
    check('密码是哈希存储的', alice.password_hash != 'alicepass123' and len(alice.password_hash) > 20)

    consumed = application.EmailVerification.query.filter_by(
        email='alice@example.com', code=code).first()
    check('验证码注册成功后标记为已使用', consumed is not None and consumed.used)

# 用同一个验证码再注册一次，应该失败（验证码不能重放）
resp = client.post('/register', data={
    'username': 'alice2',
    'email': 'alice@example.com',
    'password': 'alicepass123',
    'verification_code': code,
})
html = text_of(resp)
check('已用过的验证码不能重放', '验证码无效' in html or '注册失败' in html, html[:200])
# 老版本的 register.html 根本没有渲染 {{ error }}，注册失败时页面一片空白
check('注册失败时页面上真的显示了错误提示', '注册失败，请检查输入信息' in html, html[:200])
check('注册失败后回填了用户名', 'value="alice2"' in html)
check('注册失败后回填了邮箱', 'value="alice@example.com"' in html)

# ---------------------------------------------------------------- 2. 登录
print('\n[2] 登录 / 会话保护')
resp = client.get('/')
check('未登录访问首页被重定向到登录页', resp.status_code == 302 and '/login' in resp.headers['Location'])

resp = client.post('/login', data={'username': 'alice', 'password': 'wrong-password'})
check('错误密码被拒绝', '用户名或密码错误' in text_of(resp))

resp = client.post('/login', data={'username': 'nobody', 'password': 'whatever'})
check('不存在的用户提示一致（不泄露账号是否存在）', '用户名或密码错误' in text_of(resp))

resp = client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
check('用户名 + 正确密码登录成功', resp.status_code == 302 and resp.headers['Location'].endswith('/'))

resp = client.get('/')
check('登录后首页可访问', resp.status_code == 200)
check('首页显示了用户名', 'alice' in text_of(resp))

# 用邮箱也能登录
client.post('/logout', data={})
resp = client.post('/login', data={'username': 'alice@example.com', 'password': 'alicepass123'})
check('用邮箱也能登录', resp.status_code == 302)
client.post('/logout', data={})
client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})

# ---------------------------------------------------------------- 3. 绑定 MC ID
print('\n[3] MC ID 绑定 / 解绑 / 校验')
WHITELIST_CALLS.clear()
resp = client.post('/', data={'mc_id1': 'Notch', 'mc_id2': 'Herobrine'})
check('绑定成功', '绑定成功' in text_of(resp))
check('白名单下发了 add Notch（保留原始大小写）', ('add', 'Notch') in WHITELIST_CALLS, WHITELIST_CALLS)
check('白名单下发了 add Herobrine（保留原始大小写）', ('add', 'Herobrine') in WHITELIST_CALLS, WHITELIST_CALLS)

with app.app_context():
    alice = application.User.query.filter_by(username='alice').first()
    check('数据库原样保存大小写', (alice.mc_id1, alice.mc_id2) == ('Notch', 'Herobrine'),
          (alice.mc_id1, alice.mc_id2))

# 非法字符：应该报错，并且把用户输入原样回填到输入框里
resp = client.post('/', data={'mc_id1': 'bad name!', 'mc_id2': ''})
html = text_of(resp)
check('非法 MC ID 被拒绝', '格式不正确' in html)
check('报错后保留了用户刚才输入的内容', 'value="bad name!"' in html)

resp = client.post('/', data={'mc_id1': 'same', 'mc_id2': 'same'})
check('两个 MC ID 相同被拒绝', '不能相同' in text_of(resp))

resp = client.post('/', data={'mc_id1': 'Same', 'mc_id2': 'sAME'})
check('两个 MC ID 只差大小写也被拒绝', '不能相同' in text_of(resp))

# 解绑 mc_id1：应该向服务器发 remove（值同样是原始大小写）
WHITELIST_CALLS.clear()
resp = client.post('/', data={'mc_id1': '', 'mc_id2': 'Herobrine'})
check('解绑 mc_id1 成功', '绑定成功' in text_of(resp))
check('解绑时下发了 remove Notch', ('remove', 'Notch') in WHITELIST_CALLS, WHITELIST_CALLS)
check('解绑时没有重复 add Herobrine', ('add', 'Herobrine') not in WHITELIST_CALLS, WHITELIST_CALLS)

# ---------------------------------------------------------------- 4. 重复绑定
print('\n[4] MC ID 唯一性')
client.post('/logout', data={})
resp = register_user('bob', 'bob@example.com', 'bobpass123')
check('第二个用户注册成功', resp.status_code == 302)
client.post('/login', data={'username': 'bob', 'password': 'bobpass123'})

resp = client.post('/', data={'mc_id1': 'herobrine', 'mc_id2': ''})
check('别人已绑定的 MC ID 不能重复绑定', '已被其他用户绑定' in text_of(resp))

with app.app_context():
    # 数据库层面的唯一索引是否建好了
    conn = sqlite3.connect(str(TEST_DB_PATH))
    indexes = {row[0] for row in conn.execute(
        "select name from sqlite_master where type='index'")}
    conn.close()
check('验证码表邮箱索引已创建', 'ix_email_verification_email' in indexes, indexes)
check('mc_id1 唯一索引已创建', 'ux_user_mc_id1' in indexes, indexes)
check('mc_id2 唯一索引已创建', 'ux_user_mc_id2' in indexes, indexes)

# ---------------------------------------------------------------- 5. 找回密码
print('\n[5] 找回密码（老版本这里有个静默失败的 bug）')
client.post('/logout', data={})

# 先确认：用"用户名"找回是通的
resp = client.post('/forgot_password', data={'step': '1', 'username': 'bob'})
check('步骤1：用用户名可以找到账号', '邮箱提示' in text_of(resp))

# 再测关键路径：用"邮箱"当输入找回
resp = client.post('/forgot_password', data={'step': '1', 'username': 'bob@example.com'})
html = text_of(resp)
check('步骤1：用邮箱也能找到账号（走进入步骤2）', '邮箱提示' in html, html[:300])

# 默认 60 秒冷却会挡住立刻重发，这里把它临时改成 0 秒以便继续测试（用完必须改回来）
_original_cooldown = application.SEND_CODE_COOLDOWN_SECONDS
application.SEND_CODE_COOLDOWN_SECONDS = 0

resp = client.post('/forgot_password', data={'step': '2', 'email': 'bob@example.com'})
html = text_of(resp)
check('步骤2：验证码已发送并进入步骤3', '验证码已发送' in html, html[:300])

reset_code = latest_code('bob@example.com')
resp = client.post('/forgot_password', data={
    'step': '3',
    'verification_code': reset_code,
    'password': 'newbobpass456',
    'confirm_password': 'newbobpass456',
})
html = text_of(resp)
check('步骤3：用邮箱找回时密码重置成功（老版本会静默跳回第1步）',
      '密码重置成功' in html, html[:300])

# 新密码能登录
client.post('/logout', data={})
resp = client.post('/login', data={'username': 'bob', 'password': 'newbobpass456'})
check('新密码可以登录', resp.status_code == 302 and resp.headers['Location'].endswith('/'))

# bob 没绑过 ID，横幅应该走"警告"分支
resp = client.get('/')
check('未绑定 ID 时横幅给出警告', '还没有绑定任何 Minecraft ID' in text_of(resp))

# 旧密码不能登录
client.post('/logout', data={})
resp = client.post('/login', data={'username': 'bob', 'password': 'bobpass123'})
check('旧密码已失效', '用户名或密码错误' in text_of(resp))

# 重置用的验证码不能再用一次
resp = client.post('/forgot_password', data={'step': '1', 'username': 'bob'})
client.post('/forgot_password', data={'step': '2', 'email': 'bob@example.com'})
resp = client.post('/forgot_password', data={
    'step': '3',
    'verification_code': reset_code,
    'password': 'hackattempt1',
    'confirm_password': 'hackattempt1',
})
check('用过的重置验证码不能重放', '验证码无效或已过期' in text_of(resp))

# 把冷却改回真实值，否则后面跟冷却有关的测试会全部失效
application.SEND_CODE_COOLDOWN_SECONDS = _original_cooldown

# ---------------------------------------------------------------- 6. 登出
print('\n[6] 登出')
resp = client.get('/logout')
check('GET /logout 已不可用（405）', resp.status_code == 405, resp.status_code)
resp = client.post('/logout', data={})
check('POST /logout 正常跳转', resp.status_code == 302)
resp = client.get('/')
check('登出后首页回到登录页', resp.status_code == 302)

# ---------------------------------------------------------------- 7. CSRF
print('\n[7] CSRF 校验（前端 fetch 拿到 JSON 而不是 HTML 报错页）')
app.config['WTF_CSRF_ENABLED'] = True
resp = client.post('/send_verification', data={'email': 'csrf@example.com'})
check('缺少 CSRF token 时返回 JSON 400', resp.status_code == 400, resp.status_code)
payload = resp.get_json()
check('返回的是可解析的 JSON 而不是 HTML', isinstance(payload, dict) and payload.get('success') is False, payload)
app.config['WTF_CSRF_ENABLED'] = False

# ---------------------------------------------------------------- 8. 管理后台
print('\n[8] 管理后台权限')
admin_password = os.environ.get('ADMIN_PASSWORD', '')
admin_username = os.environ.get('ADMIN_USERNAME', 'Layson').strip() or 'Layson'
if not admin_password:
    print('  [SKIP] .env 里没配 ADMIN_PASSWORD，跳过')
else:
    # 普通用户进不去
    client.post('/logout', data={})
    client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
    resp = client.get('/admin/')
    check('普通用户打不开后台', resp.status_code == 302, resp.status_code)

    # 管理员能进去
    client.post('/logout', data={})
    resp = client.post('/login', data={'username': admin_username, 'password': admin_password})
    check('管理员能登录', resp.status_code == 302, resp.status_code)
    resp = client.get('/admin/')
    check('管理员能打开后台首页', resp.status_code == 200, resp.status_code)
    resp = client.get('/admin/user/')
    check('管理员能打开用户管理页', resp.status_code == 200, resp.status_code)
    check('用户管理页能列出用户', 'alice' in text_of(resp))

# ---------------------------------------------------------------- 9. OAuth
print('\n[9] OAuth 授权服务器（第三方用落叶飘零账号登录）')

import base64  # noqa: E402
import hashlib  # noqa: E402
from urllib.parse import urlparse, parse_qs  # noqa: E402

REDIRECT_URI = 'https://forum.example.com/callback'
CLIENT_ID = 'testclient0000000000000000000000'
CLIENT_SECRET = 'test-secret-please-ignore'

with app.app_context():
    application.db.session.add(application.OAuthClient(
        client_id=CLIENT_ID,
        client_secret_hash=application._hash_secret(CLIENT_SECRET),
        name='测试论坛',
        redirect_uris=REDIRECT_URI,
        allowed_scopes='profile,email,minecraft',
        is_confidential=True,
    ))
    application.db.session.commit()
    alice_row = application.User.query.filter_by(username='alice').first()
    alice_id = alice_row.id

basic_auth = {
    'Authorization': 'Basic ' + base64.b64encode(f'{CLIENT_ID}:{CLIENT_SECRET}'.encode()).decode()
}


def authorize_params(**overrides):
    params = {
        'response_type': 'code',
        'client_id': CLIENT_ID,
        'redirect_uri': REDIRECT_URI,
        'scope': 'profile email minecraft',
        'state': 'state-abc123',
    }
    params.update(overrides)
    return params


client.post('/logout', data={})

# --- 自动发现 ---
resp = client.get('/.well-known/oauth-authorization-server')
meta = resp.get_json()
check('元数据端点可访问', resp.status_code == 200, resp.status_code)
check('元数据包含 token_endpoint', meta.get('token_endpoint', '').endswith('/oauth/token'), meta)
check('元数据声明只支持 code 流程', meta.get('response_types_supported') == ['code'], meta.get('response_types_supported'))
check('元数据声明支持 PKCE S256', 'S256' in meta.get('code_challenge_methods_supported', []), meta)
check('issuer 是完整 URL（带协议头）', '://' in meta.get('issuer', ''),
      f"issuer={meta.get('issuer')!r}")

# issuer 配置成"只有域名"时也要自动补上协议头（否则第三方客户端拒绝）
os.environ['OAUTH_ISSUER'] = 'account.example.com'
with app.test_request_context('/', base_url='https://account.example.com/'):
    check('issuer 缺协议头时自动补 https',
          application._oauth_issuer() == 'https://account.example.com',
          application._oauth_issuer())
os.environ['OAUTH_ISSUER'] = 'https://account.example.com'
with app.test_request_context('/', base_url='https://account.example.com/'):
    check('issuer 已是完整 URL 时保持原样',
          application._oauth_issuer() == 'https://account.example.com',
          application._oauth_issuer())
os.environ.pop('OAUTH_ISSUER', None)

# --- 参数校验 ---
resp = client.get('/oauth/authorize', query_string=authorize_params(client_id='不存在'))
check('未知 client_id 被拒绝', resp.status_code == 400, resp.status_code)

resp = client.get('/oauth/authorize', query_string=authorize_params(redirect_uri='https://evil.example.com/cb'))
check('回调地址不匹配被拒绝', resp.status_code == 400, resp.status_code)

resp = client.get('/oauth/authorize', query_string=authorize_params(scope='profile admin'))
check('越权申请 scope 被拒绝', resp.status_code == 400, resp.status_code)

resp = client.get('/oauth/authorize', query_string=authorize_params(response_type='token'))
check('不支持的 response_type 被拒绝', resp.status_code == 400, resp.status_code)

# --- 未登录：先去登录，登录后回到授权页 ---
resp = client.get('/oauth/authorize', query_string=authorize_params())
check('未登录时跳转到登录页', resp.status_code == 302 and '/login' in resp.headers['Location'])

resp = client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
check('授权过程中登录后会回到授权页', resp.status_code == 302 and '/oauth/authorize' in resp.headers['Location'],
      resp.headers.get('Location'))

# --- 首页分区：欢迎横幅 / 三个入口 / Minecraft ID / 授权管理 ---
resp = client.get('/')
html_home = text_of(resp)
check('首页有欢迎横幅', '欢迎回来' in html_home)
check('首页有 Minecraft ID 分区', 'section-title">Minecraft ID' in html_home)
check('首页有授权管理分区', 'section-title">授权管理' in html_home)
check('首页有交流群入口', '前往交流群' in html_home)
check('首页有文档入口', '查看文档' in html_home)
check('首页有邮件工单入口', '发送邮件工单' in html_home)
check('已绑定 ID 时横幅显示绑定数量', '已绑定 <strong>1</strong> 个 Minecraft ID' in html_home)

# 还没有任何授权时，首页也应该能看到授权管理分区（否则用户会以为根本没这功能）
check('没有授权时首页也显示授权分区', 'section-title">授权管理' in html_home)
check('没有授权时有空状态提示', '目前没有任何第三方应用获得你的授权' in html_home)

resp = client.get('/oauth/authorize', query_string=authorize_params())
html = text_of(resp)
check('授权页能打开', resp.status_code == 200, resp.status_code)
check('授权页显示了应用名', '测试论坛' in html)
check('授权页列出了要申请的权限', '读取你绑定的 Minecraft ID' in html)
check('授权页提醒了跳转目标域名', 'forum.example.com' in html)

# --- 同意授权：拿到授权码 ---
resp = client.post('/oauth/authorize', data=dict(authorize_params(), decision='approve'))
check('同意后跳回回调地址', resp.status_code == 302 and resp.headers['Location'].startswith(REDIRECT_URI),
      resp.headers.get('Location'))
location = urlparse(resp.headers['Location'])
query = parse_qs(location.query)
auth_code = (query.get('code') or [''])[0]
check('回调里带了授权码', len(auth_code) > 20, auth_code)
check('state 原样回传（防 CSRF）', (query.get('state') or [''])[0] == 'state-abc123', query)

# --- 用授权码换令牌 ---
resp = client.post('/oauth/token', data={
    'grant_type': 'authorization_code',
    'code': auth_code,
    'redirect_uri': REDIRECT_URI,
}, headers=basic_auth)
tokens = resp.get_json()
check('授权码换到了令牌', resp.status_code == 200 and tokens.get('access_token'), tokens)
check('令牌类型是 Bearer', tokens.get('token_type') == 'Bearer', tokens)
check('返回了 refresh_token', bool(tokens.get('refresh_token')))
access_token = tokens.get('access_token', '')
refresh_token = tokens.get('refresh_token', '')

# --- 错误的密钥 ---
resp = client.post('/oauth/token', data={
    'grant_type': 'authorization_code',
    'code': 'whatever',
}, headers={'Authorization': 'Basic ' + base64.b64encode(f'{CLIENT_ID}:wrong'.encode()).decode()})
check('错误的 client_secret 被拒绝', resp.status_code == 401, resp.status_code)

# --- 用令牌读资料 ---
resp = client.get('/oauth/userinfo', headers={'Authorization': f'Bearer {access_token}'})
info = resp.get_json()
check('userinfo 能拿到用户', resp.status_code == 200 and info.get('sub') == str(alice_id), info)
check('userinfo 返回了用户名', info.get('preferred_username') == 'alice', info)
check('scope 含 email 时返回邮箱', info.get('email') == 'alice@example.com', info)
check('scope 含 minecraft 时返回 MC ID', isinstance(info.get('mc_ids'), list), info)

resp = client.get('/oauth/userinfo', headers={'Authorization': 'Bearer 乱写的令牌'})
check('无效令牌访问 userinfo 返回 401', resp.status_code == 401, resp.status_code)

# --- introspection ---
resp = client.post('/oauth/introspect', data={'token': access_token}, headers=basic_auth)
check('introspect 认得出有效令牌', resp.get_json().get('active') is True, resp.get_json())
resp = client.post('/oauth/introspect', data={'token': '乱写的令牌'}, headers=basic_auth)
check('introspect 对无效令牌返回 active=false', resp.get_json().get('active') is False)

# --- 刷新令牌（轮换） ---
resp = client.post('/oauth/token', data={
    'grant_type': 'refresh_token',
    'refresh_token': refresh_token,
}, headers=basic_auth)
refreshed = resp.get_json()
check('刷新令牌成功', resp.status_code == 200 and refreshed.get('access_token'), refreshed)
new_access = refreshed.get('access_token', '')
new_refresh = refreshed.get('refresh_token', '')
check('刷新后发了新的 refresh_token', new_refresh and new_refresh != refresh_token)

resp = client.get('/oauth/userinfo', headers={'Authorization': f'Bearer {access_token}'})
check('刷新后旧 access_token 立刻失效', resp.status_code == 401, resp.status_code)

resp = client.post('/oauth/token', data={
    'grant_type': 'refresh_token',
    'refresh_token': refresh_token,
}, headers=basic_auth)
check('刷新后旧 refresh_token 也失效', resp.status_code == 400, resp.status_code)

# --- 撤销 ---
resp = client.post('/oauth/revoke', data={'token': new_refresh}, headers=basic_auth)
check('撤销端点返回 200', resp.status_code == 200, resp.status_code)
resp = client.get('/oauth/userinfo', headers={'Authorization': f'Bearer {new_access}'})
check('撤销后令牌立刻不可用', resp.status_code == 401, resp.status_code)

# --- 授权码只能用一次 ---
# 按 RFC 6749，检测到授权码重放时要把这条授权已经发出的令牌全部作废，
# 所以这个检查必须放在最后，否则会把上面刚验过的东西全撤掉。
resp = client.post('/oauth/token', data={
    'grant_type': 'authorization_code',
    'code': auth_code,
    'redirect_uri': REDIRECT_URI,
}, headers=basic_auth)
check('授权码不能重复使用', resp.status_code == 400 and resp.get_json().get('error') == 'invalid_grant',
      resp.get_json())

# --- 玩家拒绝授权 ---
resp = client.post('/oauth/authorize', data=dict(authorize_params(), decision='deny'))
deny_location = urlparse(resp.headers.get('Location', ''))
check('拒绝授权时回调里带 access_denied',
      parse_qs(deny_location.query).get('error') == ['access_denied'], deny_location.query)

# --- 首页能看到并取消授权 ---
resp = client.post('/oauth/authorize', data=dict(authorize_params(), decision='approve'))
grant_code = parse_qs(urlparse(resp.headers['Location']).query)['code'][0]
resp = client.post('/oauth/token', data={
    'grant_type': 'authorization_code', 'code': grant_code, 'redirect_uri': REDIRECT_URI,
}, headers=basic_auth)
grant_tokens = resp.get_json()

resp = client.get('/')
html = text_of(resp)
check('首页显示了已授权的应用', '测试论坛' in html)
check('首页有"取消授权"按钮', '取消授权' in html)
check('首页的授权管理分区存在', 'section-title">授权管理' in html)

with app.app_context():
    grant_row = application.OAuthToken.query.filter_by(
        token_hash=application._hash_secret(grant_tokens['refresh_token'])).first()
    grant_id = grant_row.grant_id

resp = client.post('/oauth/revoke-grant', data={'grant_id': grant_id})
check('玩家自己取消授权成功', resp.status_code == 302, resp.status_code)

resp = client.get('/')
html_after = text_of(resp)
check('取消后分区还在（只是回到空状态）', 'section-title">授权管理' in html_after)
check('取消后回到空状态提示', '目前没有任何第三方应用获得你的授权' in html_after)
check('取消后不再显示那个应用', '测试论坛' not in html_after)
resp = client.get('/oauth/userinfo', headers={'Authorization': f"Bearer {grant_tokens['access_token']}"})
check('玩家撤销后令牌失效', resp.status_code == 401, resp.status_code)

# --- 同一个应用反复登录：授权列表只保留一条 ---
# 玩家每次用第三方登录都会完整走一遍授权流程，如果每登录一次就在首页多一条，
# 列表就会堆成"同一个应用 N 条"，看起来像被授权了 N 个应用。
from datetime import datetime as _dt, timedelta as _td  # noqa: E402


def login_once(tag):
    """走一遍完整的授权码流程，返回这次拿到的令牌"""
    resp = client.post('/oauth/authorize', data=dict(authorize_params(), decision='approve'))
    loc = parse_qs(urlparse(resp.headers['Location']).query)
    code = loc['code'][0]
    resp = client.post('/oauth/token', data={
        'grant_type': 'authorization_code', 'code': code, 'redirect_uri': REDIRECT_URI,
    }, headers=basic_auth)
    data = resp.get_json() or {}
    check(f'第 {tag} 次登录拿到令牌', bool(data.get('access_token')), data)
    return data


first_login = login_once('一')
second_login = login_once('二')

with app.app_context():
    row_first = application.OAuthToken.query.filter_by(
        token_hash=application._hash_secret(first_login['refresh_token'])).first()
    row_second = application.OAuthToken.query.filter_by(
        token_hash=application._hash_secret(second_login['refresh_token'])).first()
    check('重复授权复用同一个 grant（不再新增一条授权）',
          row_first.grant_id == row_second.grant_id,
          f'{row_first.grant_id} vs {row_second.grant_id}')

# 重新登录后只保留最新一次登录的令牌，旧会话的令牌作废（一个应用一条授权、一个活会话）
resp = client.get('/oauth/userinfo', headers={'Authorization': f"Bearer {first_login['access_token']}"})
check('重新登录后旧会话的令牌失效', resp.status_code == 401, resp.status_code)
resp = client.get('/oauth/userinfo', headers={'Authorization': f"Bearer {second_login['access_token']}"})
check('重新登录后的令牌可用', resp.status_code == 200, resp.status_code)

html = text_of(client.get('/'))
check('授权列表里同一个应用只有一条', html.count('测试论坛') == 1, html.count('测试论坛'))
check('授权列表显示"最近授权时间"', '最近授权时间' in html)
check('同一个应用只出现一个"取消授权"按钮', html.count('取消授权') == 1, html.count('取消授权'))

# 兼容老数据：上线前库里的重复记录（同一个应用多个 grant）也要合并显示
with app.app_context():
    application.db.session.add(application.OAuthToken(
        token_hash=application._hash_secret('legacy-refresh-token-for-test'),
        kind='refresh',
        client_id=CLIENT_ID,
        user_id=alice_id,
        scope='profile',
        grant_id='legacygrant0123456789abcdef',
        created_at=application.utcnow() - _td(days=2),
        expires_at=application.utcnow() + _td(days=20),
    ))
    application.db.session.commit()

html = text_of(client.get('/'))
check('历史遗留的多条记录也合并成一条', html.count('测试论坛') == 1, html.count('测试论坛'))

# 玩家下一次登录时，历史遗留的那条旧授权顺手作废（不用等它自己过期）
third_login = login_once('三')
with app.app_context():
    legacy_left = application.OAuthToken.query.filter_by(
        grant_id='legacygrant0123456789abcdef', revoked=False).count()
    check('再次登录时顺手作废历史遗留的旧授权', legacy_left == 0, legacy_left)

html = text_of(client.get('/'))
check('清掉历史遗留后仍然只有一条', html.count('测试论坛') == 1, html.count('测试论坛'))

# 再塞一条"另一个 grant"的令牌，确认"取消授权"会把这个应用的全部授权一起撤掉
with app.app_context():
    application.db.session.add(application.OAuthToken(
        token_hash=application._hash_secret('legacy-2-refresh-token'),
        kind='refresh',
        client_id=CLIENT_ID,
        user_id=alice_id,
        scope='profile',
        grant_id='legacygrant2',
        created_at=application.utcnow(),
        expires_at=application.utcnow() + _td(days=20),
    ))
    application.db.session.commit()

resp = client.post('/oauth/revoke-grant', data={'client_id': CLIENT_ID})
check('按 client_id 取消授权成功', resp.status_code == 302, resp.status_code)
resp = client.get('/oauth/userinfo', headers={'Authorization': f"Bearer {third_login['access_token']}"})
check('取消授权后最近一次登录的令牌也失效', resp.status_code == 401, resp.status_code)

with app.app_context():
    still_alive = application.OAuthToken.query.filter_by(
        user_id=alice_id, client_id=CLIENT_ID, revoked=False).count()
    check('取消授权把这个应用的全部授权一起撤掉', still_alive == 0, still_alive)

html = text_of(client.get('/'))
check('取消后列表回到空状态', '目前没有任何第三方应用获得你的授权' in html)

# --- 公开客户端 + PKCE ---
with app.app_context():
    application.db.session.add(application.OAuthClient(
        client_id='publicclient',
        client_secret_hash=None,
        name='桌面小工具',
        redirect_uris='http://127.0.0.1:8080/callback',
        allowed_scopes='profile',
        is_confidential=False,
    ))
    application.db.session.commit()

PUBLIC_REDIRECT = 'http://127.0.0.1:8080/callback'
public_params = {
    'response_type': 'code',
    'client_id': 'publicclient',
    'redirect_uri': PUBLIC_REDIRECT,
    'scope': 'profile',
    'state': 'xyz',
}

resp = client.get('/oauth/authorize', query_string=public_params)
check('公开客户端不带 PKCE 被拒绝', resp.status_code == 400, resp.status_code)

verifier = 'verifier-' + 'A' * 50
challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
public_params.update({'code_challenge': challenge, 'code_challenge_method': 'S256'})

resp = client.post('/oauth/authorize', data=dict(public_params, decision='approve'))
public_code = parse_qs(urlparse(resp.headers['Location']).query)['code'][0]

resp = client.post('/oauth/token', data={
    'grant_type': 'authorization_code',
    'code': public_code,
    'redirect_uri': PUBLIC_REDIRECT,
    'client_id': 'publicclient',
})
check('公开客户端不交 code_verifier 被拒绝',
      resp.status_code == 400 and resp.get_json().get('error') == 'invalid_grant', resp.get_json())

resp = client.post('/oauth/token', data={
    'grant_type': 'authorization_code',
    'code': public_code,
    'redirect_uri': PUBLIC_REDIRECT,
    'client_id': 'publicclient',
    'code_verifier': 'wrong-verifier',
})
check('错误的 code_verifier 被拒绝', resp.status_code == 400, resp.status_code)

resp = client.post('/oauth/token', data={
    'grant_type': 'authorization_code',
    'code': public_code,
    'redirect_uri': PUBLIC_REDIRECT,
    'client_id': 'publicclient',
    'code_verifier': verifier,
})
check('公开客户端 + 正确 PKCE 能换到令牌', resp.status_code == 200 and resp.get_json().get('access_token'),
      resp.get_json())

# ---------------------------------------------------------------- 10. 条款与文案
print('\n[10] 条款页面与提示文案')

resp = client.get('/rules')
html_rules = text_of(resp)
check('/rules 条款页可访问', resp.status_code == 200, resp.status_code)
check('条款页包含"我们收集哪些信息"', '我们收集哪些信息' in html_rules)
check('条款页包含玩家守则', '玩家守则' in html_rules)
check('条款页提到 Cloudflare', 'Cloudflare' in html_rules)
check('条款页提到数据保存期限', '保存多久' in html_rules)
check('条款页给了联系方式', 'mailto:' in html_rules)

# 页脚和注册页要退出登录后才能看到（登录状态下 /login 会直接跳首页）
client.post('/logout', data={})

resp = client.get('/login')
html_login = text_of(resp)
check('页脚有 Minecraft EULA 链接', 'Minecraft 最终用户许可协议' in html_login)
check('页脚有 Microsoft 服务协议链接', 'Microsoft 服务协议' in html_login)
check('页脚有 Cloudflare 用户协议链接', 'Cloudflare 用户协议' in html_login)
check('页脚有玩家守则链接', application.t('footer.rules') in html_login)
check('页脚链接指向 /rules', 'href="/rules"' in html_login)

resp = client.get('/register')
html_reg = text_of(resp)
check('注册页有"继续注册即代表同意"提示', '继续注册即代表同意我们的' in html_reg)
check('注册页提示提到 Minecraft EULA', 'Minecraft 最终用户许可协议' in html_reg)
check('注册页提示提到 Microsoft 服务协议', 'Microsoft 服务协议' in html_reg)
check('注册页提示提到 Cloudflare', 'Cloudflare Turnstile' in html_reg)
check('注册页提示链到 /rules', 'href="/rules"' in html_reg)

# 位置检查：这段字必须在"密码框"和"Turnstile 组件"之间
if 'id="password"' in html_reg and 'cf-turnstile' in html_reg:
    pos_pwd = html_reg.index('id="password"')
    pos_note = html_reg.index('继续注册即代表同意我们的')
    pos_cap = html_reg.index('cf-turnstile')
    check('注册页条款说明在密码框之后', pos_pwd < pos_note, (pos_pwd, pos_note))
    check('注册页条款说明在 Turnstile 之前', pos_note < pos_cap, (pos_note, pos_cap))
else:
    check('注册页能定位到密码框和 Turnstile', False)

check('登录页有"点击登录即代表同意"提示', '点击登录即代表同意我们的' in html_login)

# 条款要一句一行，不能挤成一坨
import re as _re  # noqa: E402

reg_note = _re.search(r'<div class="legal-note">(.*?)</div>', html_reg, _re.S)
login_note = _re.search(r'<div class="legal-note">(.*?)</div>', html_login, _re.S)
check('注册页条款一行一句（4 行）',
      bool(reg_note) and reg_note.group(1).count('<p>') == 4,
      reg_note.group(1)[:120] if reg_note else None)
check('登录页条款一行一句（2 行）',
      bool(login_note) and login_note.group(1).count('<p>') == 2,
      login_note.group(1)[:120] if login_note else None)

if 'id="password"' in html_login and 'cf-turnstile' in html_login:
    pos_pwd = html_login.index('id="password"')
    pos_note = html_login.index('点击登录即代表同意我们的')
    pos_cap = html_login.index('cf-turnstile')
    check('登录页条款说明在密码框之后', pos_pwd < pos_note, (pos_pwd, pos_note))
    check('登录页条款说明在 Turnstile 之前', pos_note < pos_cap, (pos_note, pos_cap))
else:
    check('登录页能定位到密码框和 Turnstile', False)

# Turnstile 没通过时的提示语：空 token 应该给出"无反应，请再试一次"，而不是干巴巴一句"验证失败"
original_secret = application.TURNSTILE_SECRET_KEY
original_disabled = application.TURNSTILE_DISABLED
application.TURNSTILE_SECRET_KEY = 'fake-secret-for-testing'
application.TURNSTILE_DISABLED = False
try:
    ok, message = application.verify_turnstile('', expected_action='login')
finally:
    application.TURNSTILE_SECRET_KEY = original_secret
    application.TURNSTILE_DISABLED = original_disabled

check('Turnstile 空 token 判定为失败', ok is False)
check('Turnstile 提示语是"似乎无反应，请再试一次"', '似乎无反应' in message, message)
check('Turnstile 提示语不再是干巴巴的"验证失败，请重试"', '验证失败，请重试' not in message, message)

# Turnstile 没配置密钥时必须 fail-closed（而不是静默放行）
application.TURNSTILE_SECRET_KEY = ''
application.TURNSTILE_DISABLED = False
try:
    ok_nokey, message_nokey = application.verify_turnstile('whatever', expected_action='login')
finally:
    application.TURNSTILE_SECRET_KEY = original_secret
    application.TURNSTILE_DISABLED = original_disabled
check('没有配置密钥时 fail-closed（拒绝而不是放行）', ok_nokey is False, ok_nokey)
check('没配置密钥时提示"没配置好"', '没有配置好' in message_nokey or '没配置好' in message_nokey, message_nokey)

# 官方 Dummy 测试密钥：siteverify 返回 success 但**没有 action**，应该照样通过
_orig_req_post = application.requests.post


class _FakeTsResp:
    def json(self):
        return {'success': True}


application.requests.post = lambda *a, **k: _FakeTsResp()
application.TURNSTILE_SECRET_KEY = '1x0000000000000000000000000000000AA'
application.TURNSTILE_DISABLED = False
try:
    with app.test_request_context('/'):
        ok_dummy, message_dummy = application.verify_turnstile('dummy-token', expected_action='login')
finally:
    application.requests.post = _orig_req_post
    application.TURNSTILE_SECRET_KEY = original_secret
    application.TURNSTILE_DISABLED = original_disabled
check('Dummy 测试密钥跳过 action 校验（本地调试不会被自己挡）', ok_dummy is True, message_dummy)

# 端到端确认：登录页真的把这个提示渲染出来了
application.TURNSTILE_SECRET_KEY = 'fake-secret-for-testing'
application.TURNSTILE_DISABLED = False
try:
    resp = client.post('/login', data={
        'username': 'alice', 'password': 'alicepass123', 'cf-turnstile-response': '',
    })
finally:
    application.TURNSTILE_SECRET_KEY = original_secret
    application.TURNSTILE_DISABLED = original_disabled
check('登录页显示了新的 Turnstile 提示', '似乎无反应' in text_of(resp), text_of(resp)[:200])

# ---------------------------------------------------------------- 11. 防爆破与会话失效
print('\n[11] 防爆破 / 会话失效 / 防枚举')

# --- 登录失败限流 ---
with app.app_context():
    application.db.session.add(application.User(
        username='lockme', email='lockme@example.com', email_verified=True,
        password_hash=application.generate_password_hash('correct-pass-9'),
    ))
    application.db.session.commit()

original_max = application.LOGIN_MAX_FAILURES
application.LOGIN_MAX_FAILURES = 3
try:
    client.post('/logout', data={})
    for _ in range(3):
        client.post('/login', data={'username': 'lockme', 'password': 'wrong-pass'})
    resp = client.post('/login', data={'username': 'lockme', 'password': 'correct-pass-9'})
    html_locked = text_of(resp)
finally:
    application.LOGIN_MAX_FAILURES = original_max
    application._login_failures.clear()

check('连续输错后会锁定（正确密码也进不去）', '次数过多' in html_locked, html_locked[:200])

# --- 验证码输错次数上限 ---
with app.app_context():
    application.db.session.add(application.EmailVerification(
        email='lockme@example.com', code='999999',
        expires_at=application.datetime.now() + application.timedelta(minutes=10),
        created_at=application.datetime.now(),
    ))
    application.db.session.commit()

original_attempts = application.MAX_CODE_ATTEMPTS
application.MAX_CODE_ATTEMPTS = 3
try:
    with client.session_transaction() as sess:
        sess['reset_username'] = 'lockme'
        sess['reset_email'] = 'lockme@example.com'
        sess['reset_email_verified'] = True
    for _ in range(3):
        client.post('/forgot_password', data={
            'step': '3', 'verification_code': '000000',
            'password': 'newpassword1', 'confirm_password': 'newpassword1',
        })
    # 第 4 次即使填对，也应该因为次数用尽而被拒绝
    resp = client.post('/forgot_password', data={
        'step': '3', 'verification_code': '999999',
        'password': 'newpassword1', 'confirm_password': 'newpassword1',
    })
    html_exceeded = text_of(resp)
finally:
    application.MAX_CODE_ATTEMPTS = original_attempts
    application._code_attempts.clear()

check('验证码输错次数用尽后被拒绝（即使填对）',
      '次数过多' in html_exceeded, html_exceeded[:200])

# --- 邮箱枚举：已注册和未注册的响应必须一致 ---
original_mail = application.send_verification_email
application.send_verification_email = lambda to_email, code: True
try:
    with app.app_context():
        application.db.session.add(application.User(
            username='enumuser', email='enum-known@example.com', email_verified=True,
            password_hash=application.generate_password_hash('whatever-123'),
        ))
        application.db.session.commit()

    known = client.post('/send_verification', data={'email': 'enum-known@example.com'}).get_json()
    unknown = client.post('/send_verification', data={'email': 'enum-unknown@example.com'}).get_json()
finally:
    application.send_verification_email = original_mail

check('已注册 / 未注册邮箱的响应完全一致',
      known.get('success') == unknown.get('success') and known.get('message') == unknown.get('message'),
      (known, unknown))

# --- 改密码后旧会话失效 ---
client.post('/logout', data={})
client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
check('alice 已登录', client.get('/').status_code == 200, None)
with app.app_context():
    alice_row = application.User.query.filter_by(username='alice').first()
    alice_row.session_version = (alice_row.session_version or 0) + 1
    application.db.session.commit()
resp = client.get('/', follow_redirects=False)
check('会话版本变化后旧会话被踢下线',
      resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))

# ---------------------------------------------------------------- 12. 前端交互回归
print('\n[12] 授权页按钮与 CSP')

resp = client.get('/login')
csp = resp.headers.get('Content-Security-Policy', '')
check('CSP 里没有 form-action（否则 OAuth 跳转会被 Chrome 拦死）',
      'form-action' not in csp, csp)
check('静态资源带缓存版本号', '?v=' in text_of(resp), text_of(resp)[:120])

app_js = (ROOT / 'src' / 'npwl' / 'static' / 'js' / 'app.js').read_text(encoding='utf-8')
handler_start = app_js.find('防重复提交')
handler = app_js[handler_start:handler_start + 900]
pos_timeout = handler.find('setTimeout')
pos_disable = handler.find('button.disabled = true')
check('提交处理里先 setTimeout 再禁用按钮（否则 decision 字段会丢失）',
      pos_timeout != -1 and pos_disable != -1 and pos_timeout < pos_disable,
      (pos_timeout, pos_disable))

# 授权页两个按钮都必须带 name="decision"，服务端靠它区分同意/拒绝
with app.app_context():
    application.db.session.add(application.OAuthClient(
        client_id='uiclient', client_secret_hash=None, name='按钮测试应用',
        redirect_uris='http://localhost:9999/cb', allowed_scopes='profile',
        is_confidential=False,
    ))
    application.db.session.commit()

client.post('/logout', data={})
client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
resp = client.get('/oauth/authorize', query_string={
    'response_type': 'code', 'client_id': 'uiclient',
    'redirect_uri': 'http://localhost:9999/cb', 'scope': 'profile',
    'code_challenge': 'x' * 43, 'code_challenge_method': 'S256',
})
html_consent = text_of(resp)
check('授权页有"拒绝"按钮（name=decision value=deny）',
      'name="decision" value="deny"' in html_consent, html_consent[:200])
check('授权页有"同意授权"按钮（name=decision value=approve）',
      'name="decision" value="approve"' in html_consent)

# ---------------------------------------------------------------- 13. 会话有效期
print('\n[13] 会话有效期（闲置超时 / 绝对上限 / 改密码踢会话）')

import time as _time  # noqa: E402

CONSENT_QS = {
    'response_type': 'code', 'client_id': 'uiclient',
    'redirect_uri': 'http://localhost:9999/cb', 'scope': 'profile',
    'code_challenge': 'x' * 43, 'code_challenge_method': 'S256',
}

# 闲置超时：把 last_activity 拨回 2 小时前
with client.session_transaction() as sess:
    sess['last_activity'] = _time.time() - 2 * 3600
resp = client.get('/oauth/authorize', query_string=CONSENT_QS)
check('闲置超时后 OAuth 授权页也要求重新登录',
      resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))

# 绝对有效期：登录 8 天后（默认上限 7 天）
client.post('/logout', data={})
client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
with client.session_transaction() as sess:
    sess['login_at'] = _time.time() - 8 * 24 * 3600
resp = client.get('/', follow_redirects=False)
check('超过绝对有效期（7 天）后被踢下线',
      resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))

# 改密码踢会话：OAuth 授权页也要生效（以前这里漏了）
client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
with app.app_context():
    row = application.User.query.filter_by(username='alice').first()
    row.session_version = (row.session_version or 0) + 1
    application.db.session.commit()
resp = client.get('/oauth/authorize', query_string=CONSENT_QS)
check('改密码后旧会话不能再批准 OAuth 授权',
      resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))

check('OAuth 元数据只声明支持 S256',
      client.get('/.well-known/oauth-authorization-server').get_json()
      .get('code_challenge_methods_supported') == ['S256'])

# ---------------------------------------------------------------- 14. 上线前补的三条
print('\n[14] 白名单回滚 / 发信限流 / 定期清理')

client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})

with app.app_context():
    row = application.User.query.filter_by(username='alice').first()
    row.mc_id1 = 'oldid'
    row.mc_id2 = 'herobrine'
    application.db.session.commit()

# 模拟：加新 ID 的白名单命令失败
calls = []


def flaky_whitelist(mc_id, action):
    calls.append((action, mc_id))
    return not (action == 'add' and mc_id == 'newid')


original_send = application.send_whitelist_command
original_out_server = application.OUT_SERVER
application.send_whitelist_command = flaky_whitelist
application.OUT_SERVER = False          # 严格模式才会把 API 失败当错误
try:
    resp = client.post('/', data={'mc_id1': 'newid', 'mc_id2': 'herobrine'})
finally:
    application.send_whitelist_command = original_send
    application.OUT_SERVER = original_out_server

check('加新 ID 失败时页面报错', '失败' in text_of(resp), text_of(resp)[:200])
check('失败后把旧 ID 加回白名单（回滚）', ('add', 'oldid') in calls, calls)
with app.app_context():
    row = application.User.query.filter_by(username='alice').first()
    check('失败后数据库保持原值', row.mc_id1 == 'oldid', row.mc_id1)

# 找回用户名：必须和发验证码共用同一套冷却
with app.app_context():
    application.EmailVerification.query.filter_by(
        email='alice@example.com').delete(synchronize_session=False)
    application.db.session.commit()

original_mail = application.send_mail
original_cooldown2 = application.SEND_CODE_COOLDOWN_SECONDS
application.send_mail = lambda to_email, subject, body: True
application.SEND_CODE_COOLDOWN_SECONDS = 60
try:
    client.post('/logout', data={})
    first = text_of(client.post('/find_username', data={'email': 'alice@example.com'}))
    second = text_of(client.post('/find_username', data={'email': 'alice@example.com'}))
finally:
    application.send_mail = original_mail
    application.SEND_CODE_COOLDOWN_SECONDS = original_cooldown2

check('找回用户名第一次能发', '已注册' in first or '发送' in first, first[:120])
check('找回用户名第二次被冷却挡住', '秒后再试' in second,
      _re.sub(r'\s+', ' ', _re.search(r'class="alert[^"]*">(.*?)</div>', second, _re.S).group(1))
      if 'class="alert' in second else second[:160])

# 长期运行时要定期清理数据库里的过期记录
with app.app_context():
    application.db.session.add(application.EmailVerification(
        email='expired-probe@example.com', code='000000',
        created_at=application.datetime.now() - application.timedelta(days=3),
        expires_at=application.datetime.now() - application.timedelta(days=2),
    ))
    application.db.session.commit()
    application._last_db_purge_ts = 0
    application.prune_memory_stores(force=True)
    left = application.EmailVerification.query.filter_by(email='expired-probe@example.com').count()
    application._last_db_purge_ts = 0
check('每小时会自动清理过期验证码', left == 0, f'剩余 {left} 条')

# ---------------------------------------------------------------- 15. 日志系统
print('\n[15] 日志系统')

import logging as _logging  # noqa: E402

log_file = TEST_LOG_DIR / 'app.log'
check('日志文件已创建', log_file.exists(), str(log_file))
log_text = log_file.read_text(encoding='utf-8') if log_file.exists() else ''

check('启动摘要写进日志', '启动完成' in log_text)
check('登录成功有审计记录', 'AUDIT 登录成功' in log_text)
check('登录失败有审计记录', 'AUDIT 登录失败' in log_text)
check('注册成功有审计记录', 'AUDIT 注册成功' in log_text)
check('MC ID 变更写进日志', 'AUDIT MC ID 变更' in log_text)
check('OAuth 授权/令牌有记录', 'AUDIT OAuth 授权同意' in log_text and 'OAuth 签发令牌' in log_text)
check('取消授权有审计记录', 'AUDIT 玩家取消第三方授权' in log_text)

# 隐私检查：日志里绝不能出现明文密码或完整邮箱
for secret in ('alicepass123', 'newbobpass456', 'bobpass123'):
    check(f'日志不含明文密码 {secret}', secret not in log_text)
check('邮箱在日志里做了脱敏', 'al***@example.com' in log_text, log_text[:200])
check('日志不含完整邮箱', 'alice@example.com' not in log_text)

# 日志级别可调；5xx 无论级别都会记录
logger = application.log
check('日志 handler 已挂上（控制台 + 文件）',
      len(logger.handlers) >= 2, f'{len(logger.handlers)} 个 handler')
check('日志会写入文件', any(isinstance(h, _logging.FileHandler) for h in logger.handlers))

old_level = logger.level
logger.setLevel(_logging.DEBUG)
try:
    client.get('/nonexistent-page-for-logging')
finally:
    logger.setLevel(old_level)

# 审计日志后面应该跟一句吐槽（但前面的 key=value 必须完整保留）
application.audit('登录成功', user='flavorbot', ip='127.0.0.1')
for _h in logger.handlers:
    _h.flush()
flavor_lines = [ln for ln in log_file.read_text(encoding='utf-8').splitlines()
                if 'flavorbot' in ln]
check('审计日志带吐槽', bool(flavor_lines) and flavor_lines[-1].count('|') >= 2,
      flavor_lines[-1:] or '没找到')
check('吐槽不影响结构化字段',
      all(part in flavor_lines[-1] for part in ('AUDIT 登录成功', 'user=flavorbot', 'ip=127.0.0.1'))
      if flavor_lines else False)

# 按天切分：每天零点生成 app.log.YYYY-MM-DD，超过保留天数的自动删
from logging.handlers import TimedRotatingFileHandler as _TRH  # noqa: E402
import re as _re3  # noqa: E402

file_handlers = [h for h in logger.handlers if isinstance(h, _TRH)]
check('使用按天切分的 handler', len(file_handlers) == 1, [type(h).__name__ for h in logger.handlers])
handler = file_handlers[0]
check('切分时机是每天零点', handler.when.lower() == 'midnight', handler.when)
check('保留天数与配置一致', handler.backupCount == application.LOG_KEEP_DAYS,
      f'handler={handler.backupCount} 配置={application.LOG_KEEP_DAYS}')

# 造一批"很早以前"的日志，切分时超出保留数量的部分应当被自动清掉
for day in range(1, 21):
    (TEST_LOG_DIR / f'app.log.2000-01-{day:02d}').write_text('很久以前的日志\n', encoding='utf-8')

handler.doRollover()

dated_files = [p for p in TEST_LOG_DIR.glob('app.log.*')
               if _re3.fullmatch(r'app\.log\.\d{4}-\d{2}-\d{2}', p.name)]
check('切分后生成按日期命名的文件', bool(dated_files), [p.name for p in TEST_LOG_DIR.glob('app.log.*')])
check('日志文件名是 YYYY-MM-DD 格式',
      all(_re3.fullmatch(r'app\.log\.\d{4}-\d{2}-\d{2}', p.name) for p in dated_files))
check('归档文件数量不超过保留天数', len(dated_files) <= application.LOG_KEEP_DAYS,
      f'{len(dated_files)} 个（上限 {application.LOG_KEEP_DAYS}）')
check('最旧的日志被自动删除', not (TEST_LOG_DIR / 'app.log.2000-01-01').exists())
check('切分后今天的 app.log 依然存在', log_file.exists())

# ---------------------------------------------------------------- 16. MC ID 大小写 / 配置容错
print('\n[16] MC ID 大小写 + .env 配置容错')

client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})

calls = []


def record_whitelist(mc_id, action):
    calls.append((action, mc_id))
    return True


original_send = application.send_whitelist_command
application.send_whitelist_command = record_whitelist
try:
    resp = client.post('/', data={'mc_id1': 'NoTcH', 'mc_id2': 'herobrine'})
finally:
    application.send_whitelist_command = original_send

html = text_of(resp)
check('大小写混合的 ID 能绑定成功', 'MC ID 绑定成功' in html, html[:200])
with app.app_context():
    row = application.User.query.filter_by(username='alice').first()
    check('数据库保留玩家原始大小写', row.mc_id1 == 'NoTcH', row.mc_id1)
check('页面显示原始大小写', 'NoTcH' in html)
check('下发给 MCSManager 的命令保留大小写', ('add', 'NoTcH') in calls, calls)

# 另一个人用全小写也不能抢同一个 ID（同一个 MC 账号）
client.post('/logout', data={})
with app.app_context():
    application.db.session.add(application.User(
        username='carol', email='carol@example.com', email_verified=True,
        password_hash=application.generate_password_hash('carolpass123'),
    ))
    application.db.session.commit()
client.post('/login', data={'username': 'carol', 'password': 'carolpass123'})

resp = client.post('/', data={'mc_id1': 'notch', 'mc_id2': ''})
check('大小写不同也算已被别人绑定', '已被其他用户绑定' in text_of(resp), text_of(resp)[:300])

resp = client.post('/', data={'mc_id1': 'AbC', 'mc_id2': 'abc'})
check('两个 ID 只差大小写也会被拒绝', '两个 MC ID 不能相同' in text_of(resp), text_of(resp)[:300])

# 数据库层兜底：NOCASE 唯一索引存在
with app.app_context():
    index_names = [row[0] for row in application.db.session.execute(
        application.text("SELECT name FROM sqlite_master WHERE type='index' AND name LIKE '%nocase%'"))]
check('数据库有不区分大小写的唯一索引', len(index_names) >= 2, index_names)

# .env 里数字配置写错（行尾注释/空值/非法值）不该让程序起不来
os.environ['WLTEST_INT'] = '14# 保留多少天'
check('整数配置容忍行尾注释（无空格）', application.env_int('WLTEST_INT', 5) == 14)
os.environ['WLTEST_INT'] = '14 # 注释'
check('整数配置容忍行尾注释（有空格）', application.env_int('WLTEST_INT', 5) == 14)
os.environ['WLTEST_INT'] = ''
check('整数配置为空时用默认值', application.env_int('WLTEST_INT', 5) == 5)
os.environ['WLTEST_INT'] = 'abc'
check('整数配置非法时用默认值（不抛异常）', application.env_int('WLTEST_INT', 5) == 5)
del os.environ['WLTEST_INT']

# ---------------------------------------------------------------- 17. 发信逻辑
print('\n[17] 邮件发送：端口自适应 / 中文主题')

import smtplib as _smtplib  # noqa: E402

_MAIL_INSTANCES = []


class _FakeSMTP:
    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        self.used_ssl = False
        self.started_tls = False
        self.sent = []
        _MAIL_INSTANCES.append(self)

    def ehlo(self):
        pass

    def has_extn(self, name):
        return name == 'starttls'

    def starttls(self):
        self.started_tls = True

    def login(self, username, password):
        self.login_args = (username, password)

    def sendmail(self, sender, to, msg):
        self.sent.append((sender, to, msg))

    def quit(self):
        pass


class _FakeSMTPSSL(_FakeSMTP):
    def __init__(self, host, port, timeout=None):
        super().__init__(host, port, timeout)
        self.used_ssl = True


_orig_smtp, _orig_smtp_ssl = _smtplib.SMTP, _smtplib.SMTP_SSL
_orig_port = application.SMTP_PORT
_smtplib.SMTP = _FakeSMTP
_smtplib.SMTP_SSL = _FakeSMTPSSL
application.send_mail = REAL_SEND_MAIL      # 用真实实现（其余测试用的是假的）
try:
    application.SMTP_PORT = 465
    sent_465 = application.send_mail('x@example.com', '中文主题·测试', '正文也是中文')
    inst_465 = _MAIL_INSTANCES[-1]

    application.SMTP_PORT = 587
    sent_587 = application.send_mail('x@example.com', '中文主题', '正文')
    inst_587 = _MAIL_INSTANCES[-1]
finally:
    _smtplib.SMTP = _orig_smtp
    _smtplib.SMTP_SSL = _orig_smtp_ssl
    application.SMTP_PORT = _orig_port
    application.send_mail = fake_send_mail

check('465 端口用 SSL 直连', sent_465 and inst_465.used_ssl and not inst_465.started_tls)
check('587 端口用 STARTTLS 升级', sent_587 and (not inst_587.used_ssl) and inst_587.started_tls)
check('收件人正确', inst_465.sent and inst_465.sent[0][1] == 'x@example.com')

msg_465 = inst_465.sent[0][2] if inst_465.sent else ''
check('中文主题被正确编码（不会 ascii 报错）', msg_465.isascii(), msg_465[:120])
check('主题是 RFC 2047 编码', '=?utf-8?' in msg_465.lower(), msg_465[:200])
check('中文正文被编码而不是裸塞', '正文也是中文' not in msg_465)

# ---------------------------------------------------------------- 18. MC 插件接口
print('\n[18] MC 插件接口（插件拉名单 / 查玩家 / 心跳 / 插件模式）')

PLUGIN_BASE = '/api/plugin/v1'
# 没配 Key 时接口整体关闭，不能悄悄把整张名单漏出去
resp = client.get(f'{PLUGIN_BASE}/whitelist')
check('没配 PLUGIN_API_KEY 时接口返回 503', resp.status_code == 503, resp.status_code)
check('503 是纯文本且说清原因',
      resp.headers.get('Content-Type', '').startswith('text/plain') and '未启用' in text_of(resp),
      text_of(resp)[:120])

_orig_plugin_key = application.PLUGIN_API_KEY
application.PLUGIN_API_KEY = 'test-plugin-key-' + 'x' * 20
_plugin_module.PLUGIN_API_KEY = application.PLUGIN_API_KEY
GOOD_AUTH = {'Authorization': 'Bearer ' + application.PLUGIN_API_KEY}

resp = client.get(f'{PLUGIN_BASE}/ping')
check('没有 Authorization 头 → 401', resp.status_code == 401, resp.status_code)
resp = client.get(f'{PLUGIN_BASE}/ping', headers={'Authorization': 'Bearer wrong-key'})
check('Key 不对 → 401', resp.status_code == 401, resp.status_code)
resp = client.get(f'{PLUGIN_BASE}/ping', headers=GOOD_AUTH)
check('Key 正确 → ping 返回 OK', resp.status_code == 200 and text_of(resp).startswith('OK '),
      (resp.status_code, text_of(resp)[:80]))

# 造两个确定的绑定（直接写库，不依赖前面用例的残留状态）
with app.app_context():
    alice = application.User.query.filter_by(username='alice').first()
    alice.mc_id1 = 'PluginCase'
    alice.mc_id2 = 'Second_Name'
    application.db.session.commit()

resp = client.get(f'{PLUGIN_BASE}/whitelist', headers=GOOD_AUTH)
body = text_of(resp)
check('白名单接口返回 200', resp.status_code == 200, resp.status_code)
check('响应是纯文本', resp.headers.get('Content-Type', '').startswith('text/plain'),
      resp.headers.get('Content-Type'))
check('协议头是 # FLWHITELIST 1', '# FLWHITELIST 1' in body, body[:80])
check('带 count 注释', '# count=' in body, body[:120])
check('名单里有两个绑定值（大小写原样）', 'PluginCase' in body and 'Second_Name' in body, body)
check('返回了 ETag', bool(resp.headers.get('ETag')), resp.headers.get('ETag'))

resp304 = client.get(f'{PLUGIN_BASE}/whitelist',
                     headers={**GOOD_AUTH, 'If-None-Match': resp.headers.get('ETag', '')})
check('名单没变时带 If-None-Match 返回 304', resp304.status_code == 304, resp304.status_code)

resp = client.get(f'{PLUGIN_BASE}/check?name=plugincase', headers=GOOD_AUTH)
body = text_of(resp)
check('查大小写不同的名字也认（ALLOW）', resp.status_code == 200 and body.startswith('ALLOW'),
      (resp.status_code, body[:80]))
check('ALLOW 第二行是网站里存的规范大小写', 'PluginCase' in body, body[:120])

resp = client.get(f'{PLUGIN_BASE}/check?name=NobodyHere', headers=GOOD_AUTH)
check('没绑定的名字 → DENY', text_of(resp).startswith('DENY'), text_of(resp)[:80])

resp = client.get(f'{PLUGIN_BASE}/check?name=bad%20name', headers=GOOD_AUTH)
check('非法名字 → 400', resp.status_code == 400, resp.status_code)

resp = client.post(f'{PLUGIN_BASE}/heartbeat',
                   data={'name': '冒烟测试服', 'version': '1.0.0', 'online': '3'}, headers=GOOD_AUTH)
check('心跳上报成功', resp.status_code == 200 and text_of(resp).strip() == 'OK',
      (resp.status_code, text_of(resp)[:50]))
with app.app_context():
    hb = application.PluginHeartbeat.query.filter_by(server_name='冒烟测试服').first()
    check('心跳写进了 plugin_heartbeat 表', hb is not None and hb.online_players == 3, hb)

# 插件模式：不再调用 MCSManager，但数据库照样写入
_orig_mode = application.WHITELIST_MODE
_orig_cmd = application.send_whitelist_command


def _should_not_be_called(mc_id, action):
    raise AssertionError('插件模式下不应该再调用 MCSManager')


application.send_whitelist_command = _should_not_be_called
application.WHITELIST_MODE = 'plugin'
try:
    # 用一个干净的账号，避免被前面"登录失败限流/改密码踢会话"那几节留下的状态干扰
    with app.app_context():
        if not application.User.query.filter_by(username='pluginmode').first():
            application.db.session.add(application.User(
                username='pluginmode',
                email='pluginmode@example.com',
                email_verified=True,
                password_hash=application.generate_password_hash('pluginmodepass123'),
                role='user',
            ))
            application.db.session.commit()
    client.post('/logout', data={})
    client.post('/login', data={'username': 'pluginmode', 'password': 'pluginmodepass123'})
    check('插件模式测试账号已登录', client.get('/').status_code == 200)

    resp = client.post('/', data={'mc_id1': 'PluginMode1', 'mc_id2': 'PluginMode2'})
    check('插件模式下绑定成功且不碰 MCSManager', '绑定成功' in text_of(resp),
          (resp.status_code, text_of(resp)[-600:]))
    with app.app_context():
        pm_user = application.User.query.filter_by(username='pluginmode').first()
        check('插件模式下数据库照样更新',
              (pm_user.mc_id1, pm_user.mc_id2) == ('PluginMode1', 'PluginMode2'),
              (pm_user.mc_id1, pm_user.mc_id2))
finally:
    application.WHITELIST_MODE = _orig_mode
    application.send_whitelist_command = _orig_cmd
    application.PLUGIN_API_KEY = _orig_plugin_key
    _plugin_module.PLUGIN_API_KEY = _orig_plugin_key

# ---------------------------------------------------------------- 19. 管理后台
print('\n[19] 管理后台 /admin（中文化 / 换皮 / 仪表盘 / CSP 修复）')

client.post('/logout', data={})

resp = client.get('/admin/')
check('未登录访问后台跳登录页',
      resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      resp.headers.get('Location'))

with app.app_context():
    if not application.User.query.filter_by(username='boss').first():
        application.db.session.add(application.User(
            username='boss',
            email='boss@example.com',
            email_verified=True,
            password_hash=application.generate_password_hash('bosspass123'),
            role='admin',
        ))
        application.db.session.commit()

resp = client.post('/login', data={'username': 'boss', 'password': 'bosspass123'})
check('管理员能登录', resp.status_code == 302, resp.status_code)

resp = client.get('/admin/')
admin_home = text_of(resp)
check('后台首页能打开', resp.status_code == 200, resp.status_code)
check('后台首页换成了仪表盘（有统计卡）', 'wh-stat' in admin_home)
check('仪表盘显示白名单条目', '白名单条目' in admin_home)
check('仪表盘显示插件状态', '插件状态' in admin_home)
check('仪表盘显示最近注册', '最近注册' in admin_home)
check('后台新侧栏导航完整', all(x in admin_home for x in (
    '总览', '账号管理', 'OAuth 应用管理', '高级设置', '插件心跳', '验证码管理', '令牌管理',
    'FRONTEND 设置', '.ENV设置（实验性）')))
check('后台品牌名跟随 frontend.json', application.t('admin.brand_title') in admin_home)
check('后台 CSS 和 JS 都被引用', 'css/admin.css' in admin_home and 'js/admin.js' in admin_home)

resp = client.get('/admin/user/')
user_list = text_of(resp)
check('用户列表能打开', resp.status_code == 200, resp.status_code)
check('用户列表表头中文化', '用户名' in user_list and '主 MC ID' in user_list)
check('用户列表不显示密码哈希', 'password_hash' not in user_list)
check('角色列显示中文', '普通玩家' in user_list)
check('删除按钮改成 data-confirm（确认框不再被 CSP 拦掉）', 'data-confirm=' in user_list)
check('删除按钮里没有内联 onclick', 'faHelpers.safeConfirm' not in user_list)
check('批量操作改成 data-model-action', 'data-model-action=' in user_list)

resp = client.get('/admin/envsettings/')
env_page = text_of(resp)
check('ENV 设置页能打开', resp.status_code == 200 and '.ENV 设置' in env_page, resp.status_code)
check('ENV 编辑页有文本框、掩码说明和 .env.example 示例',
      'name="content"' in env_page and '********' in env_page and '查看 .env.example 示例模板' in env_page)
check('未由 start 脚本托管时提示手动重启', '未托管，需手动重启' in env_page)

resp = client.get('/admin/frontendsettings/')
frontend_page = text_of(resp)
check('FRONTEND 设置页能打开且带 JSON 编辑器',
      resp.status_code == 200 and 'id="frontend-content"' in frontend_page
      and '查看 frontend.example.json 示例模板' in frontend_page, resp.status_code)
check('FRONTEND 设置页带字段说明和重启提示',
      '字段速查' in frontend_page and '未托管，需手动重启' in frontend_page)

resp = client.get('/admin/emailverification/')
check('验证码页是只读列表（没有新建按钮）',
      resp.status_code == 200 and '新建' not in text_of(resp), resp.status_code)

client.post('/logout', data={})
client.post('/login', data={'username': 'pluginmode', 'password': 'pluginmodepass123'})
resp = client.get('/admin/')
check('普通玩家进不了后台',
      resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      resp.status_code)
client.post('/logout', data={})

# ---------------------------------------------------------------- [20] 反代配置自检
# 线上最容易踩的坑：Nginx 传了 X-Forwarded-Proto，但 .env 里忘了 TRUST_PROXY_HOPS=1，
# 于是 Flask 一直以为自己在 http 上（跳转变明文、按 IP 的限流全站共用一个桶）。
# app.py 里有个只在第一个请求喊一次的自检，这里验证它真的会喊、而且不刷屏。
print('\n[20] 反代配置自检')
_old_hops = application.TRUST_PROXY_HOPS
_old_flag = application._PROXY_CONFIG_WARNED
_warned = []
_real_warn = application.log.warning


def _capture_warn(msg, *a, **k):
    _warned.append(msg % a if a else msg)


application.TRUST_PROXY_HOPS = 0          # 模拟"忘了配"
application._PROXY_CONFIG_WARNED = False
# 本地 .env 里配了 hops，导入时就套上了 ProxyFix（外面还包了一层 X-Real-IP 兜底）；
# 这里把两层都剥掉，露出最底层的 app，模拟线上"完全没配"的真实情况
_old_wsgi = application.app.wsgi_app
_bare_app = _old_wsgi
while True:
    _inner = getattr(_bare_app, 'wsgi_app', None) or getattr(_bare_app, 'app', None)
    if _inner is None:
        break
    _bare_app = _inner
application.app.wsgi_app = _bare_app
application.log.warning = _capture_warn
try:
    client.get('/login', headers={'X-Forwarded-Proto': 'https'})
    client.get('/login', headers={'X-Forwarded-Proto': 'https'})
finally:
    application.log.warning = _real_warn
    application.app.wsgi_app = _old_wsgi

_hits = [m for m in _warned if 'TRUST_PROXY_HOPS' in m]
check('反代传了 https 但没配 hops 时会警告', len(_hits) == 1, _warned)
check('同一条警告只喊一次（不刷屏）', len(_hits) == 1, len(_warned))

# ② 配了 hops 但链路上还有一层本地代理（XFF 末尾还是 127.0.0.1）也要喊：
#    这就是"Nginx 前面还有个 WAF"或"改完 .env 没重启"的典型现场
application._PROXY_CONFIG_WARNED = False
application.TRUST_PROXY_HOPS = 1
_warned.clear()
application.log.warning = _capture_warn
try:
    client.get('/login', headers={'X-Forwarded-For': '203.0.113.9, 127.0.0.1',
                                  'X-Forwarded-Proto': 'https'})
finally:
    application.log.warning = _real_warn
_hits = [m for m in _warned if 'TRUST_PROXY_HOPS' in m]
check('IP 被还原成回环时也会警告（层数不够 / 改完没重启）', len(_hits) == 1, _warned)

# ③ 本地直连（没有任何代理头）不该有噪音
application._PROXY_CONFIG_WARNED = False
_warned.clear()
application.log.warning = _capture_warn
try:
    client.get('/login')
finally:
    application.log.warning = _real_warn
check('本地直连（无代理头）不报警', not _warned, _warned)

# ④ 两层代理（Nginx 前面还有一层 WAF）时的还原效果：
#    X-Forwarded-For 是逐跳追加的，要按层数从右往左数；
#    X-Forwarded-Proto 只被最近一跳覆盖，整条链只有一个值，
#    所以 hops=2 时协议也必须能还原（否则 IP 对了、跳转还是 http://）。
print('[20.1] 多跳代理还原')
from werkzeug.middleware.proxy_fix import ProxyFix as _ProxyFix  # noqa: E402

_SEEN = []


class _CaptureEnviron:
    def __init__(self, inner, box):
        self.inner = inner
        self.box = box

    def __call__(self, environ, start_response):
        self.box.append((environ.get('REMOTE_ADDR'), environ.get('wsgi.url_scheme')))
        return self.inner(environ, start_response)


_base = _bare_app
application.app.wsgi_app = _ProxyFix(
    _CaptureEnviron(_base, _SEEN), x_for=2, x_proto=1, x_host=1)
try:
    client.get('/login', headers={'X-Forwarded-For': '203.0.113.9, 127.0.0.1',
                                  'X-Forwarded-Proto': 'https'})
finally:
    application.app.wsgi_app = _old_wsgi

check('两层代理：remote_addr 取 XFF 倒数第二个（真实客户端）',
      _SEEN and _SEEN[-1][0] == '203.0.113.9', _SEEN)
check('两层代理：单个 X-Forwarded-Proto 也能还原成 https',
      _SEEN and _SEEN[-1][1] == 'https', _SEEN)

# ⑤ 上游只传 X-Real-IP（不传 X-Forwarded-For / -Proto）：
#    这是"日志里 XFF 为空但 X-Real-IP 有真实 IP"的现场——hops 填几都没用，
#    靠 X-Real-IP 兜底补进 XFF 链才能还原；协议头缺失时按 TRUST_PROXY_HTTPS 决定。
print('[20.2] X-Real-IP 兜底')
_old_https_flag = application.TRUST_PROXY_HTTPS

_SEEN_TS = []
application.TRUST_PROXY_HTTPS = True
application.app.wsgi_app = application._ProxyHeaderFallback(
    _ProxyFix(_CaptureEnviron(_bare_app, _SEEN_TS), x_for=1, x_proto=1, x_host=1))
try:
    client.get('/login', headers={'X-Real-IP': '203.0.113.9'})
finally:
    application.app.wsgi_app = _old_wsgi
check('上游只传 X-Real-IP 时也能还原出真实 IP',
      _SEEN_TS and _SEEN_TS[-1][0] == '203.0.113.9', _SEEN_TS)
check('TRUST_PROXY_HTTPS=true 时缺失的协议头按 https 处理',
      _SEEN_TS and _SEEN_TS[-1][1] == 'https', _SEEN_TS)

_SEEN_TF = []
application.TRUST_PROXY_HTTPS = False
application.app.wsgi_app = application._ProxyHeaderFallback(
    _ProxyFix(_CaptureEnviron(_bare_app, _SEEN_TF), x_for=1, x_proto=1, x_host=1))
try:
    client.get('/login', headers={'X-Real-IP': '203.0.113.9'})
finally:
    application.app.wsgi_app = _old_wsgi
    application.TRUST_PROXY_HTTPS = _old_https_flag
check('TRUST_PROXY_HTTPS 没开时不瞎猜协议（保持 http）',
      _SEEN_TF and _SEEN_TF[-1][1] == 'http', _SEEN_TF)

application.TRUST_PROXY_HOPS = _old_hops
application._PROXY_CONFIG_WARNED = _old_flag

# ---------------------------------------------------------------- 21. 封禁 / 解封 / 最后登录 IP
print('\n[21] 封禁 / 解封 / 最后登录 IP')

# 造一个干净的账号，绑定两个 MC ID
with app.app_context():
    if not application.User.query.filter_by(username='banneduser').first():
        application.db.session.add(application.User(
            username='banneduser', email='banneduser@example.com', email_verified=True,
            password_hash=application.generate_password_hash('bannedpass123'),
            role='user',
        ))
        application.db.session.commit()
client.post('/logout', data={})
client.post('/login', data={'username': 'banneduser', 'password': 'bannedpass123'})
resp = client.post('/', data={'mc_id1': 'BanMe1', 'mc_id2': 'BanMe2'})
check('封禁测试账号绑定成功', '绑定成功' in text_of(resp), text_of(resp)[:200])

with app.app_context():
    u = application.User.query.filter_by(username='banneduser').first()
    check('登录后记录了最后登录 IP', u.last_login_ip is not None and u.last_login_at is not None,
          (u.last_login_ip, u.last_login_at))

# 管理员封禁
client.post('/logout', data={})
client.post('/login', data={'username': 'boss', 'password': 'bosspass123'})
with app.app_context():
    target_id = application.User.query.filter_by(username='banneduser').first().id
resp = client.post(f'/admin/ban-user/{target_id}', data={})
check('封禁接口跳回用户列表', resp.status_code == 302 and '/admin/user/' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))

with app.app_context():
    target = application.User.query.filter_by(username='banneduser').first()
    check('封禁后 banned 标记为 True', bool(target.banned))
    check('封禁后 MC ID 仍保留在数据库（首页还能显示）',
          (target.mc_id1, target.mc_id2) == ('BanMe1', 'BanMe2'), (target.mc_id1, target.mc_id2))
    check('封禁后记录了封禁人', target.banned_by == 'boss', target.banned_by)
    snapshot_ids = [mc for mc, _ in application._whitelist_snapshot()]
    check('封禁后其 MC ID 不在白名单快照里',
          'BanMe1' not in snapshot_ids and 'BanMe2' not in snapshot_ids, snapshot_ids)

# 插件查单个玩家：封禁中的 ID 也要 DENY
_orig_pk = application.PLUGIN_API_KEY
application.PLUGIN_API_KEY = 'test-plugin-key-' + 'x' * 20
_plugin_module.PLUGIN_API_KEY = application.PLUGIN_API_KEY
try:
    resp = client.get('/api/plugin/v1/check?name=banme1',
                      headers={'Authorization': 'Bearer ' + application.PLUGIN_API_KEY})
    check('封禁后插件查其 ID 返回 DENY', text_of(resp).startswith('DENY'), text_of(resp)[:80])
finally:
    application.PLUGIN_API_KEY = _orig_pk
    _plugin_module.PLUGIN_API_KEY = _orig_pk

# 被封的人登录主页能看到通知、且不能改 ID
client.post('/logout', data={})
client.post('/login', data={'username': 'banneduser', 'password': 'bannedpass123'})
html = text_of(client.get('/'))
check('封禁用户首页显示封禁通知', '账户已被临时限制' in html and '星光手册' in html, html[:300])
check('封禁用户首页没有编辑/解绑表单', 'id-edit' not in html and 'unbind-form' not in html and 'name="mc_id1"' not in html,
      html[:300])
check('封禁用户首页仍显示绑定的 ID', 'BanMe1' in html and 'BanMe2' in html, html[:300])

resp = client.post('/', data={'mc_id1': 'Hacked', 'mc_id2': 'BanMe2'})
check('封禁用户改 MC ID 被拒绝', '无法调整' in text_of(resp), text_of(resp)[:300])
with app.app_context():
    target = application.User.query.filter_by(username='banneduser').first()
    check('封禁用户 MC ID 保持原值', target.mc_id1 == 'BanMe1', target.mc_id1)

# 别人也不能绑定封禁账号名下的 ID
client.post('/logout', data={})
client.post('/login', data={'username': 'carol', 'password': 'carolpass123'})
resp = client.post('/', data={'mc_id1': 'banme1', 'mc_id2': ''})
check('别人不能绑定封禁账号的 ID', '已被其他用户绑定' in text_of(resp), text_of(resp)[:300])

# 解封：解绑所有 ID + 放开权限
client.post('/logout', data={})
client.post('/login', data={'username': 'boss', 'password': 'bosspass123'})
with app.app_context():
    target_id = application.User.query.filter_by(username='banneduser').first().id
resp = client.post(f'/admin/unban-user/{target_id}', data={})
check('解封接口跳回用户列表', resp.status_code == 302 and '/admin/user/' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))
with app.app_context():
    target = application.User.query.filter_by(username='banneduser').first()
    check('解封后 banned 标记清除', not target.banned)
    check('解封后 MC ID 已全部解绑', target.mc_id1 is None and target.mc_id2 is None,
          (target.mc_id1, target.mc_id2))

# ---------------------------------------------------------------- 22. Microsoft 登录
print('\n[22] Microsoft 登录（OAuth2 / OIDC 客户端）')

_MS_ORIG = {k: getattr(application, k) for k in (
    'MS_LOGIN_ENABLED', 'MS_CLIENT_ID', 'MS_CLIENT_SECRET', 'MS_TENANT',
    'MS_REDIRECT_URI', 'MS_AUTO_CREATE', 'MS_LINK_BY_EMAIL')}

application.MS_LOGIN_ENABLED = True
application.MS_CLIENT_ID = 'test-client-id'
application.MS_CLIENT_SECRET = 'test-client-secret'
application.MS_TENANT = 'common'
application.MS_REDIRECT_URI = ''
application.MS_AUTO_CREATE = True
application.MS_LINK_BY_EMAIL = True
# Microsoft 登录已拆到 src/npwl/microsoft_auth.py；测试既改应用模块上的公开值，
# 也同步给实际执行路由的模块（真实运行时配置只在启动时注入一次）。
for _key in _MS_ORIG:
    setattr(_ms_module, _key, getattr(application, _key))


class _FakeMsResp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


_ms_calls = {'post': [], 'get': []}


def _fake_ms_post(url, data=None, timeout=None):
    _ms_calls['post'].append({'url': url, 'data': dict(data or {})})
    return _FakeMsResp({'access_token': 'fake-access-token', 'token_type': 'Bearer', 'expires_in': 3600})


def _fake_ms_get(url, headers=None, timeout=None):
    _ms_calls['get'].append({'url': url, 'headers': dict(headers or {})})
    return _FakeMsResp({'sub': 'ms-sub-123', 'name': 'MS Player',
                        'email': 'msplayer@example.com', 'preferred_username': 'msplayer@example.com'})


_orig_post = application.requests.post
_orig_get = application.requests.get
application.requests.post = _fake_ms_post
application.requests.get = _fake_ms_get


def _ms_begin(mode='login'):
    """直接打开 Microsoft 登录 / 绑定入口（不再经过 Turnstile 验证页）。"""
    return client.get('/bind-microsoft' if mode == 'bind' else '/auth/microsoft')


try:
    # 1) 按钮出现
    client.post('/logout', data={})
    check('登录页显示 Microsoft 按钮', '使用 Microsoft Account 登录' in text_of(client.get('/login')))
    check('注册页显示 Microsoft 按钮', '使用 Microsoft Account 继续' in text_of(client.get('/register')))

    # 2) 点登录按钮直接 302 到 Microsoft（带 PKCE / state），不再先经 Turnstile
    resp = _ms_begin('login')
    loc = resp.headers.get('Location', '')
    check('点登录按钮直接跳到 Microsoft 登录页',
          resp.status_code == 302 and 'login.microsoftonline.com' in loc, loc)
    check('旧的 Microsoft 人机验证入口已删除',
          client.get('/auth/microsoft/start').status_code == 404)
    check('授权地址带 client_id', 'client_id=test-client-id' in loc, loc)
    check('授权地址带 S256 PKCE', 'code_challenge_method=S256' in loc, loc)
    check('授权地址带 state', 'state=' in loc, loc)
    with client.session_transaction() as sess:
        state = sess.get('ms_state')
    check('state 已存进 session', bool(state))

    # 3) 回调：没有匹配账号 → 去「完善账号」（此时还没建号）
    resp = client.get('/auth/microsoft/callback?code=fake-code&state=' + state)
    check('没有匹配账号时先跳去完善账号页（不急着建号）',
          resp.status_code == 302 and '/complete-signup' in resp.headers.get('Location', ''),
          (resp.status_code, resp.headers.get('Location')))
    with app.app_context():
        check('此时还没有创建任何账号',
              application.User.query.filter_by(microsoft_oid='ms-sub-123').count() == 0)

    resp = client.get('/complete-signup')
    html = text_of(resp)
    check('完善账号页能打开', resp.status_code == 200 and '完善你的账号' in html, resp.status_code)
    check('用户名输入框预填了建议名', 'value="msplayer"' in html, html[:300])
    check('页面显示了 Microsoft 邮箱', 'msplayer@example.com' in html)

    resp = client.post('/complete-signup', data={
        'username': 'bad name!', 'password': 'msSetPass123', 'confirm_password': 'msSetPass123'})
    check('用户名不合法被拒绝', '用户名格式不正确' in text_of(resp), text_of(resp)[:200])
    resp = client.post('/complete-signup', data={
        'username': 'alice', 'password': 'msSetPass123', 'confirm_password': 'msSetPass123'})
    check('用户名被占用被拒绝', '已经被占用' in text_of(resp), text_of(resp)[:200])
    resp = client.post('/complete-signup', data={
        'username': 'msplayer2', 'password': 'short', 'confirm_password': 'short'})
    check('密码太短被拒绝', '至少为 8 位' in text_of(resp), text_of(resp)[:200])
    resp = client.post('/complete-signup', data={
        'username': 'msplayer2', 'password': 'msSetPass123', 'confirm_password': 'different1'})
    check('两次密码不一致被拒绝', '不一致' in text_of(resp), text_of(resp)[:200])

    # 正常创建：用户自己定用户名 + 密码
    resp = client.post('/complete-signup', data={
        'username': 'msplayer2', 'password': 'msSetPass123', 'confirm_password': 'msSetPass123'})
    check('填好用户名密码后创建成功并登录',
          resp.status_code == 302 and resp.headers.get('Location', '').endswith('/'),
          (resp.status_code, resp.headers.get('Location')))
    with app.app_context():
        ms_user = application.User.query.filter_by(microsoft_oid='ms-sub-123').first()
        check('账号已创建', ms_user is not None)
        if ms_user:
            check('用户名用了玩家自己填的', ms_user.username == 'msplayer2', ms_user.username)
            check('邮箱来自 Microsoft', ms_user.email == 'msplayer@example.com', ms_user.email)
            check('邮箱标记为已验证', bool(ms_user.email_verified))
            check('密码哈希可用（不是随机占位）',
                  application.check_password_hash(ms_user.password_hash, 'msSetPass123'))
    check('创建后首页能打开', '欢迎回来' in text_of(client.get('/')))

    # 设的密码也能用来登录
    client.post('/logout', data={})
    resp = client.post('/login', data={'username': 'msplayer2', 'password': 'msSetPass123'})
    check('用自定的用户名 + 密码也能登录',
          resp.status_code == 302 and resp.headers.get('Location', '').endswith('/'),
          resp.status_code)

    # 4) 再次用 Microsoft 登录：复用同一个账号，直接进首页
    client.post('/logout', data={})
    _ms_begin('login')
    with client.session_transaction() as sess:
        state2 = sess.get('ms_state')
    resp = client.get('/auth/microsoft/callback?code=fake-code&state=' + state2)
    check('已有 Microsoft 账号再次登录直接回首页',
          resp.status_code == 302 and resp.headers.get('Location', '').endswith('/'),
          (resp.status_code, resp.headers.get('Location')))
    with app.app_context():
        check('再次登录不新增账号',
              application.User.query.filter_by(microsoft_oid='ms-sub-123').count() == 1)

    # 5) 邮箱已存在：按邮箱自动绑定到老账号
    client.post('/logout', data={})
    with app.app_context():
        application.db.session.add(application.User(
            username='mslink', email='mslink@example.com', email_verified=True,
            password_hash=application.generate_password_hash('mslinkpass123')))
        application.db.session.commit()
    application.requests.get = lambda url, headers=None, timeout=None: _FakeMsResp(
        {'sub': 'ms-sub-link', 'name': 'Link Me', 'email': 'mslink@example.com'})
    _ms_begin('login')
    with client.session_transaction() as sess:
        state3 = sess.get('ms_state')
    resp = client.get('/auth/microsoft/callback?code=fake-code&state=' + state3)
    check('邮箱命中老账号时直接登录（不要求完善资料）',
          resp.status_code == 302 and resp.headers.get('Location', '').endswith('/'),
          (resp.status_code, resp.headers.get('Location')))
    with app.app_context():
        linked = application.User.query.filter_by(username='mslink').first()
        check('老账号被自动绑定 Microsoft 身份',
              linked is not None and linked.microsoft_oid == 'ms-sub-link',
              linked.microsoft_oid if linked else None)
    application.requests.get = _fake_ms_get

    # 6) 已有账号主动绑定：登录后从首页「登录方式」绑定
    client.post('/logout', data={})
    with app.app_context():
        application.db.session.add(application.User(
            username='binduser', email='binduser@example.com', email_verified=True,
            password_hash=application.generate_password_hash('bindpass123')))
        application.db.session.commit()
    client.post('/login', data={'username': 'binduser', 'password': 'bindpass123'})
    html = text_of(client.get('/'))
    check('首页显示「登录方式」卡片', '登录方式' in html and '绑定 Microsoft 账号</a>' in html)
    resp = _ms_begin('bind')
    check('点绑定按钮直接跳到 Microsoft 登录页',
          resp.status_code == 302 and 'login.microsoftonline.com' in resp.headers.get('Location', ''),
          resp.headers.get('Location'))
    with client.session_transaction() as sess:
        state_b = sess.get('ms_state')
    application.requests.get = lambda url, headers=None, timeout=None: _FakeMsResp(
        {'sub': 'ms-sub-bind', 'name': 'Bind Me', 'email': 'binduser@example.com'})
    resp = client.get('/auth/microsoft/callback?code=fake-code&state=' + state_b)
    check('绑定成功后跳首页并带 bind=ok',
          resp.status_code == 302 and 'bind=ok' in resp.headers.get('Location', ''),
          (resp.status_code, resp.headers.get('Location')))
    with app.app_context():
        bu = application.User.query.filter_by(username='binduser').first()
        check('已有账号绑定成功', bu is not None and bu.microsoft_oid == 'ms-sub-bind',
              bu.microsoft_oid if bu else None)
    check('绑定后首页显示已绑定 + 解绑按钮',
          'status">已绑定' in text_of(client.get('/'))
          and 'action="/unbind-microsoft"' in text_of(client.get('/')))

    # 6b) 解绑 Microsoft
    resp = client.post('/unbind-microsoft', data={})
    check('解绑后跳首页并带 bind=unbound',
          resp.status_code == 302 and 'bind=unbound' in resp.headers.get('Location', ''),
          (resp.status_code, resp.headers.get('Location')))
    with app.app_context():
        bu = application.User.query.filter_by(username='binduser').first()
        check('解绑后 microsoft_oid 清空', bu is not None and bu.microsoft_oid is None)
    check('解绑后首页重新出现绑定按钮',
          '绑定 Microsoft 账号</a>' in text_of(client.get('/')))
    client.post('/logout', data={})
    resp = client.post('/unbind-microsoft', data={})
    check('未登录不能解绑',
          resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
          resp.headers.get('Location'))

    # 7) 绑定冲突：这个 Microsoft 账号已经属于别人
    with app.app_context():
        application.db.session.add(application.User(
            username='binduser2', email='binduser2@example.com', email_verified=True,
            password_hash=application.generate_password_hash('bindpass456')))
        application.db.session.commit()
    client.post('/login', data={'username': 'binduser2', 'password': 'bindpass456'})
    application.requests.get = lambda url, headers=None, timeout=None: _FakeMsResp(
        {'sub': 'ms-sub-123', 'name': 'Taken', 'email': 'binduser2@example.com'})
    _ms_begin('bind')
    with client.session_transaction() as sess:
        state_c = sess.get('ms_state')
    resp = client.get('/auth/microsoft/callback?code=fake-code&state=' + state_c)
    check('绑定已被占用的 Microsoft 账号被拒绝',
          resp.status_code == 302 and 'bind=conflict' in resp.headers.get('Location', ''),
          resp.headers.get('Location'))
    with app.app_context():
        bu2 = application.User.query.filter_by(username='binduser2').first()
        check('冲突时不会写进绑定', bu2 is not None and bu2.microsoft_oid is None)
    application.requests.get = _fake_ms_get

    # 8) 完善账号页转去登录老账号：登录后自动把 Microsoft 身份绑上
    client.post('/logout', data={})
    with app.app_context():
        application.db.session.add(application.User(
            username='pendinguser', email='pendinguser@example.com', email_verified=True,
            password_hash=application.generate_password_hash('pendingpass123')))
        application.db.session.commit()
    application.requests.get = lambda url, headers=None, timeout=None: _FakeMsResp(
        {'sub': 'ms-sub-pending', 'name': 'Newbie', 'email': 'newbie@example.com'})
    _ms_begin('login')
    with client.session_transaction() as sess:
        state_d = sess.get('ms_state')
    resp = client.get('/auth/microsoft/callback?code=fake-code&state=' + state_d)
    check('新身份先跳到完善账号页',
          resp.status_code == 302 and '/complete-signup' in resp.headers.get('Location', ''),
          resp.headers.get('Location'))
    resp = client.post('/login', data={'username': 'pendinguser', 'password': 'pendingpass123'})
    check('已有账号登录后自动绑定待绑定的 Microsoft 身份',
          resp.status_code == 302 and 'bind=ok' in resp.headers.get('Location', ''),
          (resp.status_code, resp.headers.get('Location')))
    with app.app_context():
        pu = application.User.query.filter_by(username='pendinguser').first()
        check('待绑定身份已写入', pu is not None and pu.microsoft_oid == 'ms-sub-pending',
              pu.microsoft_oid if pu else None)
    application.requests.get = _fake_ms_get

    # 9) 被封账号也能用 Microsoft 登录，但首页显示封禁通知
    with app.app_context():
        if not application.User.query.filter_by(username='msbanned').first():
            application.db.session.add(application.User(
                username='msbanned', email='msbanned@example.com', email_verified=True,
                password_hash=application.generate_password_hash('whatever-123'),
                microsoft_oid='ms-sub-banned', banned=True))
            application.db.session.commit()
    client.post('/logout', data={})
    application.requests.get = lambda url, headers=None, timeout=None: _FakeMsResp(
        {'sub': 'ms-sub-banned', 'name': 'Banned', 'email': 'msbanned@example.com'})
    _ms_begin('login')
    with client.session_transaction() as sess:
        state_e = sess.get('ms_state')
    resp = client.get('/auth/microsoft/callback?code=fake-code&state=' + state_e)
    check('被封账号也能用 Microsoft 登录', resp.status_code == 302, resp.status_code)
    check('被封账号首页显示封禁通知', '账户已被临时限制' in text_of(client.get('/')))
    application.requests.get = _fake_ms_get

    # 10) 未启用：按钮隐藏、路由跳回登录页
    client.post('/logout', data={})
    application.MS_LOGIN_ENABLED = False
    _ms_module.MS_LOGIN_ENABLED = False
    resp = client.get('/auth/microsoft')
    check('未启用时路由跳回登录页',
          resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
          resp.headers.get('Location'))
    check('未启用时登录页没有 Microsoft 按钮',
          '使用 Microsoft Account 登录' not in text_of(client.get('/login')))
finally:
    application.requests.post = _orig_post
    application.requests.get = _orig_get
    for k, v in _MS_ORIG.items():
        setattr(application, k, v)
        setattr(_ms_module, k, v)

# ---------------------------------------------------------------- [23] 后台建第三方应用
print('\n[23] 后台「第三方应用」页面（建应用不用再进终端敲 tools/manage_oauth_client.py）')

client.post('/logout', data={})
client.post('/login', data={'username': 'boss', 'password': 'bosspass123'})

resp = client.get('/admin/oauthapps/')
oauth_admin = text_of(resp)
check('第三方应用页能打开', resp.status_code == 200, resp.status_code)
check('页面上有新建表单', '新建应用' in oauth_admin and 'name="redirect_uris"' in oauth_admin)
check('页面列出了接入地址', '/oauth/authorize' in oauth_admin and '/oauth/token' in oauth_admin)
check('权限范围可以勾选', 'name="scopes"' in oauth_admin and 'minecraft' in oauth_admin)
check('有公开客户端（PKCE）选项', 'name="public_client"' in oauth_admin)
check('后台导航里有这个入口', 'OAuth 应用管理' in text_of(client.get('/admin/')))
check('仪表盘的 OAuth 卡片指向新页面', '/admin/oauthapps' in text_of(client.get('/admin/')))

# --- 建一个保密客户端 ---
resp = client.post('/admin/oauthapps/create', data={
    'name': 'UI 建的应用',
    'redirect_uris': 'https://ui.example.com/oauth/callback\nhttps://ui.example.com/second',
    'scopes': ['profile', 'email'],
})
check('创建后跳回列表页',
      resp.status_code == 302 and '/admin/oauthapps' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))

page = text_of(client.get('/admin/oauthapps/'))
ui_match = _re.search(r'id="new-client-secret">([^<]+)<', page)
ui_secret = ui_match.group(1).strip() if ui_match else ''
check('创建成功后把 client_secret 显示出来', len(ui_secret) >= 32, len(ui_secret))
check('页面写明密钥只显示这一次', '只显示这一次' in page)

with app.app_context():
    ui_row = application.OAuthClient.query.filter_by(name='UI 建的应用').first()
    check('应用写进数据库', ui_row is not None)
    check('库里只存哈希，且能和显示的密钥对上',
          ui_row is not None and application._hash_secret(ui_secret) == ui_row.client_secret_hash)
    check('多个回调地址都存下来了',
          ui_row is not None and len(ui_row.redirect_uri_list()) == 2,
          ui_row.redirect_uri_list() if ui_row else '')
    check('权限按勾选存',
          ui_row is not None and ui_row.allowed_scopes == 'profile,email',
          ui_row.allowed_scopes if ui_row else '')
    check('保密客户端标记正确', ui_row is not None and ui_row.is_confidential)
    ui_app_id = ui_row.id if ui_row else 0

check('密钥刷新一次就没了（只回显一次）',
      'new-client-secret' not in text_of(client.get('/admin/oauthapps/')))

# --- 校验分支 ---
resp = client.post('/admin/oauthapps/create', data={
    'name': '坏地址', 'redirect_uris': 'ftp://x.example/cb', 'scopes': ['profile']})
check('非 http(s) 的回调地址被拒',
      resp.status_code == 400 and 'http:// 或 https://' in text_of(resp), resp.status_code)

resp = client.post('/admin/oauthapps/create', data={
    'name': 'UI 建的应用', 'redirect_uris': 'https://x.example/cb', 'scopes': ['profile']})
check('重名应用被拒', resp.status_code == 400 and '已经有一个叫' in text_of(resp), resp.status_code)

resp = client.post('/admin/oauthapps/create', data={
    'name': '没权限', 'redirect_uris': 'https://x.example/cb'})
check('一个权限都不勾会被拒', resp.status_code == 400, resp.status_code)

resp = client.post('/admin/oauthapps/create', data={
    'name': '没地址', 'redirect_uris': '   ', 'scopes': ['profile']})
check('没填回调地址会被拒', resp.status_code == 400, resp.status_code)

with app.app_context():
    check('校验失败不会建出半成品应用',
          application.OAuthClient.query.filter_by(name='没权限').first() is None
          and application.OAuthClient.query.filter_by(name='没地址').first() is None)

# --- 公开客户端（名字别和前面 [9] 那个 publicclient 撞车） ---
resp = client.post('/admin/oauthapps/create', data={
    'name': '后台建的桌面工具', 'redirect_uris': 'http://127.0.0.1:8080/callback',
    'scopes': ['profile'], 'public_client': '1'})
check('公开客户端能建', resp.status_code == 302,
      (resp.status_code, _re.search(r'class="wh-alert[^"]*">\s*([^<]+)<', text_of(resp))))
page = text_of(client.get('/admin/oauthapps/'))
check('公开客户端页面说明没有密钥', '没有 client_secret' in page)
with app.app_context():
    pub_row = application.OAuthClient.query.filter_by(name='后台建的桌面工具').first()
    check('公开客户端库里没有密钥哈希',
          pub_row is not None and pub_row.client_secret_hash is None)
    check('公开客户端标记正确', pub_row is not None and not pub_row.is_confidential)
    pub_app_id = pub_row.id if pub_row else 0

# --- 改回调地址 ---
client.post(f'/admin/oauthapps/{ui_app_id}/redirect', data={
    'redirect_uris': 'http://localhost:5000/callback'})
with app.app_context():
    ui_row = application.OAuthClient.query.get(ui_app_id)
    check('改回调地址生效', ui_row.redirect_uris == 'http://localhost:5000/callback',
          ui_row.redirect_uris)
    check('改回调地址不动 client_id',
          ui_row.client_id and ui_row.client_id != '', ui_row.client_id)

client.post(f'/admin/oauthapps/{ui_app_id}/redirect', data={'redirect_uris': '   '})
with app.app_context():
    ui_row = application.OAuthClient.query.get(ui_app_id)
    check('空回调地址不会把旧的冲掉',
          ui_row.redirect_uris == 'http://localhost:5000/callback', ui_row.redirect_uris)

# --- 换新密钥 ---
resp = client.post(f'/admin/oauthapps/{ui_app_id}/rotate')
check('换密钥后跳回列表', resp.status_code == 302, resp.status_code)
page = text_of(client.get('/admin/oauthapps/'))
rot_match = _re.search(r'id="new-client-secret">([^<]+)<', page)
rotated_secret = rot_match.group(1).strip() if rot_match else ''
check('换密钥会把新密钥显示出来', len(rotated_secret) >= 32, len(rotated_secret))
check('换密钥后页面说明这是新生成的', '密钥已重新生成' in page)
with app.app_context():
    ui_row = application.OAuthClient.query.get(ui_app_id)
    check('新密钥能用（哈希对得上）',
          rotated_secret and application._hash_secret(rotated_secret) == ui_row.client_secret_hash)
    check('旧密钥立刻失效',
          application._hash_secret(ui_secret) != ui_row.client_secret_hash)

# --- 新应用真的能走完整授权流程（授权页能认出它） ---
client.get(f'/admin/oauthapps/')
with app.app_context():
    ui_client_id = application.OAuthClient.query.get(ui_app_id).client_id
resp = client.get('/oauth/authorize', query_string={
    'response_type': 'code', 'client_id': ui_client_id,
    'redirect_uri': 'http://localhost:5000/callback',
    'scope': 'profile email', 'state': 'ui-state',
})
check('后台建的应用能打开授权页', resp.status_code == 200, resp.status_code)
check('授权页显示的是后台填的应用名', 'UI 建的应用' in text_of(resp))

# --- 停用 / 启用 ---
client.post(f'/admin/oauthapps/{ui_app_id}/revoke')
with app.app_context():
    check('停用后数据库里是已停用',
          application.OAuthClient.query.get(ui_app_id).revoked is True)
check('停用后授权页拒绝这个应用',
      client.get('/oauth/authorize', query_string={
          'response_type': 'code', 'client_id': ui_client_id,
          'redirect_uri': 'http://localhost:5000/callback',
          'scope': 'profile', 'state': 'ui-state'}).status_code == 400)

client.post(f'/admin/oauthapps/{ui_app_id}/restore')
with app.app_context():
    check('重新启用后数据库里恢复',
          application.OAuthClient.query.get(ui_app_id).revoked is False)

# --- 删除 ---
client.post(f'/admin/oauthapps/{pub_app_id}/delete')
with app.app_context():
    check('删除后应用没了',
          application.OAuthClient.query.get(pub_app_id) is None)

# --- 权限：普通玩家和未登录都进不来 ---
client.post('/logout', data={})
client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
resp = client.post('/admin/oauthapps/create', data={
    'name': '普通玩家偷偷建的', 'redirect_uris': 'https://evil.example/cb', 'scopes': ['profile']})
check('普通玩家建不了应用',
      resp.status_code == 302 and '/login' in resp.headers.get('Location', ''),
      (resp.status_code, resp.headers.get('Location')))
with app.app_context():
    check('普通玩家没留下任何应用',
          application.OAuthClient.query.filter_by(name='普通玩家偷偷建的').first() is None)

client.post('/logout', data={})
resp = client.post('/admin/oauthapps/create', data={
    'name': '未登录建的', 'redirect_uris': 'https://evil.example/cb', 'scopes': ['profile']})
check('未登录建不了应用', resp.status_code == 302, resp.status_code)
with app.app_context():
    check('未登录也没留下任何应用',
          application.OAuthClient.query.filter_by(name='未登录建的').first() is None)

# ---------------------------------------------------------------- [24] CDN 真实 IP
print('\n[24] CDN 真实 IP 头（CLIENT_IP_HEADER）：EdgeOne / Cloudflare 场景')

from werkzeug.test import EnvironBuilder  # noqa: E402


def _ip_after_chain(headers, hops=1, cdn=True):
    """把一次请求丢进「CDN 中间件 -> ProxyFix -> 应用」这条链路，返回应用最终看到的 IP

    和线上一致：CLIENT_IP_HEADER 配了之后，应用里的 x_for 固定按 1 跳算。
    """
    captured = {}

    def sink(environ, start_response):
        captured['addr'] = environ.get('REMOTE_ADDR')
        captured['xff'] = environ.get('HTTP_X_FORWARDED_FOR')
        return [b'']

    chain = sink
    if hops:
        chain = application.ProxyFix(chain, x_for=hops, x_proto=1, x_host=1)
    if cdn:
        chain = application._CdnClientIp(chain, 'EO-Connecting-IP')

    environ = EnvironBuilder(path='/login', headers=headers).get_environ()
    # 模拟线上：waitress 看到的上游就是本机 nginx
    environ['REMOTE_ADDR'] = '127.0.0.1'
    chain(environ, lambda *a, **k: None)
    return captured


check('CDN 头里的 IP 被当成客户端 IP',
      _ip_after_chain({'EO-Connecting-IP': '203.0.113.7'})['addr'] == '203.0.113.7')
check('头里是「真实 IP, 代理 IP」时取第一个',
      _ip_after_chain({'EO-Connecting-IP': '203.0.113.7, 10.0.0.1'})['addr'] == '203.0.113.7')
check('头里带端口也能解析',
      _ip_after_chain({'EO-Connecting-IP': '203.0.113.7:53124'})['addr'] == '203.0.113.7')
check('IPv6 方括号写法也能解析',
      _ip_after_chain({'EO-Connecting-IP': '[2001:db8::1]:443'})['addr'] == '2001:db8::1')
check('头里的值不是 IP 时不乱改',
      _ip_after_chain({'EO-Connecting-IP': 'not-an-ip'})['addr'] == '127.0.0.1')
check('没有这个头时不动 REMOTE_ADDR',
      _ip_after_chain({})['addr'] == '127.0.0.1')

# 这两条是把线上那个坑钉成回归测试：
# X-Forwarded-For 里只有 CDN 节点一个值时，数跳数这条路根本走不通。
check('XFF 只有 CDN 一个值 + hops=2：werkzeug 直接不改（线上就是 127.0.0.1）',
      _ip_after_chain({'X-Forwarded-For': '43.174.53.238'}, hops=2, cdn=False)['addr']
      == '127.0.0.1')
check('XFF 只有 CDN 一个值 + hops=1：只能拿到 CDN 节点 IP（所以别这么配）',
      _ip_after_chain({'X-Forwarded-For': '43.174.53.238'}, hops=1, cdn=False)['addr']
      == '43.174.53.238')

# ---------------------------------------------------------------- [25] CSRF 与缓存
print('\n[25] CSRF 校验失败的排查支持（no-store / 诊断日志 / 错误提示）')

import logging as _logging  # noqa: E402

_csrf_logs = []


class _CsrfLogCapture(_logging.Handler):
    def emit(self, record):
        _csrf_logs.append(record.getMessage())


app.config['WTF_CSRF_ENABLED'] = True
_csrf_handler = _CsrfLogCapture()
application.log.addHandler(_csrf_handler)
try:
    # 用一个全新的 client（空 cookie jar）：模拟"玩家第一次打开登录页"
    csrf_client = app.test_client()
    page = csrf_client.get('/login')
    login_html = text_of(page)
    cache_control = (page.headers.get('Cache-Control') or '')
    set_cookie = page.headers.get('Set-Cookie') or ''

    check('登录页带 Cache-Control: no-store（CDN 不能缓存带 token 的页面）',
          'no-store' in cache_control, cache_control)
    check('登录页种下了 session cookie', 'session=' in set_cookie, set_cookie[:80])
    check('session cookie 是 HttpOnly', 'HttpOnly' in set_cookie, set_cookie[:80])

    css = csrf_client.get('/static/css/app.css')
    check('静态文件仍然可缓存（no-store 不误伤 static）',
          'no-store' not in (css.headers.get('Cache-Control') or ''),
          css.headers.get('Cache-Control'))

    token_match = _re.search(r'name="csrf_token" value="([^"]+)"', login_html)
    check('登录表单里有 csrf_token', bool(token_match))

    # ① 完全不带 token（= 页面被缓存 / 表单没带）
    resp = csrf_client.post('/login', data={'username': 'alice', 'password': 'alicepass123'})
    check('不带 token 被拦下（400）', resp.status_code == 400, resp.status_code)
    check('错误页提示页面已过期', '页面已过期' in text_of(resp))

    # ② token 不对（= 页面是别人的/上一个会话的）
    resp = csrf_client.post('/login', data={'username': 'alice', 'password': 'alicepass123',
                                            'csrf_token': 'x' * 64})
    check('token 不对也被拦下（400）', resp.status_code == 400, resp.status_code)

    # ③ 带对 token：应该正常通过（302 去首页），不是 400
    if token_match:
        resp = csrf_client.post('/login', data={'username': 'alice', 'password': 'alicepass123',
                                                'csrf_token': token_match.group(1)})
        check('带对 token 能通过 CSRF（302 而不是 400）', resp.status_code == 302, resp.status_code)

    joined = '\n'.join(_csrf_logs)
    check('CSRF 失败会写日志（含 reason / host / cookie 情况）',
          'CSRF 校验失败' in joined, joined[-200:])
    check('日志里能看出是"没带 token"还是"session 缺失"',
          ('token' in joined.lower() or '会话' in joined), joined[-200:])

    # 反代域名和应用认定的域名对不上（Referer 同源检查会因此每次失败）时要喊出来
    application._PROXY_CONFIG_WARNED = False
    _csrf_logs.clear()
    csrf_client.get('/login', headers={'X-Forwarded-Host': 'other.example.org'})
    check('反代域名对不上会告警（就是 CSRF referrer 那个坑）',
          any('Referer' in msg for msg in _csrf_logs), _csrf_logs[-1:])

    # 曾经的坑：request.is_secure 为真就把全进程的 SESSION_COOKIE_SECURE 翻成 True。
    # CDN 回源是 http + TRUST_PROXY_HTTPS=true 时，这会让 cookie 带上 Secure，
    # http 进来的玩家每次提交都变成"CSRF session token missing"。现在只认 .env。
    secure_before = app.config['SESSION_COOKIE_SECURE']
    secure_page = app.test_client().get('/login', base_url='https://account.example.com')
    secure_after = app.config['SESSION_COOKIE_SECURE']
    check('HTTPS 请求不会偷偷把 SESSION_COOKIE_SECURE 改成 True',
          secure_after == secure_before, (secure_before, secure_after))
    check('没开 Secure 时 session cookie 不带 Secure 标记（http 用户也能登录）',
          'Secure' not in (secure_page.headers.get('Set-Cookie') or ''),
          (secure_page.headers.get('Set-Cookie') or '')[:90])

    app.config['SESSION_COOKIE_SECURE'] = True
    try:
        forced = app.test_client().get('/login', base_url='https://account.example.com')
        check('.env 里开了 Secure，cookie 才带 Secure',
              'Secure' in (forced.headers.get('Set-Cookie') or ''),
              (forced.headers.get('Set-Cookie') or '')[:90])
    finally:
        app.config['SESSION_COOKIE_SECURE'] = secure_before
finally:
    application.log.removeHandler(_csrf_handler)
    app.config['WTF_CSRF_ENABLED'] = False

# ---------------------------------------------------------------- [26] 跳转地址自检
print('\n[26] 跳转地址自检（/admin 被拼成 http://127.0.0.1 的坑）')

_redir_logs = []


class _RedirLogCapture(_logging.Handler):
    def emit(self, record):
        _redir_logs.append(record.getMessage())


_redir_handler = _RedirLogCapture()
application._LOOPBACK_REDIRECT_WARNED = False
application.log.addHandler(_redir_handler)
try:
    resp = client.get('/admin', base_url='http://127.0.0.1')
    check('/admin 缺斜杠会重定向', resp.status_code in (301, 308), resp.status_code)
    check('跳转目标是回环地址时写 error 日志（不会再让人瞎猜）',
          any('回环地址' in msg for msg in _redir_logs), _redir_logs[-1:])
    check('回环地址被自动改写成相对地址（玩家不会被带去 127.0.0.1）',
          (resp.headers.get('Location') or '').startswith('/'),
          resp.headers.get('Location'))
finally:
    application.log.removeHandler(_redir_handler)

# 域名正常的时候不能乱喊
_redir_logs.clear()
application._LOOPBACK_REDIRECT_WARNED = False
application.log.addHandler(_redir_handler)
try:
    resp = client.get('/admin', base_url='https://account.example.com')
    check('域名正常时跳转不报警',
          not any('回环地址' in msg for msg in _redir_logs), _redir_logs[-1:])
    check('域名正常时跳转目标带正确域名',
          'account.example.com' in (resp.headers.get('Location') or ''),
          resp.headers.get('Location'))
finally:
    application.log.removeHandler(_redir_handler)

# ---------------------------------------------------------------- 收尾
print('\n' + '=' * 70)
if FAILURES:
    print(f'失败 {len(FAILURES)} 项 / 共 {CHECKS[0]} 项检查')
    for name in FAILURES:
        print('  - ' + name)
    exit_code = 1
else:
    print(f'全部通过：{CHECKS[0]} 项检查')
    exit_code = 0
print('=' * 70)

# 清理临时数据库和测试日志
with app.app_context():
    application.db.session.remove()
    application.db.engine.dispose()
for _suffix in ('', '-wal', '-shm', '-journal'):
    Path(str(TEST_DB_PATH) + _suffix).unlink(missing_ok=True)
if TEST_LOG_DIR.exists():
    import shutil as _shutil
    _shutil.rmtree(TEST_LOG_DIR, ignore_errors=True)

sys.exit(exit_code)
