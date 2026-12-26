# NPWL Whitelist 插件

Java 21 + Gradle（Kotlin DSL）的 MC 服务端白名单插件。只使用 Spigot API，兼容 Paper / Spigot / Purpur 1.21.x。

## 构建

```powershell
cd mc-plugins\whitelist
$env:JAVA_HOME = "C:\Program Files\Java\jdk-21"
.\gradlew.bat clean build
```

产物：`build/libs/NPWLWhitelist-1.0.0.jar`。插件运行时 ID 为 `NPWLWhitelist`，Java 包名 `cn.nightpaw.npwl.whitelist`。

## 从旧版（FallenLeavesWhitelist）升级

- 新数据目录是 `plugins/NPWLWhitelist/`。首次启动时如果该目录没有 `config.yml`，插件会从旧目录
  `plugins/FallenLeavesWhitelist/` 自动复制 `config.yml`、`manual-allow.txt`、`manual-deny.txt`、`last-known-whitelist.txt`；旧目录保留，确认无误后可手动删除。
- 命令权限从 `flwhitelist.admin` 改为 **`npwlwhitelist.admin`**（默认 OP）。用 LuckPerms 等权限插件授予给非 OP 管理员的，需要补上新节点。
- 只能保留一个版本：升级时请移除旧 jar，不要两个 jar 同时放。数据库/网站端配置无需改。

## 安装

1. 把 jar 放进服务端 `plugins/`，启动一次后停服；
2. 编辑 `plugins/NPWLWhitelist/config.yml`：
   - `site.url`：你的 NPWL 网站根地址，例如 `https://account.example.com`
   - `site.api-key`：网站 `.env` 里的 `PLUGIN_API_KEY`
3. 重启服务端，控制台看到白名单同步成功即可。

详细配置、命令、接口协议见 [docs/plugin.md](../../docs/plugin.md)。

## 测试说明

仓库当前没有 JUnit 测试（`build.gradle.kts` 里的 JUnit 依赖是预留）。完整的接口级回归在网站侧 `tests/smoke_test.py` 的 `[18]` 节；Paper 1.21.1 / 1.21.11 的本地集成测试环境已移出仓库（见 `NPWL_DEVELOPER-local-archive/paper-test-20261019/`）。
