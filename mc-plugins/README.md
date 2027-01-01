# MC 服务端插件

这里放和 NPWL 网站配套的 Minecraft 服务端插件源码。每个插件是独立的 Gradle 项目，不依赖网站仓库里的 Python 环境。

| 目录 | 说明 | 服务端 |
|---|---|---|
| [whitelist/](whitelist/) | NPWL 白名单校验插件：玩家登录时向账号站拉名单并拦截未绑定玩家 | Paper / Spigot / Purpur 1.21.x（Java 21） |

Bukkit 插件的完整安装、配置、`/fl` 运维命令和故障排查见 [docs/plugin.md](../docs/plugin.md)。NeoForge 1.21.1 版本在 [mc-mods/neoforge/](../mc-mods/neoforge/)，见 [docs/neoforge.md](../docs/neoforge.md)。
