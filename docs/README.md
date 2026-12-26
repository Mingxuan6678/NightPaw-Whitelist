# 文档索引

本索引说明每份文档的用途和状态。最后一次全面核对：**2026-12-26**（代码最后一批反代/CSRF 改动为 2026-12-14）。
文档不能代替运行实测，尤其涉及线上配置的结论，请使用文中的 curl 和自检命令验证。

## 当前有效：部署和配置

| 文档 | 给谁看 / 讲什么 |
|---|---|
| [README.md](../README.md) | 总说明。本地启动、OOBE 首次安装向导、WSGI、Nginx 反代、CSRF/回环跳转/CDN 排查、配置表、数据库、上线清单、插件接入概览和更新记录 |
| [.env.example](../.env.example) | **配置项的唯一模板**。复制为 `.env` 后填写；包含 SMTP（163 用 465）、Turnstile、反代/CDN、会话 Cookie、Microsoft/OAuth、插件等全部选项 |
| [frontend.json](../frontend.json) + [locales/README.md](../locales/README.md) | 前端专用配置：站名/英文名/描述/Logo/语言、导航栏、交流群/文档/反馈邮箱、申诉链接；另有 `locales/*.json` 文案包说明 |
| [deploy-new-server.md](deploy-new-server.md) | 全新 Linux 服务器（宝塔）从裸机到能登录：目录、依赖、`.env`、`wsgi.py`、Nginx 反代/HTTPS、CDN、防火墙、Supervisor、迁移、验收和备份 |

## 当前有效：功能接入

| 文档 | 给谁看 / 讲什么 |
|---|---|
| [oauth.md](oauth.md) | 第三方应用的 OAuth 2.0 接入。包含后台「第三方应用」创建步骤、CLI、端点、授权码/PKCE、令牌轮换、错误码和已知未做事项 |
| [plugin.md](plugin.md) | MC 服务端插件安装、`config.yml`、`/fl` 运维命令、排错和纯文本接口协议。名单只包含未封禁用户 |
| [examples/README.md](../examples/README.md) | 可运行的迷你论坛示例。**示例不会自动在你的数据库登记 client_id**，须先创建应用并设置环境变量 |
| [locales/README.md](../locales/README.md) | 站点名称 / 英文名 / 标语 / Logo 的 `.env` 覆盖，以及 `locales/*.json` 文案包、占位符和新增语言步骤 |

## 安全记录

| 文档 | 状态 |
|---|---|
| [security-audit.md](security-audit.md) | 审查记录 + **最新复核在最上面（2026-12-26）**；后面的第二到第五轮是历史记录，保留当时数字与结论 |
| [pentest-prod-2026-11-01.md](pentest-prod-2026-11-01.md) | 2026-11-01 的一次线上匿名测试原文；**文首有 2026-12-26 的后续状态**，其中 OAuth 文档死链 L4 仍未修 |

## 历史记录（不要当现行安装步骤）

| 文档 | 说明 |
|---|---|
| `NPWL_DEVELOPER-local-archive/paper-test-20261019/`（仓库外） | 2026-10-19 的本地 Paper 集成测试环境、三份测试说明和日志/存档；约 700 MB。已移出本仓库，不参与源码/安装包分发。当前插件回归看 `tests/smoke_test.py` 和 `mc-plugins/whitelist/` |
| `NPWL_DEVELOPER-local-archive/cleanup-20261226/`（仓库外） | 旧 `junk/` 邮件草稿、`cf.md` 第三方 Turnstile 操作笔记、旧 release 包和本地截图/日志已移到这里，不再出现在源码树中 |

## 不属于项目说明的文件

- `src/npwl/static/fonts/LICENSE.txt`：字体许可证，不能改写。
- `CONTRIBUTING.md` / `SECURITY.md`：贡献约定、提交前自查与安全漏洞私下报告方式。
- 仓库外的 `NPWL_DEVELOPER-local-archive/paper-test-20261019/`：本地测试服原始日志/证据，不是使用文档。

## 改文档时的约定

1. 改配置项先改 [.env.example](../.env.example) 和 README 的配置表，再同步部署文档。
2. 改 OAuth 后台或 CLI 行为要同时改 [oauth.md](oauth.md)、[examples/README.md](../examples/README.md) 和 README 第七节。
3. 改插件协议/配置要改 [plugin.md](plugin.md) 和 README 第十二节；测试环境旧说明只保留为历史，不回填成“现在”。
4. 改认证、CSRF、代理相关代码要更新 `tests/smoke_test.py`、[security-audit.md](security-audit.md) 的最新复核，并重跑：
   - `.\.venv\Scripts\python.exe tests\smoke_test.py`（当前基线 414 项）
   - `.\.venv\Scripts\python.exe tests\test_oobe.py`（首次安装向导当前基线 14 项）
   - `.\.venv\Scripts\python.exe tests\test_i18n.py`（语言文件 / 品牌覆盖当前基线 5 项）
   - `.\.venv\Scripts\python.exe tests\test_frontend_config.py`（`frontend.json` 当前基线 6 项）
   - `.\.venv\Scripts\python.exe tests\test_sqlite_tuning.py`（SQLite 优化当前基线 3 项）
   - `.\.venv\Scripts\python.exe tools\security_scan.py`（当前基线 34 项）
5. 日期不同的审查/测试结论不要混写；旧记录注明“当时”，当前结论放在最新章节。
