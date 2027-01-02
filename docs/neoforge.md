# 用 NeoForge Mod 接入 MC 服务器

这是 NPWL 白名单的 NeoForge 版本，适合跑 **NeoForge 1.21.1** 的服务器。功能与 Bukkit 插件版一致：服务器主动拉取名单，玩家登录时校验，支持临时放行 / 封禁、`/fl` 命令和插件心跳。

## 支持环境

| 项目 | 要求 |
| --- | --- |
| 服务端 | Minecraft **1.21.1** + NeoForge **21.1.269**（其它版本未测试） |
| Java | **Java 21** |
| 安装位置 | 只需要放在服务端，客户端无需安装 Mod |
| Mod 文件 | `NPWLWhitelistNeoForge-0.0.2-beta.1.jar`（发行包 `mc-mods/neoforge/dist/` 里，`release/` 也单独提供） |

> 这是 Mod，不是 Bukkit 插件：不要放进 `plugins/`，也不要和 Paper / Spigot 的白名单插件版同时使用。

## 一、安装

1. 停止服务器，把 `NPWLWhitelistNeoForge-0.0.2-beta.1.jar` 放进服务端的 `mods/` 目录。
2. 启动一次服务器后停止。Mod 会生成配置文件：

   ```text
   config/npwlwhitelist-common.toml
   ```

3. 在网站后台的 `/admin` 里复制 `PLUGIN TOKEN`（即 `.env` 的 `PLUGIN_API_KEY`），填到 TOML 的 `site.api-key`；`site.url` 填账号站地址，例如 `https://account.example.com`。
4. 重新启动服务器，或进入控制台执行 `/fl reload`。

TOML 中常用配置：

```toml
[site]
url = "https://account.example.com"
api-key = "这里填 PLUGIN TOKEN"
timeout-seconds = 5
allow-insecure-http = false
server-name = ""                 # 留空则使用服务端名称

[sync]
interval-seconds = 60
on-startup = true
retry-seconds = 15

[join]
check-on-join = true             # 本地没有记录时立即向账号站查询
keep-last-known-list = true
allow-when-empty = false
```

`[messages]` 下可以改三种拒绝提示，支持 `&` 颜色代码和 `%player%`、`%url%`、`%reason%` 占位符；多行文本写成 TOML 的 `"""..."""`。

- 线上必须使用 `https://`；只有本机调试时才可以 `allow-insecure-http = true` 配合 `http://127.0.0.1:...`。
- `site.api-key` 不能留空。没有正确配置时，为保证安全会**默认拦住所有玩家**（除非显式打开 `allow-when-empty`）。
- 建议在 `server.properties` 保持原版 `white-list=false`，由 NPWL 统一判断；否则原版白名单会先把玩家挡住。

## 二、`/fl` 命令

控制台和拥有 OP 权限（权限等级 2）的玩家可以使用：

| 命令 | 作用 |
| --- | --- |
| `/fl status` | 同步状态、名单人数、最近错误、当前配置 |
| `/fl sync` | 立刻向账号站完整拉取一次名单 |
| `/fl list [页码]` | 查看当前名单及手动放行 / 封禁名单 |
| `/fl allow <名字>` | 手动放行，立即生效，不依赖账号站 |
| `/fl unallow <名字>` | 取消手动放行 |
| `/fl deny <名字>` | 手动封禁，优先于网站名单；在线玩家会被踢下线 |
| `/fl undeny <名字>` | 取消手动封禁 |
| `/fl reload` | 重新读取 TOML 配置并重排同步、心跳任务 |
| `/fl help` | 显示命令帮助 |

## 三、数据与迁移

- 手动名单和上次成功同步的名单保存在 `config/npwlwhitelist/`：

  ```text
  manual-allow.txt
  manual-deny.txt
  last-known-whitelist.txt
  ```

- Bukkit 插件版的配置是 YAML，NeoForge 版是 TOML，两项配置不能直接互换。需要保留手动名单时，把 `plugins/NPWLWhitelist/manual-*.txt` 复制到 `config/npwlwhitelist/`，再把 `site.url`、`site.api-key` 等设置填进 TOML。
- 拒绝发生在玩家认证完成、进入世界之前：被拦的玩家会在连接界面看到配置的提示，不会先进入世界再被踢。
- 后台同步、登录即时查询和心跳都在独立线程中执行；登录时若本地没有记录且需要实时查询，最多等待 `site.timeout-seconds`。

## 四、自行构建（开发）

源码在 [mc-mods/neoforge/](../mc-mods/neoforge/)，需要 JDK 21。HTTP 客户端和白名单缓存直接复用 Bukkit 插件里的纯 Java 实现。

```powershell
cd mc-mods\neoforge
.\gradlew.bat build
.\gradlew.bat test
```

Linux 使用 `./gradlew build` / `./gradlew test`。构建成功后会生成：

- `build/libs/NPWLWhitelistNeoForge-0.0.2-beta.1.jar`
- `dist/NPWLWhitelistNeoForge-0.0.2-beta.1.jar`（方便直接取用）

构建脚本已经把 NeoForge 官方 CDN（`neoforged.forgecdn.net`）配置成 Maven 仓库，适合国内网络。服务端运行测试使用 `.\gradlew.bat runServer`。
