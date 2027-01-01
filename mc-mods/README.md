# MC 服务端 Mod

这里放 NPWL 的 Minecraft Mod 源码，适合不使用 Bukkit / Paper 插件体系的服务器。Mod 只安装在服务端，客户端无需安装。

| 目录 | 说明 | 服务端 |
|---|---|---|
| [neoforge/](neoforge/) | NPWL 白名单 NeoForge Mod：登录时校验名单，同步、`/fl` 命令和心跳与 Bukkit 插件一致 | NeoForge 21.1.269，Minecraft 1.21.1，Java 21 |

完整安装、TOML 配置、`/fl` 命令和构建说明见 [docs/neoforge.md](../docs/neoforge.md)。Paper / Spigot / Purpur 请使用 [mc-plugins/whitelist/](../mc-plugins/whitelist/)。
