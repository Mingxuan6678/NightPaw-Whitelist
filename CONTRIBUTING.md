# 参与贡献

欢迎 Issue、文档修正和 Pull Request。提交前请先确认变更符合项目现有架构和安全边界。

## 开发环境

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
copy .env.example .env
# 按 .env.example 填写本机配置；仅本机调试可设 TURNSTILE_DISABLED=true
```

- Python 3.10+；Bukkit 插件和 NeoForge Mod 需要 JDK 21。
- 首次运行可用 OOBE：没有 `.env` 时启动，终端会打印一次性的 `OOBE-Token`。
- 不要提交 `.env`、`instance/`、`logs/`、`release/`、`*.db`、真实邮箱/密钥或用户数据。
- 前端配置模板是 `frontend.example.json`（入库）；运行时 `frontend.json` 由 OOBE 据此创建且不入库。改 UI 文案改 `locales/`（并可按新增 key 补语言文件）。

## 代码结构

- 应用包是 `src/npwl/`（标准 src-layout）；模板与静态资源也在这个包内。
- 根目录 `app.py` 只是兼容启动器，`wsgi.py` 是生产 WSGI 入口。
- OOBE 是 `npwl.oobe` 子包，不反向依赖 `npwl.app`；其他拆分模块也不反向导入 `app.py`。
- 插件在 `mc-plugins/whitelist/`，运行时 ID 是 `NPWLWhitelist`。
- NeoForge Mod 在 `mc-mods/neoforge/`，运行时 ID 是 `npwlwhitelist`，面向 Minecraft 1.21.1；它直接复用 Bukkit 插件里的 `SiteClient` 与 `WhitelistCache`，改协议或名单规则时两个版本会一起生效。

## 提交前自查

```powershell
.\.venv\Scripts\python.exe tests\smoke_test.py
.\.venv\Scripts\python.exe tests\test_oobe.py
.\.venv\Scripts\python.exe tests\test_i18n.py
.\.venv\Scripts\python.exe tests\test_frontend_config.py
.\.venv\Scripts\python.exe tests\test_sqlite_tuning.py
.\.venv\Scripts\python.exe tools\security_scan.py
```

改到插件时另外运行：

```powershell
cd mc-plugins\whitelist
.\gradlew.bat clean build
```

插件目前没有 JUnit 自动化测试；涉及插件协议/登录校验的改动请在 PR 里写明手工验证（Paper/Spigot 版本、命令、结果）。

改到 NeoForge Mod 时另外运行：

```powershell
cd mc-mods\neoforge
.\gradlew.bat build
.\gradlew.bat test
```

NeoForge 的单元测试覆盖 `&` 颜色文本转换和共享白名单缓存；登录拦截、`/fl` 命令、TOML 热重载、同步和心跳需要专用服务端配合真实登录探针验证，PR 中请写明 NeoForge / Minecraft 版本与结果。

## 提交约定

- 一个 PR 聚焦一件事，附上变更原因与验证结果；界面改动请附截图（不要包含真实用户信息）。
- 不要提交生成文件、虚拟环境、IDE 配置、数据库、日志、真实密钥或压缩包。
- 新配置项必须写进 `.env.example`（后端）或 `frontend.example.json` 的校验逻辑与文档（前端），并补测试。
- 新增 Python 依赖请同步 `requirements.txt`，并更新 `NOTICE` / `THIRD-PARTY-LICENSE/`（如适用）。
- `assets/Layson_Q.png` 不在 Apache-2.0 范围内，提交替换素材前确认你拥有分发权利；不要把它重新加进页面默认素材。

## 安全问题

不要公开提交可用漏洞细节；请按 [SECURITY.md](SECURITY.md) 私下报告。
