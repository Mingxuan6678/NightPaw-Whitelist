"""线上站点自检：网页、后台、安全头、OAuth、MC 插件接口、敏感文件

和 preflight.py 的区别：
  - preflight.py 查的是**本机 .env 配置**（部署前用）
  - 这个脚本查的是**线上站点实际行为**（部署后用，从外网打你的域名）

用法：
    python tools/prod_check.py --base https://account.example.com
    python tools/prod_check.py --base https://account.example.com --no-plugin
    python tools/prod_check.py --base https://account.example.com --key 你的PLUGIN_API_KEY

--base 必须显式填写，脚本不设默认值，避免误打自己的生产站点。

退出码：0 = 全部通过；1 = 有失败项。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

parser = argparse.ArgumentParser()
parser.add_argument('--base', required=True, help='要检查的站点根地址，例如 https://account.example.com')
parser.add_argument('--key', default='', help='PLUGIN_API_KEY，不填则从 .env 读')
parser.add_argument('--no-plugin', action='store_true', help='跳过 MC 插件接口检查')
parser.add_argument('--timeout', type=float, default=25.0)
args = parser.parse_args()

BASE = args.base.rstrip('/')
if not BASE.startswith(('https://', 'http://')):
    parser.error('--base 必须以 https:// 或 http:// 开头，例如 https://account.example.com')
KEY = args.key.strip()
if not KEY:
    env_file = ROOT / '.env'
    if env_file.exists():
        for line in env_file.read_text(encoding='utf-8', errors='replace').splitlines():
            if line.strip().startswith('PLUGIN_API_KEY='):
                KEY = line.split('=', 1)[1].split('#', 1)[0].strip()
                break

FAILS = []
WARNS = []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """禁用自动跟随，否则 /admin/ 的 302 会变成"登录页 200"，看不出权限拦截"""

    def redirect_request(self, *args, **kwargs):
        return None


def fetch(path, headers=None, follow=True):
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(BASE + path, headers=headers or {}, method='GET')
    try:
        with opener.open(req, timeout=args.timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def check(name, cond, detail=''):
    print(f'  [{"PASS" if cond else "FAIL"}] {name}' + (f'  {detail}' if not cond else ''))
    if not cond:
        FAILS.append(name)


def warn(name, cond, detail=''):
    """不致命、但建议修的项：只提示，不影响退出码"""
    print(f'  [{"PASS" if cond else "WARN"}] {name}' + (f'  {detail}' if not cond else ''))
    if not cond:
        WARNS.append(name)


print('=' * 66)
print(f'线上自检：{BASE}')
print('=' * 66)

print('\n[1] 页面能不能打开')
for path in ('/', '/login', '/register', '/forgot_password', '/find_username', '/rules'):
    status, _, _ = fetch(path)
    check(f'GET {path} → 200', status == 200, status)

print('\n[2] 后台与静态资源')
status, headers, _ = fetch('/admin/', follow=False)
check('/admin/ 未登录 → 302 跳登录页',
      status == 302 and '/login' in headers.get('location', ''), (status, headers.get('location')))
status, _, body = fetch('/static/css/app.css')
check('静态样式 200', status == 200 and len(body) > 5000, (status, len(body)))
status, _, body = fetch('/static/js/app.js')
check('静态脚本 200', status == 200 and len(body) > 2000, (status, len(body)))

print('\n[3] 安全响应头')
_, headers, _ = fetch('/login')
csp = headers.get('content-security-policy', '')
check('有 CSP 且 script-src 只允许 self', "script-src 'self'" in csp, csp[:80])
check('有 HSTS', 'strict-transport-security' in headers)
check('X-Frame-Options=DENY', headers.get('x-frame-options') == 'DENY', headers.get('x-frame-options'))
check('X-Content-Type-Options=nosniff', headers.get('x-content-type-options') == 'nosniff')
check('Permissions-Policy 存在', 'permissions-policy' in headers)
cookie = headers.get('set-cookie', '')
check('会话 Cookie 带 HttpOnly', 'HttpOnly' in cookie, cookie[:120])
check('会话 Cookie 带 Secure（HTTPS 站点才该有）', 'Secure' in cookie, cookie[:120])

print('\n[4] OAuth 发现文档')
status, _, body = fetch('/.well-known/oauth-authorization-server')
check('发现文档 200', status == 200, status)
try:
    meta = json.loads(body)
except Exception:
    meta = {}
check('issuer 是完整地址（带 https://）', meta.get('issuer') == BASE, meta.get('issuer'))
check('authorization_endpoint 正确', meta.get('authorization_endpoint') == BASE + '/oauth/authorize')
check('token_endpoint 正确', meta.get('token_endpoint') == BASE + '/oauth/token')

if args.no_plugin:
    print('\n[5] MC 插件接口（--no-plugin，已跳过）')
elif not KEY:
    print('\n[5] MC 插件接口（没找到 PLUGIN_API_KEY，跳过；可加 --key 指定）')
else:
    print('\n[5] MC 插件接口')
    status, _, _ = fetch('/api/plugin/v1/ping')
    check('不带 Key → 401', status == 401, status)
    status, _, _ = fetch('/api/plugin/v1/ping', {'Authorization': 'Bearer wrong-key-0123456789'})
    check('错 Key → 401', status == 401, status)
    status, headers, body = fetch('/api/plugin/v1/ping', {'Authorization': 'Bearer ' + KEY})
    check('带 Key → ping 成功', status == 200 and body.decode('utf-8', 'replace').startswith('OK '),
          (status, body[:60]))
    status, headers, body = fetch('/api/plugin/v1/whitelist', {'Authorization': 'Bearer ' + KEY})
    check('带 Key 拉名单 → 200', status == 200, status)
    check('名单是 text/plain', headers.get('content-type', '').startswith('text/plain'))
    text = body.decode('utf-8', 'replace')
    check('含协议头与 rev', '# FLWHITELIST 1' in text and '# rev=' in text, text[:80])
    check('响应头带 ETag', 'etag' in headers, str(headers.get('etag')))

print('\n[6] 敏感文件不能下载')
for path in ('/.env', '/app.py', '/instance/users.db', '/logs/app.log', '/requirements.txt'):
    status, _, _ = fetch(path)
    check(f'{path} → 404', status == 404, status)

print('\n[7] 反向代理与 HTTPS 一致性')
# /admin（不带尾斜杠）的 308 是 Flask 用 request.host_url 拼出来的。
# 如果 Location 是 http:// 而不是 https://，说明 Flask 那边 request.is_secure 是 False：
# 要么 .env 里没写 TRUST_PROXY_HOPS，要么 Nginx 没把 X-Forwarded-Proto 传下去。
# 后果不只是"跳转掉到明文"——按 IP 的登录锁定/发信上限也会全站共用一个桶。
status, headers, _ = fetch('/admin', follow=False)
location = headers.get('location', '')
check('/admin 的跳转是 https://（不是 http://）', location.startswith('https://'), location)

_, headers, _ = fetch('/login')
hsts = headers.get('strict-transport-security', '')
warn('HSTS 带 includeSubDomains', 'includesubdomains' in hsts.lower(), hsts)

status, headers, _ = fetch('/__prod_check_404__')
warn('404 响应也带 HSTS（Nginx 的 add_header 要加 always）',
     'strict-transport-security' in headers, f'status={status}')

doc_url = meta.get('service_documentation', '') if isinstance(meta, dict) else ''
if doc_url.startswith(BASE):
    status, _, _ = fetch(doc_url[len(BASE):])
    warn(f'OAuth 文档地址可访问（{doc_url[len(BASE):]}）', status == 200, status)

print('\n' + '=' * 66)
if WARNS:
    print(f'建议修 {len(WARNS)} 项（不影响退出码）：')
    for name in WARNS:
        print('  - ' + name)
if FAILS:
    print(f'失败 {len(FAILS)} 项：')
    for name in FAILS:
        print('  - ' + name)
    sys.exit(1)
print('线上自检全部通过')
sys.exit(0)
