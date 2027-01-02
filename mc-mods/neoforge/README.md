# NPWL Whitelist NeoForge

NPWL 白名单的 NeoForge Mod，面向 **Minecraft 1.21.1 + NeoForge 21.1.269 + Java 21**，仅需安装在服务端。

- 定时从账号站拉取名单，并把上次名单和手动放行 / 封禁落盘
- 在玩家认证完成、进入世界前拦截未绑定玩家（登录 Mixin）
- 控制台和 OP 可用 `/fl status | sync | list | allow | unallow | deny | undeny | reload | help`
- 上报插件心跳，支持后台「插件在线」查看
- 配置在 `config/npwlwhitelist-common.toml`，数据在 `config/npwlwhitelist/`

## 使用

把发行包里的 `NPWLWhitelistNeoForge-0.0.2-beta.1.jar` 放到服务端 `mods/`，首次启动后编辑 TOML 的 `site.url`、`site.api-key`，再执行 `/fl reload`。完整步骤与配置表见 [docs/neoforge.md](../../docs/neoforge.md)。

## 构建

```powershell
cd mc-mods\neoforge
.\gradlew.bat build
.\gradlew.bat test
```

Linux 使用 `./gradlew build` / `./gradlew test`。产物在 `build/libs/` 和 `dist/`，文件名 `NPWLWhitelistNeoForge-0.0.2-beta.1.jar`。需要 JDK 21；首次构建会下载 NeoForge 和 Minecraft 依赖并生成开发用服务端，耗时视网络而定。

## 实现

- `NpwlNeoForge`：生命周期、TOML 快照、定时同步、重试、心跳和登录判定；网络任务使用单独的守护线程。
- `mixin/ServerLoginGateMixin`：在 `ServerLoginPacketListenerImpl.verifyLoginAndFinishConnectionSetup` 开头检查，拒绝时直接发送登录断开包，不加载玩家数据。
- `AdminCommands`：Brigadier `/fl` 命令树与玩家名补全。
- `NeoForgeConfig`：`ModConfigSpec` TOML 定义与校验；`ModMessages` / `LegacyText`：文案占位符与 `&` 颜色代码转换。
- `SiteClient` 和 `WhitelistCache` 直接引用 `mc-plugins/whitelist/src/main/java` 中的 Bukkit 插件源码，不复制一份；它们只依赖 JDK，与 MC API 无关。

构建使用官方 ModDevGradle，仓库改走 `neoforged.forgecdn.net` 官方 CDN，国内网络无需访问 `maven.neoforged.net`。
