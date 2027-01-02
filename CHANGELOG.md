# 更新日志

## v0.0.2-beta.1 · 2027-01-02

v0.0.2-beta 的维护更新（Hotfix）。建议所有 v0.0.2-beta 用户升级；不涉及数据库迁移。

### 修复

- 安装脚本不再要求运行时才生成的 `frontend.json`：全新 clone 或解压发行包后，Windows 和 Linux 安装脚本改为检查已入库的 `frontend.example.json`
- Windows 安装器不再只扫描 `PATH`：通过 `py -0p` 和注册表查找已有且可用的 Python，避免同一版本已安装时官方安装器静默跳过、随后误报找不到 `python.exe`
- 官方安装器仍跳过安装时，错误信息会明确说明同版本已安装的原因和排查方式

### 新增

- **NeoForge 版**：提供 Minecraft 1.21.1 / NeoForge 21.1.269 的独立服务端 Mod，在玩家认证完成、进入世界前拦截未绑定玩家；支持 TOML 配置、`/fl` 命令、心跳和 `/fl reload` 热重载，客户端无需安装

### 升级

- 网站程序：用新发行包覆盖程序文件，保留自己的 `.env`、`frontend.json`、`instance/`、`logs/` 和 `.venv/`
- Bukkit 插件：用 `NPWLWhitelist-0.0.2-beta.1.jar` 替换旧 jar，原 `config.yml` 与手动名单可继续使用
- NeoForge：把 `NPWLWhitelistNeoForge-0.0.2-beta.1.jar` 放进服务端 `mods/`，按 [docs/neoforge.md](docs/neoforge.md) 配置 `config/npwlwhitelist-common.toml`

## v0.0.2-beta · 2026-12-31

NPWL 首个发行版。

NPWL 是一套可自托管的 Minecraft 服务器白名单与账号系统：玩家用邮箱注册并绑定 Minecraft ID，账号站统一管理白名单，MC 服务器通过插件实时校验；也支持由 MCSManager 下发名单，以及用 NPWL 接入第三方应用的 OAuth 2.0 登录。

### 账号与登录

- 邮箱注册、登录、找回密码和找回用户名
- Cloudflare Turnstile 人机验证：公网站点必须配置，回环地址的本地试用可以跳过
- 每位玩家最多绑定 2 个 Minecraft ID，管理员可以封禁或解封
- 可选 Microsoft 账号登录
- 内置 OAuth 2.0 授权服务器，支持 Authorization Code + PKCE，可供论坛、机器人等第三方应用接入

### 白名单与 MC 接入

- **NPWLWhitelist 插件模式（推荐）**：服务器主动拉取名单，网站无需为此开放额外端口；OOBE 完成页会显示配套的 `PLUGIN TOKEN`
- **MCSManager 模式**：兼容已有部署，由网站调用 MCSManager 接口下发 `whitelist add/remove`
- 配套 Java 21 插件支持 Paper / Spigot / Purpur 1.21.x，提供 `/fl` 状态、同步、名单查看、手动放行 / 封禁和重载命令
- 旧版 `FallenLeavesWhitelist` 的配置与本地名单可自动迁移

### 管理后台

- `/admin` 提供总览、账号管理、OAuth 应用、插件心跳、验证码和令牌管理
- **`.ENV 设置`** 与 **`FRONTEND 设置`** 可在线编辑配置，支持格式校验和保存前备份；`.env` 中的敏感值只显示掩码，保存时会保留未修改的密钥
- 使用 `start.ps1` / `start.sh` 启动时，后台保存配置后由启动脚本自动拉起新进程；其它启动方式会保留手动重启说明

### 首次安装向导 OOBE

- 浏览器按步骤完成安装：开源许可 → OOBE Token → 品牌 → 站点与管理员 → 邮箱 → 登录验证 → MC 服务器接入 → 确认
- 可选择插件模式或 MCSManager 模式，自动生成 `frontend.json` 与 `.env`；敏感配置只保存在服务进程内存中
- 通过 `start.ps1` / `start.sh` 启动时，OOBE 写入配置后约 2 秒自动重启，无需回到终端手动操作；直接运行 `wsgi.py` 或由 systemd、Supervisor 托管时不会强行退出，而是提示手动重启
- 自动重启不会刷新完成页，便于在跳转登录页前保存只显示一次的 `PLUGIN TOKEN`

### 界面、部署与数据

- 站名、描述、Logo、语言、导航、链接和吉祥物可在 `frontend.json` 中配置；页面文案支持中文和英文
- SQLite 默认开启 WAL，支持并发读写
- Windows 使用 `install.ps1` / `start.ps1`，Linux 使用 `install.sh` / `start.sh`；没有 Python 的机器会自动安装 Python 3.13，下载走国内镜像
- 默认用 waitress 单进程多线程监听 `127.0.0.1:9178`，开发模式可改用 Flask；提供 Nginx 反代、HTTPS 和上线检查文档
- 提供冒烟测试、单元测试、安全体检和部署预检工具

### 开源与许可

- 代码、文档与界面预览截图采用 Apache License 2.0；仅 `assets/Layson_Q.png` 保留所有权利
- 第三方依赖与字体许可见 `NOTICE` 和 `THIRD-PARTY-LICENSE/`
