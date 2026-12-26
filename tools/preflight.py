"""上线前体检：所有"会拦住玩家"的配置一次性查完

用法：
    python tools/preflight.py                                  # 只查配置
    python tools/preflight.py --public-host www.example.com     # 顺便检查域名白名单
    python tools/preflight.py --send-test me@example.com        # 真发一封测试邮件

退出码：0 = 没有 FAIL；1 = 有 FAIL（必须处理才能上线）
"""
import argparse
import os
import re
import smtplib
import sys
from email.mime.text import MIMEText
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
os.chdir(ROOT)

from dotenv import dotenv_values  # noqa: E402

RESULTS = []


def record(level, title, detail=''):
    RESULTS.append((level, title, detail))


def ok(title, detail=''):
    record('OK', title, detail)


def warn(title, detail=''):
    record('WARN', title, detail)


def fail(title, detail=''):
    record('FAIL', title, detail)


# .env 优先，但真实环境变量优先级更高（和程序里的行为一致）
ENV = {k: v for k, v in dotenv_values(ROOT / '.env').items() if v is not None}
ENV.update({k: v for k, v in os.environ.items() if k in ENV})


def get(key, default=''):
    return (ENV.get(key) or default).strip()


def get_bool(key, default=False):
    return get(key, str(default)).lower() == 'true'


parser = argparse.ArgumentParser()
parser.add_argument('--public-host', default='', help='上线后玩家访问的域名，例如 mc.example.com')
parser.add_argument('--send-test', default='', help='收件邮箱，会真发一封测试邮件')
args = parser.parse_args()

print('=' * 72)
print('上线前体检（玩家测试阶段 / 暂不接 MCSManager）')
print('=' * 72)

# ---------- 1. 基础 ----------
if (ROOT / '.env').exists():
    ok('.env 存在')
else:
    fail('.env 不存在', '复制 .env.example 并填写')

secret = get('SECRET_KEY')
if len(secret) >= 32:
    ok('SECRET_KEY 长度', f'{len(secret)} 字符')
else:
    fail('SECRET_KEY 太短', f'当前 {len(secret)} 字符，建议 ≥32；换掉会让所有人重新登录')

if get_bool('DEBUG'):
    fail('DEBUG=true', '生产环境必须 False，否则报错页会暴露源码和变量')
else:
    ok('DEBUG=False')

# ---------- 2. 人机验证（最常见的上线翻车点） ----------
if get_bool('TURNSTILE_DISABLED'):
    fail('TURNSTILE_DISABLED=true', '这等于全站没有验证码，上线前必须删掉这一行')
else:
    ok('没有开 TURNSTILE_DISABLED')

if get('TURNSTILE_SITE_KEY') and get('TURNSTILE_SECRET_KEY'):
    ok('Turnstile 密钥已配置')
else:
    fail('Turnstile 密钥缺失', 'TURNSTILE_SITE_KEY / TURNSTILE_SECRET_KEY 都要配')

hosts = [h.strip().lower() for h in get('TURNSTILE_HOSTNAMES').split(',') if h.strip()]
if not hosts:
    warn('TURNSTILE_HOSTNAMES 为空', '所有域名的验证都会通过（不校验来源域名）')
else:
    placeholders = [h for h in hosts if h in ('your-domain.com', 'example.com', 'example.org')]
    if placeholders:
        fail('域名白名单里还有占位符', f'{placeholders} —— 上线前换成真实域名，否则玩家登录会提示"域名不在白名单"')
    if args.public_host:
        if args.public_host.lower() in hosts:
            ok('域名白名单包含上线域名', args.public_host)
        else:
            fail('域名白名单缺少上线域名', f'请把 {args.public_host} 加进 TURNSTILE_HOSTNAMES')
    elif not placeholders:
        ok('域名白名单没有占位符', ','.join(hosts))
    else:
        # 有占位符，上面已经 FAIL 过
        pass

# ---------- 3. 反向代理 / Cookie ----------
hops = get('TRUST_PROXY_HOPS', '0')
if hops.isdigit() and int(hops) >= 1:
    ok('TRUST_PROXY_HOPS', f'{hops}（Cloudflare / Nginx 后面必须 ≥1）')
else:
    warn('TRUST_PROXY_HOPS=0',
         '如果前面有 Cloudflare 或 Nginx，所有玩家会共用一个 IP：'
         '发信限流会互相拖累、登录锁定会串号、日志里也全是代理 IP')

if get_bool('TRUST_PROXY_HTTPS'):
    if hops.isdigit() and int(hops) >= 1:
        ok('TRUST_PROXY_HTTPS=true（上游不传 X-Forwarded-Proto 时按 https 兜底）',
           '能改反代的话更推荐补 proxy_set_header X-Forwarded-Proto $scheme;，然后关掉这个')
    else:
        warn('TRUST_PROXY_HTTPS=true 但 TRUST_PROXY_HOPS=0', '这个兜底只在反代模式（hops≥1）下生效')

if get_bool('SESSION_COOKIE_SECURE'):
    ok('SESSION_COOKIE_SECURE=True（走 HTTPS 时正确）',
       '注意：如果你用 http://IP:端口 直连测试，会登录不上，必须走 HTTPS 域名')
else:
    warn('SESSION_COOKIE_SECURE=False', '全站 HTTPS 后建议打开')

# ---------- 4. 邮件（不修好玩家注册不了） ----------
smtp_fields = {
    'SMTP_SERVER': get('SMTP_SERVER'),
    'SMTP_PORT': get('SMTP_PORT'),
    'SMTP_USERNAME': get('SMTP_USERNAME'),
    'SMTP_PASSWORD': get('SMTP_PASSWORD'),
    'FROM_EMAIL': get('FROM_EMAIL'),
}
missing = [k for k, v in smtp_fields.items() if not v or v.startswith('your_')]
if missing:
    fail('邮件配置不完整', f'缺少或不合法: {", ".join(missing)}')
else:
    ok('邮件配置完整', f'{smtp_fields["SMTP_SERVER"]}:{smtp_fields["SMTP_PORT"]} / {smtp_fields["FROM_EMAIL"]}')

# ---------- 5. 管理员 ----------
admin_pwd = get('ADMIN_PASSWORD')
if admin_pwd:
    if len(admin_pwd) >= 12:
        ok('管理员密码已设置', f'{len(admin_pwd)} 字符')
    else:
        warn('管理员密码偏短', f'{len(admin_pwd)} 字符，建议 ≥12 且不要和其他站复用')
else:
    warn('没有配置 ADMIN_PASSWORD', '后台不会创建管理员；如果你要进 /admin 管理，请配置')

if get_bool('ENABLE_ADMIN'):
    ok('管理后台已启用', '/admin（需要管理员账号登录）')
else:
    warn('管理后台未启用', 'ENABLE_ADMIN 不是 true，/admin 将不可访问')

# ---------- 6. 白名单怎么下发到 MC 服务器 ----------
_plugin_key = get('PLUGIN_API_KEY')
_plugin_mode = (get('WHITELIST_MODE').lower() or ('plugin' if _plugin_key else 'mcsm'))

if _plugin_mode == 'plugin':
    # 新做法：MC 服务端插件自己来拉名单，网站不再需要 MCSManager
    if not _plugin_key:
        fail('白名单模式是 plugin，但没配 PLUGIN_API_KEY',
             '插件会拉不到名单，玩家会全部被挡在门外；要么补上 Key，要么把 WHITELIST_MODE 改成 mcsm')
    elif len(_plugin_key) < 16:
        fail('PLUGIN_API_KEY 太短', f'当前 {len(_plugin_key)} 位，程序会当作没配（至少 16 位，建议 ≥32）')
    else:
        ok('白名单模式 = plugin', f'MC 插件自己来拉名单，Key 长度 {len(_plugin_key)}')
    if get_bool('OUT_SERVER'):
        ok('OUT_SERVER=True 在插件模式下已不起作用', '可以顺手改成 False，免得看日志时误会')
elif get_bool('OUT_SERVER'):
    warn('OUT_SERVER=True（当前是开发模式）',
         '绑定 MC ID 会写数据库但不会真的同步到服务器：玩家会看到"绑定成功"但进不了服。'
         '测试阶段可以接受，但要提前告诉玩家；接 MCSManager 后记得改成 False')
else:
    if get('MCSMANAGER_API_KEY') and not get('MCSMANAGER_API_KEY').startswith('your_'):
        ok('OUT_SERVER=False 且 MCSManager 已配置')
    else:
        fail('OUT_SERVER=False 但 MCSManager 没配好',
             '这样玩家绑定会一直失败（下发不出去），要么先设 OUT_SERVER=True 做网站测试')

# ---------- 7. 数据与日志 ----------
db = ROOT / 'instance' / 'users.db'
if db.exists():
    ok('数据库文件存在', f'{db.stat().st_size / 1024:.0f} KB')
else:
    warn('数据库还没创建', '首次启动会自动建；建议先启动一次再备份')

log_dir = Path(get('LOG_DIR', str(ROOT / 'logs')))
try:
    log_dir.mkdir(parents=True, exist_ok=True)
    probe = log_dir / '.write_test'
    probe.write_text('ok', encoding='utf-8')
    probe.unlink()
    ok('日志目录可写', str(log_dir))
except Exception as exc:
    fail('日志目录不可写', f'{log_dir}: {exc}')

log_files = sorted(log_dir.glob('app.log*')) if log_dir.exists() else []
if log_files:
    ok('日志文件已生成', f'{len(log_files)} 个')
else:
    warn('还没有日志文件', '启动一次程序后会出现')

# ---------- 8. 不应提交/上传的东西 ----------
gi = (ROOT / '.gitignore').read_text(encoding='utf-8') if (ROOT / '.gitignore').exists() else ''
gi_missing = [p for p in ('.env', 'instance/', 'logs/') if p not in gi]
if gi_missing:
    warn('.gitignore 可能漏了', f'缺少 {gi_missing}')
else:
    ok('.gitignore 覆盖了 .env / instance / logs')

junk = ROOT / 'junk'
if junk.exists():
    suspicious = []
    for f in junk.glob('*.py'):
        text = f.read_text(encoding='utf-8', errors='ignore')
        if re.search(r'(SMTP_PASSWORD|SECRET_KEY|API_KEY)\s*=\s*[\'"][^\'"]+[\'"]', text):
            suspicious.append(f.name)
    if suspicious:
        warn('junk/ 里有硬编码凭据', f'{suspicious} —— 别上传到服务器，或直接删掉 junk/')
    else:
        ok('junk/ 里没发现硬编码凭据', '（如果不影响使用，建议整体删掉）')

# ---------- 9. 运行环境 ----------
if sys.version_info >= (3, 9):
    ok('Python 版本', sys.version.split()[0])
else:
    fail('Python 版本过低', sys.version.split()[0])
try:
    import waitress  # noqa: F401
    ok('waitress 已安装', '可以用它启动，别用 python app.py 直接对外')
except ImportError:
    warn('没装 waitress', 'python -m pip install waitress')

# ---------- 10. .env 值里混进中文（行尾注释被当成值） ----------
non_ascii = sorted(k for k, v in ENV.items() if v and not v.isascii())
if non_ascii:
    fail('这些配置项的值里有非 ASCII 字符', f'{non_ascii} —— 多半是把注释写在了同一行，把它挪到单独一行')
else:
    ok('所有配置值都是纯 ASCII')

# ---------- 11. 可选：真发一封测试邮件 ----------
if args.send_test:
    try:
        # 直接调用程序自己的发信函数，这样测的是真实代码路径（端口/加密方式都和线上一致）
        import npwl.app as application
        sent = application.send_mail(
            args.send_test,
            '落叶飘零白名单系统 · 上线测试',
            '这是一封上线测试邮件。\n\n如果你收到它，说明验证码邮件也能正常发出。',
        )
        if sent:
            ok('测试邮件已发送（走的是程序真实的发信代码）', args.send_test)
        else:
            fail('测试邮件发送失败', '具体原因看上一行 / logs/app.log 里的"邮件发送失败"')
    except Exception as exc:
        fail('测试邮件发送失败', str(exc))

# ---------- 汇总 ----------
print()
for level, title, detail in RESULTS:
    tag = {'OK': '[OK  ]', 'WARN': '[WARN]', 'FAIL': '[FAIL]'}[level]
    print(f'{tag} {title}' + (f'  —— {detail}' if detail else ''))

counts = {lv: sum(1 for r in RESULTS if r[0] == lv) for lv in ('OK', 'WARN', 'FAIL')}
print()
print('=' * 72)
print(f'通过 {counts["OK"]} 项 / 警告 {counts["WARN"]} 项 / 必须处理 {counts["FAIL"]} 项')
print('=' * 72)

if counts['FAIL']:
    print('\n结论：还不能上线，先把 [FAIL] 处理掉。')
    sys.exit(1)
if counts['WARN']:
    print('\n结论：可以上线做测试，但建议看一下上面的 [WARN]。')
else:
    print('\n结论：配置看起来没问题，可以上线。')
