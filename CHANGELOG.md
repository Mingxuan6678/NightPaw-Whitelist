# 更新日志

## v1.0.0 · 2026-12-27

NPWL 首个正式版本。

### 功能

- 邮箱注册 / 登录 / 找回密码，Cloudflare Turnstile 人机验证
- 每位玩家最多绑定 2 个 Minecraft ID，支持封禁 / 解封
- 双轨白名单：NPWLWhitelist 插件模式（推荐）与 MCSManager 兼容模式
- Microsoft OAuth 登录；内置 OAuth 2.0 授权服务器（Authorization Code + PKCE）
- 管理后台：总览、账号管理、OAuth 应用、令牌、验证码、插件心跳
- 后台可编辑 `.env` 与 `frontend.json`；敏感值掩码、保存前备份、格式校验
- OOBE 首次安装向导：许可确认 → Token → 站点 → 邮箱 → 登录验证 → 确认
- 使用 `start.ps1` / `start.sh` 启动时，后台保存配置可自动重启服务
- SQLite 默认开启 WAL，支持并发读写

### 安装与部署

- Windows：`install.ps1` / `start.ps1`
- Linux：`install.sh` / `start.sh`
- 安装脚本在无 Python 的机器上自动安装 Python 3.13，国内镜像下载
- 提供 waitress 单进程多线程启动、Nginx 反代与 HTTPS 部署文档
- 配套 `mc-plugins/whitelist/`（`NPWLWhitelist-1.0.0.jar`），兼容 Paper / Spigot / Purpur 1.21.x

### 开源与安全

- 代码、文档和预览截图采用 Apache License 2.0；仅 `assets/Layson_Q.png` 保留所有权利
- 第三方依赖和字体许可见 `NOTICE` 与 `THIRD-PARTY-LICENSE/`
- 生产域名、client_id 和已下线素材已从 Git 历史移除
- 提供安全体检、冒烟/单元测试、配置编辑保护与管理员权限控制
