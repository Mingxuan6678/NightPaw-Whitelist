<div align="center">

# 🎮 NPWL

**Minecraft 服务器自助白名单与账号系统**

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Gitee](https://img.shields.io/badge/Gitee-lethric%2Fnpwl-orange.svg)](https://gitee.com/lethric/npwl)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-lightgrey.svg)](#)

</div>

玩家用邮箱注册并绑定 Minecraft ID；账号站统一管理白名单，MC 服务器通过插件实时校验。也支持 MCSManager 下发和 OAuth 2.0 第三方登录。

> 📌 项目：<https://gitee.com/lethric/npwl> · 许可证：Apache-2.0（仅 `assets/` 素材例外，见文末）

## 📑 目录

- [🎮 NPWL](#-npwl)
  - [📑 目录](#-目录)
  - [✨ 功能](#-功能)
  - [🚀 快速开始](#-快速开始)
    - [Windows](#windows)
    - [Linux](#linux)
  - [⚙️ 配置](#️-配置)
  - [🖥️ 管理后台](#️-管理后台)
  - [🔌 MC 插件](#-mc-插件)
  - [📚 文档](#-文档)
  - [📄 许可证与素材](#-许可证与素材)

## ✨ 功能

- 邮箱注册 / 登录、找回密码 / 用户名，Cloudflare Turnstile 人机验证
- 每位玩家最多绑定 2 个 Minecraft ID
- **插件模式（推荐）**：MC 服务器主动拉取名单，网站无需开放额外端口
- **MCSManager 模式**：兼容已有部署，由网站下发 `whitelist add/remove`
- **NeoForge 版**：Minecraft 1.21.1 的 NeoForge Mod，提供同样的名单同步、登录拦截与 `/fl` 管理命令
- 可选 Microsoft 账号登录
- 内置 OAuth 2.0 授权服务器（Authorization Code + PKCE），可给论坛等第三方应用接入
- 管理后台 `/admin`：用户管理、验证码、OAuth 应用、令牌、插件心跳；可在线编辑 `.env` 和 `frontend.json`
- 首次安装向导 OOBE：浏览器按步骤完成配置，可选插件或 MCSManager 接入；插件模式的 `PLUGIN TOKEN` 在完成页显示
- SQLite 默认开启 WAL，页面文案、导航、Logo 和吉祥物均可配置

## 🚀 快速开始

推荐直接用一键脚本，不需要预先安装 Python。

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

### Linux

```bash
bash install.sh
bash start.sh
```

启动后打开 <http://localhost:9178>。首次没有 `.env` 时会进入 OOBE，按页面提示填写站点、管理员、邮箱、登录验证和 MC 服务器接入方式即可；若选择插件模式，完成页会显示 `PLUGIN TOKEN`。`OOBE-Token` 会打印在终端。

- 需要 Windows 10/11 或 Server 2019+ 64 位，或 Linux x86_64/aarch64
- 安装与依赖全部走国内镜像（阿里云 / 清华 TUNA）
- 默认只监听 `127.0.0.1:9178`，生产环境请用 Nginx 反代
- 常用启动参数：

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 9180 -Threads 8
```

```bash
bash start.sh --port 9180 --threads 8
```

开发调试可用 `start.ps1 -Dev` 或 `bash start.sh --dev`（Flask 开发服务器，5000 端口）。

## ⚙️ 配置

配置分为两份，模板已放在仓库根目录：

| 文件 | 用途 | 是否入库 |
| --- | --- | --- |
| `.env.example` → `.env` | 后端、密钥、数据库、SMTP、Turnstile、OAuth 等 | 否；`.env` 不入库 |
| `frontend.example.json` → `frontend.json` | 站名、描述、Logo、语言、导航、链接、吉祥物 | 否；`frontend.json` 不入库 |

- 首次 OOBE 会根据 `frontend.example.json` 创建 `frontend.json`，不会把示例生产配置带进运行环境。
- 登录 `/admin` 后可在 **`.ENV 设置`** 和 **`FRONTEND 设置`** 中修改配置；两个页面都可以展开查看对应示例。`.env` 中的敏感值只显示 `********`。
- 使用 `start.ps1` / `start.sh` 启动时，OOBE 完成及后台保存配置都会自动重启服务；手动启动的方式需自行重启。
- 修改 `SECRET_KEY` 会使当前登录会话全部失效。
- 首次 OOBE 的配置与验证细节见 [deploy-new-server.md](docs/deploy-new-server.md)。

## 🖥️ 管理后台

![NPWL 管理后台](docs/preview/admin-overview.png)

管理员登录后访问 `/admin`。侧栏包含总览、账号管理、OAuth 应用管理、插件心跳、验证码管理、令牌管理、FRONTEND 设置和 .ENV 设置；支持折叠和手机端抽屉。

## 🔌 MC 服务端接入

**Bukkit 系服务器（Paper / Spigot / Purpur 1.21.x）**：插件源码在 [mc-plugins/whitelist/](mc-plugins/whitelist/)，需要 JDK 21：

```bash
cd mc-plugins/whitelist
./gradlew build
```

产物为 `build/libs/NPWLWhitelist-0.0.2-beta.1.jar`。把它放进服务器 `plugins/`，启动一次后编辑 `plugins/NPWLWhitelist/config.yml` 的 `site.url` 和 `site.api-key`。命令权限为 `npwlwhitelist.admin`。

旧版 `FallenLeavesWhitelist` 升级会自动复制配置和本地名单；旧 jar 请先移除。详细步骤、`/fl` 命令和协议见 [docs/plugin.md](docs/plugin.md)。

**NeoForge 服务器（Minecraft 1.21.1）**：Mod 源码在 [mc-mods/neoforge/](mc-mods/neoforge/)，需要 JDK 21：

```bash
cd mc-mods/neoforge
./gradlew build
```

产物为 `dist/NPWLWhitelistNeoForge-0.0.2-beta.1.jar`，放进服务端 `mods/`；客户端不需要安装。首次启动后编辑 `config/npwlwhitelist-common.toml` 的 `site.url` 和 `site.api-key`，再执行 `/fl reload`。安装、配置和与 Bukkit 版的差异见 [docs/neoforge.md](docs/neoforge.md)。

## 📚 文档

| 文档 | 内容 |
| --- | --- |
| [docs/deploy-new-server.md](docs/deploy-new-server.md) | 全新 Linux 服务器部署、Nginx / HTTPS、备份 |
| [docs/plugin.md](docs/plugin.md) | MC 插件安装、配置、`/fl` 命令和接口 |
| [docs/neoforge.md](docs/neoforge.md) | NeoForge 1.21.1 Mod 安装、TOML 配置、`/fl` 命令和构建 |
| [docs/oauth.md](docs/oauth.md) | OAuth 2.0 接入说明 |
| [docs/README.md](docs/README.md) | 全部文档索引 |
| [CHANGELOG.md](CHANGELOG.md) | 版本更新记录 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 开发环境、测试与提交前检查 |
| [SECURITY.md](SECURITY.md) | 安全漏洞私下报告方式 |

## 📄 许可证与素材

- 代码按 **Apache License 2.0** 发布，见 [LICENSE](LICENSE)。
- `assets/` 下的 `Layson_Q.png`（与本项目早期欢迎猫为同一素材）**不在 Apache-2.0 范围内**，保留所有权利；正式上线前请替换或删除为你有权使用的素材。
- 文档、界面截图（`docs/preview/`）和其余源代码一样按 Apache-2.0 发布。
- `src/npwl/static/fonts/` 的 HarmonyOS Sans 字体保留原许可。
- 第三方依赖与字体的许可声明见 [NOTICE](NOTICE) 和 [THIRD-PARTY-LICENSE/](THIRD-PARTY-LICENSE/)。
