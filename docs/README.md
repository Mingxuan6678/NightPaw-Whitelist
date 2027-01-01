# NPWL 文档

按使用目的找文档即可。示例里的 `account.example.com`、`whitelist-app` 请替换成你自己的域名和目录。

## 第一次使用

| 文档 | 适合谁 / 内容 |
| --- | --- |
| [README](../README.md) | 项目介绍、Windows / Linux 一键安装、启动和基本配置 |
| [deploy-new-server.md](deploy-new-server.md) | 在全新 Linux 服务器（宝塔面板）上完整部署：域名、HTTPS、Nginx 反代、数据库备份和上线检查 |
| [plugin.md](plugin.md) | 给 MC 服务器装白名单插件：安装、`config.yml`、`/fl` 命令和排错 |
| [neoforge.md](neoforge.md) | 给 NeoForge 1.21.1 服务器安装白名单 Mod：安装、TOML 配置、`/fl` 命令和构建 |
| [oauth.md](oauth.md) | 把 NPWL 当成 OAuth 2.0 登录中心，第三方论坛 / 机器人的接入步骤 |

首次启动只需要 `install.ps1` / `install.sh` 和 `start.ps1` / `start.sh`；没有 `.env` 时浏览器会进入 OOBE 向导。

## 配置参考

| 文件 | 内容 |
| --- | --- |
| [.env.example](../.env.example) | 后端配置模板：数据库、SMTP、Turnstile、反代、OAuth、Microsoft 登录、SQLite 等；复制为 `.env` 或由 OOBE 生成 |
| [frontend.example.json](../frontend.example.json) | 前端配置模板：站名、Logo、导航、链接、吉祥物；OOBE 会以它为模板创建不入库的 `frontend.json` |
| [locales/README.md](../locales/README.md) | 页面文案、新增语言、`frontend.json` 可用字段和占位符 |

登录管理后台 `/admin` 后，也可以在 **`.ENV 设置`** 和 **`FRONTEND 设置`** 中直接编辑这两份配置并查看示例。

## 界面预览

- [管理后台总览](preview/admin-overview.png)（另见 `admin-users.png`、`admin-oauth-apps.png`、`admin-env.png`、`admin-frontend.png`）
- [玩家首页](preview/index.png)、[登录页](preview/login.png)、[玩家守则](preview/rules.png)
- [OOBE 首次安装](preview/oobe-start.png)：[开源许可](preview/oobe-license.png) → [站点品牌](preview/oobe-brand.png) → [确认配置](preview/oobe-review.png)

## 二次开发

| 文档 | 内容 |
| --- | --- |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | 开发环境、代码结构、测试命令、提交约定 |
| [SECURITY.md](../SECURITY.md) | 安全漏洞私下报告方式 |
| [examples/README.md](../examples/README.md) | 可运行的 OAuth 迷你论坛示例及其配置方法 |
| [mc-plugins/README.md](../mc-plugins/README.md) | 配套 MC 插件目录与构建入口 |
| [mc-mods/neoforge/README.md](../mc-mods/neoforge/README.md) | NeoForge Mod 目录、构建入口与实现说明 |

项目使用 Python 3.10+、Flask 和 SQLite；`src/npwl/` 是应用包，`mc-plugins/whitelist/` 是 Java 21 Gradle 插件，`mc-mods/neoforge/` 是 Minecraft 1.21.1 NeoForge Mod。
