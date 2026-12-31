# 全新服务器部署流程（宝塔版，从裸机到能登录）

> 适用：干净的 Linux 服务器 + 已装好的宝塔面板（7.x / 8.x 均可）。
> Nginx、HTTPS、反向代理在面板里点，必要时再改配置段。文中 `account.example.com` 换成你的域名，
> `/www/wwwroot/whitelist-app` 换成你的项目目录。
>
> 本文按 2026-12-14 的代码核对（2026-12-26 更新文档）。旧教程里的
> `1234` 端口、`app:app`、`OUT_SERVER=True`、`OAUTH_ISSUER=裸域名` 都已经过时，别照抄。

---

## 0. 开工前确认

1. **域名已解析**到这台服务器（面板「网站 → 添加站点」时会校验）。
2. **面板里已装 Nginx**（1.22+ 就够）。
3. **Python ≥ 3.10**。先查 `python3 --version`：
   - 低于 3.10：面板「软件商店 → Python 项目管理器 → 设置 → 安装版本」装 3.11，或换 Ubuntu 22.04/24.04。
4. **Cloudflare Turnstile**：准备站点的**真** Site Key / Secret Key，并在 widget 的域名列表里加上
   `account.example.com`。没配或配了 `1x…AA` 测试密钥，线上不是“验证码松一点”，而是 **fail-closed 或直接跳过校验**。
5. **如果前面还套 CDN（EdgeOne / Cloudflare）**：确认 CDN 回源时传的是哪个真实 IP 头，
   并先准备“源站只允许 CDN 回源”的防火墙或回源鉴权。别等上线后再补（见第 7 节）。
6. 要接替旧站就先准备旧服务器的 `instance/users.db`（见第 9 节）。

---

## 1. 建目录结构（代码和站点根分开）

宝塔默认站点根是 `/www/wwwroot/<域名>`，**别把代码放里面**——分开更安全：

```bash
mkdir -p /www/wwwroot/whitelist-app      # 代码在这
mkdir -p /www/wwwroot/account.example.com   # 站点根，保持空着
```

## 2. 上传代码

面板「文件」→ 进 `/www/wwwroot/whitelist-app` → 上传 `whitelist-部署包-<时间戳>.zip` → 右键「解压」。
解压出来有 `web/` 和 `部署说明.txt`：

```bash
cd /www/wwwroot/whitelist-app
cp -r web/. .
rm -rf web 部署说明.txt

# ⚠️ 包里的 .env 是开发机的本地配置，带着真实本地密钥/调试开关/测试 Turnstile Key。
# 新服务器请从模板重新填，不要把包里的 .env 直接上线：
rm -f .env
cp .env.example .env
chmod 600 .env

ls          # 应看到 app.py、wsgi.py、src、docs、tools、tests、locales、.env
```

> 如果是**升级旧站**：先备份服务器自己的 `.env` 和 `instance/`，解压后**不要动服务器上的 `.env` 和数据库**，
> 只把代码覆盖过去；逐项对照 `.env.example` 看有没有新配置项。整份覆盖 `.env` 会换掉 `SECRET_KEY`，
> 所有人都会掉登录；更糟的是把 `OUT_SERVER=True` 等本地调试开关带上线。
>
> 文件属主用 root 或统一 `www:www`，二选一别混用。用 root 跑的话 `.env` 仍要 `chmod 600`。

## 3. 装依赖（面板终端里跑）

```bash
cd /www/wwwroot/whitelist-app
python3 -m venv .venv
.venv/bin/python -m pip install -U pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -c "import flask, waitress, flask_admin; print('ok')"
```

> `pip install` 卡住时，在面板「软件商店 → 设置 → 镜像源」换阿里云/腾讯云。虚拟环境必须在项目根目录的 `.venv`，
> Supervisor / systemd 里的解释器路径要和它对上。

## 4. 改 `.env`（这一步最容易漏）

面板「文件」里双击 `.env` 直接编辑（或 `nano .env`）。**至少逐项确认下面这些**：

| 项 | 怎么填 |
|---|---|
| `SECRET_KEY` | 换新：`python3 -c "import secrets;print(secrets.token_hex(32))"` |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` / `ADMIN_EMAIL` | 管理员凭据；用户名默认 `Layson`（3–20 位字母/数字/下划线，OOBE 可自定）。**每次启动都会把该账号的密码/邮箱/角色同步成这里写的值** |
| `DATABASE_URL` | 保持 `sqlite:///users.db`（落在 `instance/users.db`） |
| `DEBUG` | `False` |
| `OUT_SERVER` | **生产必须 `False`**（MCSManager 严格模式；插件模式虽然不用它，也统一填 `False`，别带开发机的 `True` 上线） |
| `ENABLE_ADMIN` | `True`（要留后台；不配会跟随 `OUT_SERVER`，生产把它关掉结果后台没了） |
| `TRUST_PROXY_HOPS` | **`1`**。直连只有宝塔这一层 Nginx；Nginx 的 WAF 模块不算额外一跳。本地开发才留空 |
| `SESSION_COOKIE_SECURE` | 等 HTTPS 和「强制 HTTPS」都验证通过后再设 `True`。程序**不会**按请求自动打开它 |
| `TRUST_PROXY_HTTPS` | **先别开**。优先把 `X-Forwarded-Proto` 传对；只有反代改不了、且 Host 和 80 → 443 都已正确时才用。开它不能治 `Host=127.0.0.1` 导致的 CSRF 失败 |
| `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY` | Cloudflare 后台给的**真密钥**，不是 `1x…AA` 测试密钥 |
| `TURNSTILE_HOSTNAMES` | **只写真实域名**：`account.example.com`（多个用英文逗号）。去掉 `localhost`、`127.0.0.1`、`your-domain.com` 和 `www` 之外的臆测域名 |
| `TURNSTILE_DISABLED` | 不要出现，或者明确 `False` |
| `OAUTH_ISSUER` | **带协议头的完整地址**：`https://account.example.com`（裸域名会被自动补 `https://` 并警告，但别依赖） |
| `MS_CLIENT_ID` / `MS_CLIENT_SECRET` | 要用 Microsoft 登录就填齐。Azure 的回调 URI 必须是 `https://account.example.com/auth/microsoft/callback`；不配就留空 |
| `SESSION_IDLE_MINUTES` / `SESSION_MAX_AGE_HOURS` | 可不填，默认闲置 30 分钟、登录后最长 7 天 |
| `PLUGIN_API_KEY` | 用插件必填，`secrets.token_urlsafe(32)` 生成；只放进网站 `.env` 和 MC 插件 `config.yml` |
| `WHITELIST_MODE` | 用插件填 `plugin`；还在用 MCSManager 发命令填 `mcsm`。填了 `PLUGIN_API_KEY` 且不写这一项时默认就是 `plugin` |
| SMTP 五项 | 服务商给的**授权码**。模板以 163 为例，端口必须是 `465`（163 不支持 587） |
| `CLIENT_IP_HEADER` | 仅在套 CDN 且确认了回源头时填：EdgeOne 常见 `EO-Connecting-IP`，Cloudflare 是 `CF-Connecting-IP`。见第 6.3 节 |

> 本机开发配置和服务器 `.env` 不是一回事。部署包里的 `.env` 只用于保留当前本地设置，
> **升级时不要整份覆盖服务器配置**。`logs/`、`instance/` 同样不打包，也不该从包里覆盖。

> **可选：使用 OOBE 首次安装向导。** 如果 `/www/wwwroot/whitelist-app` 根目录还没有 `.env`，
> 可以先不复制模板、直接启动应用：浏览器打开首页或 `/oobe` 会先进入必读的开源许可，勾选确认后才能输入控制台打印的 `OOBE-Token`。
> 完整流程是「站点品牌（名称/英文名/标语/Logo/语言）→ 站点与管理员 → 发件邮箱 → 登录验证 → MC 服务器接入 → 确认」。
> MC 服务器接入可选择 **NPWLWhitelist 插件**（完成页会显示一次 `PLUGIN TOKEN`）或 **MCSManager 下发**（填写
> API 地址、实例 UUID、Daemon ID、API Key）。向导生成 `.env`（含随机密钥、`ENABLE_ADMIN=True` 和自定义的
> `ADMIN_USERNAME`），**不会覆盖已有 `.env`**。用 `start.ps1` / `start.sh` 启动时，完成写入后会自动重启服务；
> 其它启动方式请回到终端/面板手动重启。OOBE Token 是安装口令，不要把未初始化的端口直接暴露公网，
> 建议用 SSH 隧道或先通过防火墙限制来源。向导在公网站点会强制要求真实 Turnstile 密钥，只有 localhost 才能跳过。

改完自检：

```bash
.venv/bin/python tools/preflight.py
```

## 5. 先手动起一次

面板「终端」：

```bash
cd /www/wwwroot/whitelist-app
.venv/bin/python -m waitress --listen=127.0.0.1:9178 wsgi:application
```

**只能监听 `127.0.0.1`**。生产统一用 `wsgi:application`（`app:app` 虽然还能用，但已经不再推荐）。
首次启动会自动建 `instance/users.db`、建表，并按 `ADMIN_PASSWORD` 创建/同步管理员。

确认启动摘要这几项：

```text
启动完成 | 落叶飘零开门营业 | 白名单模式=plugin OUT_SERVER=False ENABLE_ADMIN=True
TURNSTILE=configured DEBUG=False TRUST_PROXY_HOPS=1 IP来源=直连 HTTPS兜底=关
配置=/www/wwwroot/whitelist-app/.env 日志=/www/wwwroot/whitelist-app/logs/app.log
```

- `配置=` 必须指向服务器上真实生效的 `.env`；显示「没有 .env」说明读的不是那份。
- `IP来源=` 在套 CDN 后应显示 `… 头`；`TURNSTILE=configured` 才算配好，`MISSING` 表示登录/注册会被直接拒。
- 套 CDN 后还应看到 `IP来源=EO-Connecting-IP 头` 这种字样（没有就查回源头是否到达）。

本机验一下：

```bash
curl -sI http://127.0.0.1:9178/login | head -3     # 200 OK
```

`Ctrl+C` 停掉，接着进面板操作。

## 6. 面板里建站点 + 反向代理

### 6.1 添加站点

网站 → 添加站点：域名 `account.example.com`；PHP 版本选**纯静态**；根目录默认
`/www/wwwroot/account.example.com`（空目录）。

### 6.2 反向代理

网站 → 设置 → 反向代理 → 添加反向代理：

- 代理名称：`whitelist`
- 目标 URL：`http://127.0.0.1:9178`
- 发送域名（Host）：`$host`（不要留 `127.0.0.1`）
- 缓存：关

提交后点这条反代的「配置文件」，确认最终生效的部分是：

```nginx
proxy_set_header Host              $host;        # 关键，不能是 127.0.0.1
proxy_set_header X-Forwarded-Host  $host;
proxy_set_header X-Real-IP         $remote_addr;
proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;      # 没有它，Flask 会以为自己在 http
```

这段头要和 `.env` 的 `TRUST_PROXY_HOPS=1` 配套：

- `Host $host` 决定 Flask 眼里的站点域名；
- `X-Forwarded-Host` / `X-Forwarded-Proto` 在 `TRUST_PROXY_HOPS=1` 时被 `ProxyFix` 信任，用来还原公开域名和 HTTPS；
- `X-Forwarded-For` 让按 IP 的发码额度、登录锁定和审计日志落到真实玩家 IP。

**报 `The referrer does not match the host.` / 每次提交都 CSRF 校验失败？**
多半是 Host 仍为 `127.0.0.1`，Flask-WTF 在 HTTPS 下比对 Referer 和 Host 对不上。
修反代头并重启应用，不要靠删 `TRUST_PROXY_HTTPS` 掩盖。排查表见 [README 的 CSRF 一节](../README.md#一直报csrf-校验失败怎么查)。

**`/admin` 跳到 `http://127.0.0.1/admin`？** 同一个根因。新版会把回环地址改写为相对地址并打 ERROR 日志，
但那是止损；根因仍是 Host 头。

> 宝塔版本不同，真正生效的可能是「Python 项目」生成的另一段反代。直接改的片段不一定是正在用的：
>
> ```bash
> nginx -T 2>/dev/null | grep -n "server_name account.example.com"
> grep -i "conflicting server name" /www/wwwlogs/nginx_error.log
> grep -rn "9178" /www/server/panel/vhost/nginx/
> ```
>
> 有 `conflicting server name` 就是两块 vhost 抢同一个域名，先去重。

### 6.3 套了 CDN（EdgeOne / Cloudflare）

CDN 回源时 XFF 经常**只有 CDN 节点 IP**，真实客户端 IP 在专属头里：

| 链路 | 正确做法 |
|---|---|
| 客户端 → EdgeOne / Cloudflare → Nginx（源站只允许 CDN 访问） | `.env` 设 `CLIENT_IP_HEADER=EO-Connecting-IP`（或 `CF-Connecting-IP`）；它直接读该头，不再按 XFF 数跳 |
| 反代里想用 Nginx 自己还原 | 用 `realip` 模块 + `set_real_ip_from` 只信任 CDN 回源段 + `real_ip_header` |

**不要**把 `TRUST_PROXY_HOPS=2` 当万能解：只有一个 XFF 值时 Werkzeug 会直接忽略，`1` 只会拿到 CDN 节点 IP。
`CLIENT_IP_HEADER` 的写入发生在 `ProxyFix` 之前，启动日志会显示 `IP来源=… 头`，同时仍要保留 `TRUST_PROXY_HOPS=1`
来判断域名和协议。

**硬前提：源站不能被绕过 CDN 直接访问。** 否则任何人自己发一个 `EO-Connecting-IP: 1.2.3.4` 就能冒充别人的 IP，
既能绕过按 IP 的限流，也能把别人的账号锁死。收尾动作二选一：

- 防火墙/安全组只放行 CDN 回源 IP 段访问 443（推荐）；
- 或开 EdgeOne「回源鉴权」：自定义头 + Nginx 校验，校验不过就 403。

**协议头**：CDN 终止 HTTPS、回源那一段走 HTTP 时，Nginx 眼里 `$scheme` 是 `http`，原样传给 Flask 会让它以为站点是 HTTP。
两种正确做法：

1. 源站也启用 HTTPS（最干净）；
2. 源站只允许 CDN 回源，并在反代里明确声明 `proxy_set_header X-Forwarded-Proto https;`（不要写 `$scheme`）。

改完用下面的 `curl -I` 确认 `Location` 是 `https://` 再继续。**不要为了绕开 CSRF 失败去开 `TRUST_PROXY_HTTPS=true`。**

### 6.4 SSL / HTTPS

- 网站 → 设置 → SSL：Let's Encrypt 勾域名申请（需要 80 可访问；域名挂 CDN 就用 DNS 验证）。
- 成功后在同一个页面打开 **「强制 HTTPS」**，确认 `http://account.example.com/` 会 301 到 `https://`。
- HSTS 可以交给 Nginx，并一定加 `always`，否则 404/401 会漏掉：

  ```nginx
  add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
  ```

  只有你能确认所有子域都全站 HTTPS 才用 `includeSubDomains`；否则去掉它。

**顺序很重要**：先确认 HTTPS 和 80 → 443 都正常，再把 `.env` 的 `SESSION_COOKIE_SECURE` 改 `True` 并重启。
反过来做（站点还能用 http，Cookie 却被标记 Secure）会让 http 用户登录不上、反复报 `CSRF session token missing`。

---

## 7. 防火墙 / 安全组

- 面板「安全」放行：`22`、`80`、`443`、`8888`（面板自己，最好改端口 + IP 白名单）。
- 云厂商安全组同样只开这些。
- **绝对不要放 `9178`**：应用监听的是明文 HTTP，暴露出去等于绕过 HTTPS 和反向代理。
- **套 CDN 时**：443 只给 CDN 回源 IP 段；绑定了 `CLIENT_IP_HEADER` 却没有做这一步，等于把真实 IP 的信任权送给所有人。

自己电脑上验应用端口应连不上：

```powershell
curl.exe -m 5 http://服务器IP:9178/
```

## 8. 让进程一直活着（Supervisor / systemd）

面板「软件商店 → Supervisor 管理器」→ 添加守护进程：

| 字段 | 填 |
|---|---|
| 名称 | `whitelist` |
| 运行目录 | `/www/wwwroot/whitelist-app` |
| 启动命令 | `/www/wwwroot/whitelist-app/.venv/bin/python -m waitress --listen=127.0.0.1:9178 wsgi:application` |
| 进程数量 | **1** |
| 启动用户 | root（或统一 www） |

**只能开 1 个进程，多线程可以**：发码冷却、登录失败锁定、Turnstile 一次性 token、插件限流状态都记在进程内存里。
`waitress` 默认多线程，够用；别用 `gunicorn -w 2` 或多个 waitress 实例。

启动后状态应为 running。要看应用自己的日志去 `logs/app.log`；Supervisor 的日志只有 stdout/stderr。
需要开机自启就用面板的守护设置，或写 systemd 并 `systemctl enable --now whitelist`（完整示例见 [README](../README.md#用-wsgi-服务器启动生产就这么起)）。

## 9. 接替旧站：迁数据

**停掉旧站进程后再拷**，避免拷到写一半的 SQLite：

```bash
# 旧服务器
tar czf /tmp/migrate.tgz -C /www/wwwroot/whitelist-app instance/users.db

# 新服务器
scp 旧机:/tmp/migrate.tgz /tmp/
cd /www/wwwroot/whitelist-app
tar xzf /tmp/migrate.tgz
```

- 新机的 `SECRET_KEY` 换了不要紧：所有人掉登录重新登一次，密码不变。
- `instance/users.db` 覆盖后第一次启动会自动补列、补索引；**不要覆盖新机的 `.env`**。
- 域名变了要同步改 `.env` 的 `OAUTH_ISSUER`、`MS_REDIRECT_URI`（如果显式配了）、Azure 的回调 URI 和 Turnstile 域名白名单。
- 已有第三方 OAuth 应用不用重建：在后台「第三方应用」里改回调地址即可，`client_id` 不变，密钥也不用重发。
- MC 插件那边改 `config.yml` 的 `site.url` 和 `site.api-key`（键名以插件实际模板为准）。

## 10. 验收（逐条打勾）

```bash
# 1) 站点通、跳转是 https，不是 127.0.0.1 也不是 http
curl -sI https://account.example.com/login | head -3
curl -sI https://account.example.com/admin | grep -i location   # 期望 https://account.example.com/admin/

# 2) 安全头 / HSTS（404 也要有）
curl -sI https://account.example.com/ | grep -i -E 'strict-transport|content-security|x-frame'
curl -sI https://account.example.com/nope | grep -i strict-transport

# 3) 日志里是真实客户端 IP，不是 127.0.0.1 / CDN 节点 IP
grep AUDIT /www/wwwroot/whitelist-app/logs/app.log | tail -3
grep 'CSRF 校验失败' /www/wwwroot/whitelist-app/logs/app.log | tail -3   # 正常应为空

# 4) 线上自检
.venv/bin/python tools/prod_check.py --base https://account.example.com
```

浏览器真人流程：

1. 注册 → **收到验证码邮件**；收不到看日志里的 SMTP 报错或服务商限额。
2. Turnstile 能过；过不去先查用的是不是真密钥、域名是否在 widget 和 `TURNSTILE_HOSTNAMES` 里。
3. 登录、个人中心、绑定 MC ID 正常；控制台没有 CSRF 失败。
4. `/admin` 用管理员凭据进得去（账号是 `ADMIN_USERNAME`，默认 `Layson`；密码是 `ADMIN_PASSWORD`），仪表盘有数；
   「第三方应用」能打开，普通玩家进不了后台。
5. 忘记密码能收信、能重置。
6. 用插件接入后，后台「插件在线」能看到心跳；MC 里 `/fl status` 正常。

插件侧：`config.yml` 里改 `site.url`、`site.api-key`，别写成 `base-url`/`plugin-key`（那是旧文档里的错名）。
OAuth 第三方若登记的是旧域名，去后台「第三方应用」改回调地址，或 `tools/manage_oauth_client.py set-redirect`。

## 11. 宝塔特有的坑

| 现象 | 原因 | 处理 |
|---|---|---|
| 访问站点 403（页面 1322 字节「被拦」提示） | 宝塔「免费防火墙」/ WAF 拦了 | 网站 → 设置 → 防火墙，或给 `/api/plugin/`、`/oauth/` 加白 |
| 插件拉名单 403，浏览器正常 | WAF 拦了带 `Authorization: Bearer` 的请求 | 给插件 API 加白，或临时关 WAF 验证 |
| 上传 zip 后解压乱码/失败 | 中文文件名 + 编码 | 用面板解压，或 `unzip -O UTF-8` |
| 502 Bad Gateway | waitress 没起，或不是 `127.0.0.1:9178` | 查 Supervisor 状态、`curl 127.0.0.1:9178/login`、Nginx error log |
| 申请 SSL 失败 | 域名没解析到这台机 / 80 被占 / 套了 CDN | 先 `curl` 验解析；挂 CDN 用 DNS 验证 |
| 每次提交都 CSRF 校验失败，reason 是 `referrer does not match the host` | Host 被写成 `127.0.0.1`，或没开 `TRUST_PROXY_HOPS=1` 且反代传了错误的 XFH | 改 `Host $host` + `X-Forwarded-Host $host`，设 `TRUST_PROXY_HOPS=1`，重启；先别删安全校验 |
| CSRF 日志里 `带 session cookie=False` | http 访问但 Cookie 是 Secure；或 Host 不对导致 Cookie 种错域 | 先确认 80 → 443 的 301 和 `Host $host`，再决定是否开 `SESSION_COOKIE_SECURE` |
| `/admin` 跳 `http://127.0.0.1/admin` | Host / 代理头 / 协议不对 | 同上；新版虽会改为相对地址并打 ERROR，根因仍需修 |
| 日志 `ip=127.0.0.1` | `TRUST_PROXY_HOPS` 没设、没重启，或真正在用的反代没传 XFF | 填 `1` 重启；用 `nginx -T` 找实际生效的 vhost，不是只看你贴的那份 |
| 日志 `ip=` 是 `43.x` / `104.x` 这类 CDN 节点 IP | XFF 只有节点地址 | 设 `CLIENT_IP_HEADER`（确认回源头后），并封住绕过 CDN 的回源；不是把 hops 改成 2 |
| 日志提示 `配了 CLIENT_IP_HEADER，但这次请求里没有这个头` | CDN 没传，或被 Nginx `proxy_set_header` 覆盖 | 查 CDN 回源请求头与生效的 Nginx 配置；别在没确认头名时凭记忆填 |
| 日志提示「上游没传 X-Forwarded-Proto」，跳转/邮件链接是 `http://` | 反代缺协议头，或 CDN → 源是 HTTP 却传了 `$scheme` | 补 `proxy_set_header X-Forwarded-Proto`；CDN 回源是 HTTP 时按第 6.3 节显式传 `https` |
| 错误日志 `反代说域名是 '…'，但应用认为自己是 '…'` | `X-Forwarded-Host` 与 `Host` 不一致 | 统一成公开域名，`Host $host`、`X-Forwarded-Host $host` |
| 人机验证报 `Cannot determine Turnstile's embedded location` + `/cdn-cgi/challenge-platform/` 404 | CF widget 开了 Pre-clearance，但站点没走 CF 橙云代理 | 关掉该开关；它只在橙云下有效 |
| 开启 `SESSION_COOKIE_SECURE=True` 后在 http 下登录不了 | 浏览器不会把 Secure Cookie 发给 http | 先把 80 301 到 443，再开；用 https 访问。不要靠关 Secure 长期绕过 |
| 后台 `ENABLE_ADMIN` 无端变成关闭 | 没显式配置，跟随了 `OUT_SERVER=False` | 显式写 `ENABLE_ADMIN=True` |
| 面板自己暴露 | 8888 公网可达 | 改端口 + IP 白名单 / BasicAuth |
| 磁盘悄悄满 | 宝塔自己的日志 + 应用 logs | 应用按天保留 14 天；面板里清 Nginx 日志，检查备份保留策略 |

## 12. 备份（第一天就配）

至少备份 `instance/users.db` 和 `.env`。SQLite 正在被写入时**不要直接 tar 数据库**，
用 SQLite 的在线备份命令（或在短暂停服后复制）：

```bash
D=/www/wwwroot/whitelist-app; B=/www/backup/whitelist
mkdir -p "$B"
STAMP=$(date +%F_%H%M)
sqlite3 "$D/instance/users.db" ".backup '$B/users_$STAMP.db'"
tar czf "$B/env_$STAMP.tgz" -C "$D" .env
find "$B" -type f \( -name 'users_*.db' -o -name 'env_*.tgz' \) -mtime +30 -delete
```

- 用宝塔「计划任务」每天跑上面的命令；定时任务里写绝对路径。
- `.env` 含 `SECRET_KEY`、SMTP 授权码、OAuth/Microsoft 密钥，`/www/backup` 不要公网可读，备份文件权限设 `600`。
- 定期拿一份备份恢复出来验证（只验证，不要覆盖线上），否则“有没有备份”和“能不能恢复”是两回事。
