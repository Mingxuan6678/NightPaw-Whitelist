# NPWL — NightPawWhitelist

面向 Minecraft 服务器的自助白名单与账号系统。玩家用邮箱注册、绑定 MC ID；服务器端可以用配套插件实时校验，也可以继续用 MCSManager 下发白名单。

- 项目地址：<https://gitee.com/lethric/npwl>
- 许可证：[Apache License 2.0](LICENSE)（**美术资源不在许可范围内**，见文末）
- Python 3.10+ · Flask 3.1 · SQLite（默认 WAL）· Java 21 可选插件

## 功能

- 邮箱验证码注册 / 登录，Cloudflare Turnstile 人机验证（fail-closed）
- 玩家自助绑定、修改、解绑 Minecraft ID（每人最多 2 个，查重不区分大小写）
- 双轨白名单：**插件模式（推荐，无需服务器开放端口）** / **MCSManager 模式（兼容）**
- Microsoft 账号登录（OAuth 2.0 / OIDC 客户端，可选绑定已有账号）
- 内置 **OAuth 2.0 授权服务器**（Authorization Code + 强制 PKCE S256），可给论坛、机器人等第三方应用做统一登录
- 管理后台 `/admin`：全新左侧导航壳；用户搜索/筛选/导出/封禁/解封、验证码记录、OAuth 应用、令牌、插件心跳，并可在后台编辑 `.env` 与 `frontend.json`
- 站名、Logo、导航、入口链接全部在运行时生成的根目录 `frontend.json`（模板见 [frontend.example.json](frontend.example.json)；该实例配置不入库）；全部页面文案在 [locales/](locales/)
- 首次安装向导 OOBE：强制确认开源许可 → Token → 品牌 → 站点 → 邮箱 → 登录验证 → 写入配置
- SQLite 默认 `WAL + synchronous=NORMAL + busy_timeout=15000ms`，改善并发登录时的写锁等待

## 架构

```
玩家浏览器 ──► Flask（src/npwl/app.py）──► SQLite（instance/users.db，默认 WAL）
                    ▲
                    │ 只读 HTTPS（Bearer PLUGIN_API_KEY）
              MC 服务器上的 Java 插件
```

MCSManager 模式下改为网站调用 MCSManager API 下发 `whitelist add/remove`。

| 层 | 技术 |
|---|---|
| Web 后端 | Python + Flask；`src/npwl/app.py` 负责配置加载、安全头/代理、账号与绑定路由和模块组装 |
| ORM / 数据库 | Flask-SQLAlchemy + SQLAlchemy + SQLite；启动时自动建表、补列、建索引 |
| 表单与安全 | Flask-WTF（全局 CSRF）、CSP、登录失败锁定、限流、审计日志 |
| 管理后台 | Flask-Admin |
| 生产部署 | waitress（`wsgi.py:application`）。只能单进程多线程：限流、锁定、心跳缓存都在进程内存 |
| 前端 | Jinja2 + 原生 CSS/JS，无前端构建步骤；字体自托管 |
| MC 插件 | Java 21 + Gradle（Kotlin DSL）+ Spigot API（compileOnly） |

后端模块不反向导入 `npwl.app`；`npwl.app` 在启动时注入日志、审计、会话校验和配置。`npwl.app` 仍暴露 `User`、`db` 等公开名字；根目录 `app.py` 只转发 `app` / `application` 的兼容启动器。

## 目录结构

```text
.
├── app.py                     # 薄启动器（兼容 `python app.py`）；真正应用在 src/npwl/app.py
├── wsgi.py                    # WSGI 入口：`wsgi:application`
├── install.ps1 / install.sh   # 一键安装：没有 Python 也能装好（Windows / Linux）
├── start.ps1 / start.sh       # 启动：默认 waitress 单进程多线程
├── pyproject.toml             # 标准 Python 打包 / src-layout 元数据
├── requirements.txt           # 锁定版本的运行与测试依赖
├── .env.example               # 后端 / 密钥配置模板（复制为 .env）
├── frontend.example.json      # 前端配置模板（入库；OOBE 据此创建运行时 frontend.json，后台可查看）
├── locales/                   # 页面文案；README 说明字段、占位符和新增语言方法
├── src/npwl/
│   ├── __init__.py
│   ├── __main__.py            # `python -m npwl` 开发启动
│   ├── app.py                 # Flask 应用与页面/账号路由、启动组装
│   ├── extensions.py          # SQLAlchemy 实例
│   ├── models.py              # ORM 模型、OAuth scope/TTL、回调校验
│   ├── oauth_server.py        # OAuth 2.0 授权服务器蓝图
│   ├── microsoft_auth.py      # Microsoft OIDC 登录 / 绑定
│   ├── plugin_api.py          # MC 插件 API（Bearer Key、限流、心跳）
│   ├── i18n.py                # 语言包加载、品牌变量、占位符格式化
│   ├── frontend_config.py     # frontend.json 读取、校验、默认回退、导航解析
│   ├── sqlite_support.py      # SQLite WAL / busy_timeout / synchronous
│   ├── templates/             # 页面模板（含 admin/）
│   ├── static/                # CSS / JS / 字体 / 图片
│   └── oobe/                  # 首次安装向导（独立子包、模板与 CSS）
├── mc-plugins/
│   ├── README.md              # 插件索引
│   └── whitelist/             # NPWLWhitelist 插件（Java 21 + Gradle）
│       ├── README.md          # 构建、安装、旧版升级
│       ├── build.gradle.kts
│       ├── gradlew / gradlew.bat
│       └── src/
├── tests/                     # 冒烟、OOBE、i18n、前端配置、SQLite 测试
├── tools/                     # preflight / prod_check / security_scan / manage_oauth_client
├── examples/                  # OAuth 客户端最小示例
├── docs/                      # 部署、OAuth、插件、安全审查与界面预览
├── assets/                    # 美术源文件（All Rights Reserved，见 LICENSE）
├── THIRD-PARTY-LICENSE/       # 第三方许可原文
├── LICENSE / NOTICE           # 项目许可与第三方声明
├── CONTRIBUTING.md            # 贡献流程
└── SECURITY.md                # 安全漏洞报告方式
```

一键安装会在根目录生成 `.runtime/`（内置 Python，Linux 上是 Miniconda）和 `.venv/`；运行后还会生成 `.env`、`frontend.json`（首次 OOBE 根据 `frontend.example.json` 创建）、`instance/`（SQLite 数据库）和 `logs/`。这些都不入库，已在 `.gitignore` 排除。`docs/preview/` 是文档预览图，随仓库保留。

## 快速开始

### 环境要求

- **推荐直接用一键安装脚本**：不用预先安装 Python（脚本自己准备 Python 3.13 和虚拟环境）
- 手动安装需要 Python 3.10+（开发验证环境为 3.13）
- 无需单独安装数据库
- 编译 MC 插件需要 JDK 21

### 一键安装（推荐）

**Windows PowerShell（支持 Windows 10/11、Server 2019+ 64 位）**

```powershell
# 在项目根目录执行；不需要管理员权限，不会修改系统 PATH
powershell -ExecutionPolicy Bypass -File .\install.ps1

# 启动（默认 waitress，http://127.0.0.1:9178）
powershell -ExecutionPolicy Bypass -File .\start.ps1

# 换端口 / 改线程 / 开发模式
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 9180 -Threads 8
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Dev
```

**Linux（x86_64 / aarch64，无需 root）**

```bash
chmod +x install.sh start.sh
bash install.sh
bash start.sh

# 换端口 / 换监听地址 / 开发模式
bash start.sh --port 9180 --threads 8
bash start.sh --bind 127.0.0.1 --port 9178
bash start.sh --dev
```

一键安装做了什么：

- 如果本机已有可用 Python 3.10+（含 `venv`），直接用它；否则：
  - Windows 从**阿里云镜像**下载官方 Python 3.13.7 安装包（脚本内置 SHA-256 校验、检查数字签名），静默安装到项目内 `.runtime\python-3.13.7`，不写系统 PATH；
  - Linux 从**清华 TUNA 镜像**下载固定版本的 Miniconda（Python 3.13），安装到项目内 `.runtime/miniconda`，不修改系统 Python / shell 配置；
- 创建 `.venv`；Python 包从**清华 PyPI 镜像**安装（失败自动改用**阿里云 PyPI 镜像**），随后以可编辑方式安装本项目；
- 不创建 `.env`、不覆盖已有配置。首次 `start` 后按网页 OOBE 完成配置即可（终端会打印 `OOBE-Token`）；
- 可重新运行 `install.ps1` / `bash install.sh` 更新依赖；已有可用 `.venv` 时不会重建。

> 下载地址均为国内 HTTPS 镜像。脚本需要系统自带 `curl.exe`（Windows 10/11/Server 2019+ 自带）或 Linux 的 `curl`/`wget` 之一。Windows 若未设置执行策略，用上面带 `-ExecutionPolicy Bypass` 的完整命令。Linux 如提示脚本被挂载为 `noexec`，用 `bash install.sh` 方式即可。

### 手动安装

```powershell
git clone https://gitee.com/lethric/npwl.git
cd npwl
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

Linux/macOS 把 `.venv\Scripts\python.exe` 换成 `.venv/bin/python`。安装项目本身后 `npwl` 包可以导入，`python -m npwl` 也可直接使用。

### 配置与首次安装

后端与密钥只放 `.env`；**前端显示配置只放 `frontend.json`**。

- 可以复制 `.env.example` 为 `.env` 后手动填写：`SECRET_KEY`、`SMTP_*`、Cloudflare Turnstile 的 `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY` / `TURNSTILE_HOSTNAMES` 等。
- 也可以在根目录没有 `.env` 时直接启动：终端会打印一次性 `OOBE-Token`，首页/`/login` 自动跳到 `/oobe`。先确认开源许可，再输入 Token，按五步完成配置；向导会排他创建 `.env`，并以 `frontend.example.json` 为模板创建 `frontend.json`（已有该文件时只更新 `server` 区，保留 `nav`/`links`/`mascot`），随后提示手动重启。
- OOBE Token 是安装口令：未初始化的站点不要直接裸露公网，先在本机或 SSH 隧道完成。
- 生产环境必须使用真实 Turnstile 密钥；只有 `localhost`/回环地址的本机试用才可选择跳过（会写入 `TURNSTILE_DISABLED=True`）。

`frontend.json` 的完整示例和字段见 [frontend.example.json](frontend.example.json) 与 [locales/README.md](locales/README.md)。关键规则：

- `server.name` / `name_en` / `description` / `logo` / `language`：站名、英文名、描述、Logo、语言；
- `links`：`site_home` / `wiki` / `appeal` / `community` / `docs` / `support_email`；
- `nav`：JSON 数组，元素 `label` + `href`；`href` 可用 `{site_home}` 等占位符。`nav: []` 或 `null` 隐藏导航；省略用默认导航；
- `mascot`：可选的首页吉祥物，默认不显示；只有显式写 `{"image": "...", "alt": "..."}` 且 `image` 非空时才出现。省略、`mascot: null` 或 `image` 留空都会隐藏；
- 旧 `.env` 的 `SITE_NAME`、`SITE_LOGO`、`COMMUNITY_URL`、`DOCS_URL`、`SITE_HOME_URL`、`WIKI_URL`、`RULES_UPDATED` 等前端键**不再读取**，请搬到 `frontend.json`。

更细的页面文案在 `locales/zh-CN.json`；复制成 `locales/zh-TW.json` 后把 `frontend.json` 的 `server.language` 改成 `zh-TW` 即可。

### 本地运行

安装为可编辑包后：

```powershell
.\.venv\Scripts\python.exe -m npwl
# 或兼容旧方式：.\.venv\Scripts\python.exe app.py
```

浏览器打开 <http://localhost:5000>。本机调试统一用 `localhost`，不要用 `127.0.0.1`（OAuth 回调和 Turnstile 域名是精确匹配的）。

### 启动与生产运行

`start.ps1` / `start.sh` 默认启动的就是生产用的 waitress（单进程多线程，只监听 `127.0.0.1:9178`）。也可以手工等价执行：

```bash
.venv/bin/python -m waitress --listen=127.0.0.1:9178 wsgi:application
# 或
WSGI_PORT=9178 WSGI_THREADS=8 .venv/bin/python wsgi.py
```

- **只能单进程多线程**（`gunicorn -w 2` 会让限流、登录锁定、心跳缓存失效）。
- 公网经 Nginx 反代：`.env` 设 `TRUST_PROXY_HOPS=1`，反代传 `Host`、`X-Forwarded-Host`、`X-Forwarded-For`、`X-Forwarded-Proto`。
- HTTPS 稳定后再设 `SESSION_COOKIE_SECURE=True`。
- 完整服务器步骤（宝塔/systemd/Supervisor/HTTPS/备份/迁移）见 [docs/deploy-new-server.md](docs/deploy-new-server.md)。

## 数据库

SQLite 数据库默认在 `instance/users.db`，启动会自动建 6 张表和索引。默认 PRAGMA：

```text
journal_mode=WAL
synchronous=NORMAL
busy_timeout=15000
```

可在 `.env` 用 `SQLITE_JOURNAL_MODE`（`WAL` / `DELETE` / `TRUNCATE` / `PERSIST`）、`SQLITE_SYNCHRONOUS`（`FULL` / `NORMAL` / `EXTRA`）、`SQLITE_BUSY_TIMEOUT_MS` 调整。非 SQLite 的 `DATABASE_URL` 不受影响；WAL 设置失败只会告警降级，不阻止启动。

- WAL 会在数据库旁生成 `-wal` / `-shm` 文件。**备份请用 `sqlite3 instance/users.db ".backup backup.db"` 或先停服**，不要只拷主 `.db`。
- `synchronous=NORMAL` 在 WAL 下是速度与持久性的常见折中：极端掉电最多丢最近事务，不会破坏数据库；要最严格可设 `FULL`。
- 数据库放在 NFS/SMB 等网络盘上导致 WAL 不可用时，改回 `SQLITE_JOURNAL_MODE=DELETE`。

## 管理后台

登录管理员账号后访问 `/admin`。新版界面使用左侧 NPWL 侧栏（可折叠；窄屏变抽屉），包含总览、账号管理、OAuth 应用管理、插件心跳、验证码管理、令牌管理、FRONTEND 设置和 .ENV 设置。

预览：[后台总览](docs/preview/admin-overview.png) · [.ENV 设置](docs/preview/admin-env.png) · [FRONTEND 设置](docs/preview/admin-frontend.png) · [账号管理](docs/preview/admin-users.png)

**可视化配置（实验性）**

- `/admin/envsettings/` 编辑根目录 `.env`：敏感键（`SECRET_KEY`、`SMTP_PASSWORD`、`API_KEY` 等）只回显 `********`；保持掩码不变即保留原值，清空即清除，替换即更新。保存前做逐行格式校验；旧 `.env` 以 0600 备份到 `instance/env-backups/`（最多 5 份）；日志只记录改动的键名，不记录值。**前端类的旧键（`SITE_NAME`、`SITE_LOGO`、`SITE_HOME_URL`、`WIKI_URL`、`COMMUNITY_URL`、`DOCS_URL`、`SUPPORT_EMAIL`、`RULES_UPDATED` 等）属于前端，不允许在 .env 保存，页面会提示去 FRONTEND 设置。**
- `/admin/frontendsettings/` 编辑 `frontend.json`：保存前严格校验 JSON 和字段（例如导航项缺 `label`/`href` 会拒绝并指出错误），校验通过后统一 2 空格缩进；旧文件备份到 `instance/config-backups/`（最多 5 份）。
- 两个编辑页都提供只读示例面板：ENV 页可展开查看 `.env.example`，FRONTEND 页可展开查看 `frontend.example.json`，方便对照字段复制修改，不需要离开后台。
- 两个编辑器都只有已登录管理员可访问，POST 走全局 CSRF；普通用户访问会被送回登录页。
- **自动重启**：通过 `start.ps1` / `start.sh` 启动时，服务由脚本托管。保存配置且值发生变化后，后台约 2 秒退出当前进程（退出码 75），启动脚本 1 秒后拉起新进程，浏览器约 4.5 秒后自动刷新。通过 systemd/Supervisor/裸 `waitress` 启动时没有该托管循环，页面会提示手动重启。
- 修改 `SECRET_KEY` 会令所有会话失效（包括当前管理员，重启后需重新登录）；修改端口/数据库/邮件/验证等通常也必须重启。`frontend.json` 的普通前端修改同样需要重启。

> 页面标题里的当前站点名仍来自 `frontend.json` 的 `server.name`，侧栏品牌固定为 NPWL。

## MC 插件

插件源码在 [mc-plugins/whitelist/](mc-plugins/whitelist/)，构建方法见该目录 [README](mc-plugins/whitelist/README.md)：

```powershell
cd mc-plugins\whitelist
.\gradlew.bat clean build
# 产物：build\libs\NPWLWhitelist-1.0.0.jar
```

插件运行时名称是 **`NPWLWhitelist`**（Java 包 `cn.nightpaw.npwl.whitelist`，权限 `npwlwhitelist.admin`）。安装后编辑 `plugins/NPWLWhitelist/config.yml` 的 `site.url` 与 `site.api-key`。升级自旧 `FallenLeavesWhitelist`：移除旧 jar，新插件首次启动会自动复制旧目录的配置和本地名单，旧目录保留，确认后可手动删除；非 OP 的权限组需要补 `npwlwhitelist.admin`。

完整安装、`/fl` 运维命令、协议说明：[docs/plugin.md](docs/plugin.md)。插件当前只用 Gradle 构建验证，**没有 JUnit 自动化测试**；接口级回归在 `tests/smoke_test.py` 的插件 API 部分。

## 测试与检查

```powershell
.\.venv\Scripts\python.exe tests\smoke_test.py
.\.venv\Scripts\python.exe tests\test_oobe.py
.\.venv\Scripts\python.exe tests\test_i18n.py
.\.venv\Scripts\python.exe tests\test_frontend_config.py
.\.venv\Scripts\python.exe tests\test_sqlite_tuning.py
.\.venv\Scripts\python.exe tests\test_env_editor.py
.\.venv\Scripts\python.exe tools\security_scan.py
.\.venv\Scripts\python.exe tools\preflight.py
.\.venv\Scripts\python.exe tools\prod_check.py --base https://你的域名
```

当前基线：smoke **419/419**、OOBE **15**、i18n **5**、前端配置 **7**、SQLite **3**、.env 编辑器 **6**、安全体检 **34/34**、Gradle `clean build` 成功。

Python 单元测试不需要真实邮箱、Turnstile 或真实用户数据库；`smoke_test.py` 使用临时数据库与测试日志。`preflight.py` / `prod_check.py` 是部署前和线上运行检查，需要真实配置。

## 配置参考

- 完整后端/密钥变量注释：[.env.example](.env.example)
- 前端配置模板：[frontend.example.json](frontend.example.json)（首次 OOBE 会据此生成不入库的根目录 `frontend.json`）、[locales/README.md](locales/README.md)
- OAuth 接入：[docs/oauth.md](docs/oauth.md)、[examples/README.md](examples/README.md)
- 部署与迁移：[docs/deploy-new-server.md](docs/deploy-new-server.md)
- 文档索引：[docs/README.md](docs/README.md)

常用配置：`SECRET_KEY`（≥32 位随机串）、`SMTP_*`、`TURNSTILE_*`、`PLUGIN_API_KEY` / `WHITELIST_MODE`、`TRUST_PROXY_HOPS`、`OAUTH_ISSUER`、`MS_*`、`ADMIN_USERNAME` / `ADMIN_PASSWORD` / `ADMIN_EMAIL`。不要提交 `.env`。

## 上线前检查清单

- [ ] `DEBUG=False`、`OUT_SERVER=False`，没有 `TURNSTILE_DISABLED`
- [ ] Turnstile 使用真实密钥，`TURNSTILE_HOSTNAMES` 只写真实域名
- [ ] `SECRET_KEY` 足够随机且不泄露；HTTPS 稳定后设 `SESSION_COOKIE_SECURE=True`
- [ ] 反代参数和 `TRUST_PROXY_HOPS` 正确；不要用开发服务器对公网
- [ ] 单进程多线程启动（waitress / gunicorn `-w 1`）
- [ ] 备份 `instance/users.db`（WAL 请用 `.backup` 或停服）和 `.env`
- [ ] 注册 → 绑定 MC ID → 进服校验 → 解绑全流程走一遍
- [ ] 跑 `security_scan.py`、`prod_check.py`；检查登录日志与审计日志

## 开源许可与美术资源

- 代码以 **Apache License 2.0** 发布，Copyright © 2026 Lethric，完整条款见 [LICENSE](LICENSE)。
- **美术资源不在 Apache-2.0 范围内**：`src/npwl/static/images/`（`background.jpg`、`welcome-cat.png` 等）、`assets/`、`docs/preview/` 由 Lethric 保留所有权利（All Rights Reserved）。正式上线前请自行修改或替换为你拥有合法权利的素材。
- `src/npwl/static/fonts/` 的 HarmonyOS Sans SC 字体适用目录内 `LICENSE.txt`（原样捆绑分发，保留声明）。
- 第三方依赖与字体的许可声明见根目录 [NOTICE](NOTICE)，完整许可证原文在 [THIRD-PARTY-LICENSE/](THIRD-PARTY-LICENSE/)。
- 文档和内置默认值中的 `落叶飘零` 仅是原站点示例；默认域名已统一为 `example.com` 占位，二次部署请在 `frontend.json` / `.env` 填自己的真实地址。

贡献方式见 [CONTRIBUTING.md](CONTRIBUTING.md)；安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告，不要公开提交可用攻击细节。
