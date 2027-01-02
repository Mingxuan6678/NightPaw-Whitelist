# 用插件接入 MC 服务器（替代 MCSManager 下发命令）

这份文档讲两件事：

1. **怎么用**：把白名单插件装到 Paper 服务器上，从此玩家进服时由插件自己判断该不该放行；
2. **它到底怎么工作**：网站和插件之间说些什么（接口协议），出问题时能自己查。

> 一句话原理：以前是「网站 → MCSManager → 给服务器发 `whitelist add` 命令」，
> 现在是「服务器插件 → 每隔 60 秒去网站拉一次名单 + 玩家登录时现查一次」。
> 方向反过来了，好处是**网站不用对外开任何端口**，MCSManager 挂了你也不慌。

## 支持哪些服务端

| 服务端 | 支持 | 说明 |
|---|---|---|
| Paper 1.21.x | ✅ | 实测 1.21.11 / 1.21.1 |
| Spigot 1.21.x | ✅ | 插件只用 Bukkit API；已用 `spigot-api` 1.21.1 / 1.21.2 编译验证 |
| Purpur / CraftBukkit 等 Bukkit 系 | ✅ | 同上 |
| Fabric / Forge / NeoForge | ❌ | 这个 jar 是 Bukkit 插件，装不上去；NeoForge 1.21.1 请用独立的 [NeoForge Mod](neoforge.md) |

运行要求：**Java 21**（MC 1.21.x 本身就要求），和一个 1.21.x 的 Bukkit 系服务端。

> 为什么能同时跑 Paper 和 Spigot：插件刻意**不用 Paper 独有的 Adventure 组件**，
> 提示语走传统 `§` / `&` 颜色码，踢人走 `AsyncPlayerPreLoginEvent#disallow(Result, String)`。
> 构建时也特意编译到 `spigot-api` 而不是 `paper-api`——这样只要有人误用 Paper 独有 API，
> **编译阶段**就会失败，不会等到玩家进服才发现。

---

## 一、它解决了什么

老办法（MCSManager 下发命令）的问题：

| 问题 | 后果 |
| --- | --- |
| 网站要能访问 MCSManager | MCSManager 一改地址/密钥/面板升级，白名单就发不下去 |
| 玩家绑定了但命令没发成功 | 网站显示"绑定成功"，玩家进服发现自己是空气 |
| 玩家得等原版白名单生效 | 改完要等下一次心跳或者手动 `/whitelist reload` |

插件办法：

- 玩家在网站绑定 → 60 秒内（多数情况几秒内，因为登录时还会现查一次）就能进服；
- 网站和服务器之间**只有服务器发起的出站请求**，你不需要在 MC 服务器上开任何入站端口；
- 网站挂了也不影响已经进过的老玩家（插件本地有名单缓存，还落盘了，重启都在）；
- 网站这边不再需要 MCSManager，`OUT_SERVER` 那个"开发模式开关"也可以关掉了。

---

## 二、准备：先编出 jar

插件源码在 `mc-plugins/whitelist/`（Java，Gradle 工程）。

需要 **JDK 21**（Paper 1.21 要求 Java 21 运行；插件也按 21 编译）。

```powershell
cd mc-plugins\whitelist
$env:JAVA_HOME = "C:\Program Files\Java\jdk-21"
.\gradlew.bat jar
```

产物：`mc-plugins\whitelist\build\libs\NPWLWhitelist-0.0.2-beta.1.jar`

> 用 IntelliJ IDEA 的话：打开 `mc-plugins\whitelist` 这个目录当项目，右侧 Gradle 面板 →
> Tasks → build → `jar`，效果一样。
>
> 第一次构建会从 `repo.papermc.io` 下载 paper-api，网络慢的话要等几分钟；
> 网上有些教程让你改 `gradle-wrapper.properties` 里的 Gradle 版本，
> 本机已有 Gradle 8.14.3 缓存，所以这里直接用 8.14.3，不用再下 130MB。

---

## 三、网站这边：加一把 Key

在网站的 `.env` 里加一行（Key 自己生成，别用别人给的、别写进代码）：

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

```dotenv
PLUGIN_API_KEY=把上面生成的那串原样填进来
```

- 填了它就自动进入**插件模式**（`WHITELIST_MODE=plugin`），改 MC ID 时不再调 MCSManager。
- 想强制指定就写 `WHITELIST_MODE=plugin` 或 `WHITELIST_MODE=mcsm`。
- `OUT_SERVER` 在插件模式下不起作用了，可以改成 `False`（不改也没影响，只是日志会提示一句）。

重启网站后，日志里应该能看到：

```
MC 插件接口已启用：地址 =https://你的域名/api/plugin/v1，插件用 Authorization: Bearer <PLUGIN_API_KEY> 访问
```

自己的电脑上可以先用 curl 验一把（把域名和 Key 换掉）：

```bash
curl -H "Authorization: Bearer 你的Key" https://account.example.com/api/plugin/v1/ping
# 期望：OK 2026-10-19T22:10:00+08:00 1

curl -H "Authorization: Bearer 你的Key" https://account.example.com/api/plugin/v1/whitelist
# 期望：几行 # 注释 + 一行一个 MC ID
```

没有 Key 或者 Key 不对：返回 401 并在网站日志里留一条 `AUDIT 插件接口鉴权失败`。

---

## 四、服务器这边：装插件 + 改配置

1. 把 `NPWLWhitelist-0.0.2-beta.1.jar` 丢进服务器的 `plugins/` 目录；
2. 启动一次服务端（插件会自动生成 `plugins/NPWLWhitelist/config.yml`），然后停掉；
3. 打开那个 `config.yml`，**至少要改两处**：

```yaml
site:
  url: "https://account.example.com"      # 你的网站地址，结尾不要带斜杠
  api-key: "网站 .env 里的 PLUGIN_API_KEY 原样抄过来"
  timeout-seconds: 5
  allow-insecure-http: false              # 线上必须是 false
```

4. 重启服务端。控制台应该出现：

```
========== NPWL 白名单插件 ==========
账号站      : https://account.example.com
本地名单    : 35 人（手动放行 0 / 手动封禁 0）
同步间隔    : 60 秒，登录即时查询：开，保留上次名单：是
```

看到 `本地名单: 35 人` 而且数字和网站后台对得上，就说明通了。

### 从旧版 `FallenLeavesWhitelist` 升级

- 插件名已改为 `NPWLWhitelist`，数据目录是 `plugins/NPWLWhitelist/`。**先移除旧 jar**，不要两个同时装。
- 首次启动时如果新目录没有 `config.yml`，插件会自动从 `plugins/FallenLeavesWhitelist/` 复制
  `config.yml`、`manual-allow.txt`、`manual-deny.txt`、`last-known-whitelist.txt`。旧目录会保留，确认迁移成功后可手动删除。
- 命令权限从 `flwhitelist.admin` 改为 `npwlwhitelist.admin`（默认 OP）； LuckPerms 等只授权给非 OP 的服主需要补新节点。
- 网站 `.env` 的 `PLUGIN_API_KEY`、`/api/plugin/v1/*` 接口和协议头 `FLWHITELIST 1` 都保持不变，不用改网站端。

### 配置项都是什么意思

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `site.url` | 模板示例 `account.example.com` | 你的网站根地址，别带结尾斜杠；**上线必须改成自己的域名** |
| `site.api-key` | 空 | 网站的 `PLUGIN_API_KEY`，不一致插件就禁用自己 |
| `site.timeout-seconds` | 5 | 单次请求超时，网络差可以给到 10（同步是异步的，不会卡主线程） |
| `site.allow-insecure-http` | false | 只在本机调试（`http://127.0.0.1:5001`）时打开 |
| `site.server-name` | 空 | 后台「插件在线」里显示的名字，多台服务器时建议填 |
| `sync.interval-seconds` | 60 | 多久拉一次整张名单 |
| `sync.on-startup` | true | 启动就拉一次（关掉的话刚启动那一分钟没人能进） |
| `sync.retry-seconds` | 15 | 拉取失败后多久重试 |
| `join.check-on-join` | true | 缓存里没这个人时，当场去网站问一次 |
| `join.keep-last-known-list` | true | 保留上次成功拉到的名单（落盘），网站挂了老玩家也能进 |
| `join.allow-when-empty` | false | 连缓存都没有（首次启动就断网）时是否全放行 |
| `messages.denied` | 见文件 | 没绑定时给玩家看的话，支持 `&` 颜色代码 |
| `messages.denied-site-down` | 见文件 | 连不上网站时的提示 |
| `messages.denied-manual` | 见文件 | 被 `/fl deny` 挡掉时的提示 |

改完不用重启：控制台执行 `/fl reload`。

---

## 五、玩家会看到什么

没绑定 MC ID 的玩家进服会被拦下，客户端显示：

```
你还没有开通白名单
请先到 https://account.example.com 绑定你的 MC ID
绑定后一般 1 分钟内生效，可以直接重新进服
```

文案就在 `config.yml` 的 `messages.denied` 里，随便改（`%url%` 会自动替换成 `site.url`）。

---

## 六、管理命令（`/fl`）

控制台和游戏里都能用；游戏里需要 `npwlwhitelist.admin` 权限（默认 OP）。

| 命令 | 作用 |
| --- | --- |
| `/fl status` | 同步状态、名单人数、上次错误——**出问题先看这个** |
| `/fl sync` | 立刻拉一次名单（不等下一轮） |
| `/fl list [页码]` | 看当前名单里都有谁（每页 20 人） |
| `/fl allow <名字>` | 手动放行（网站挂了也能进，**这就是你要的本地后门**） |
| `/fl unallow <名字>` | 取消手动放行 |
| `/fl deny <名字>` | 手动封禁（哪怕网站在名单里也进不来，在线会直接被踢） |
| `/fl undeny <名字>` | 取消手动封禁 |
| `/fl reload` | 重读 `config.yml` |

手动名单存在 `plugins/NPWLWhitelist/manual-allow.txt` / `manual-deny.txt`，一行一个名字，重启不丢。

### 紧急情况怎么处理

- **网站挂了，新玩家进不来**：`/fl allow 玩家名`，立刻生效。
- **网站挂了，老玩家也进不来**：说明 `join.keep-last-known-list` 被关掉了，或者本地缓存文件被删了。
  打开配置里的开关再 `/fl reload`；名单文件在 `last-known-whitelist.txt`。
- **误封了人**：`/fl deny` 加的人用 `/fl undeny` 解；网站里删了绑定的人要等他下次同步。
- **插件整个失效想临时恢复原版白名单**：停掉插件、用原版 `whitelist.json` 顶着。
  插件不修改原版 `whitelist.json`，但两套规则会**同时生效**：启用插件时请把服务端
  `white-list=false`，否则没进原版白名单的人可能先被原版英文提示拦下。

---

## 七、故障排查

| 现象 | 先看什么 |
| --- | --- |
| 所有玩家都被拦 | `/fl status`：是不是显示"插件未启用"？大概率 `api-key` 没填/填错/太短 |
| `同步失败：API Key 不对（HTTP 401）` | 网站 `.env` 的 `PLUGIN_API_KEY` 和插件 `config.yml` 的 `api-key` 不是同一个 |
| `同步失败：接口不存在（HTTP 404）` | `site.url` 填错，或者网站还是旧版本（没有 `/api/plugin/v1/` 接口） |
| `连不上账号站` | MC 服务器能不能出网？`site.url` 是 https 还是 http？网站是不是在重启？ |
| 网站改了绑定，玩家一分钟了还进不去 | `/fl sync` 手动拉一次；还不行看 `/fl status` 的"上次同步"时间 |
| 刚绑完立刻进服被踢 | 正常情况下 `join.check-on-join: true` 会当场放行；如果关了，等下一次同步 |
| 中文提示在游戏里是乱码 | 服务端启动参数加 `-Dfile.encoding=UTF-8`（Paper 一般默认就是 UTF-8） |

---

## 八、附录：网站接口协议（给以后维护的人看）

给插件用的接口都在 `/api/plugin/v1/` 下，**纯文本**（不是 JSON），这样插件不用带任何第三方库。
鉴权统一是请求头：

```
Authorization: Bearer <PLUGIN_API_KEY>
```

| 接口 | 说明 |
| --- | --- |
| `GET /api/plugin/v1/ping` | 返回 `OK <ISO时间> <协议版本>`，用来验地址和 Key |
| `GET /api/plugin/v1/whitelist` | 整张名单 |
| `GET /api/plugin/v1/check?name=<MC名>` | 查单个玩家 |
| `POST /api/plugin/v1/heartbeat` | 心跳（表单 `name` / `version` / `online`），返回 `OK` |

`/whitelist` 的响应长这样（`#` 开头是注释，插件会跳过）：

```
# FLWHITELIST 1
# rev=6f1c2a9d0b3e4f57
# count=2
# generated=2026-10-19T22:10:00+08:00
Layson
Notch
```

- 名单是**所有未封禁用户里 `mc_id1` / `mc_id2` 非空的值**，按名字排序（保证同样的数据输出一致）。
  后台把账号封禁后，其 MC ID 会从下次名单和 `/check` 结果里消失。**解封不会恢复旧绑定**：
  当前实现会在解封时清空该账号的所有 MC ID，玩家需要重新绑定。
- `# rev=` 是这张名单的指纹（对名字列表算的哈希）。插件**主要靠它判断"名单变没变"**：
  rev 和上次一样就跳过，不重写缓存、不打日志。
- 响应头也带 `ETag: "<rev>"`；插件会顺带发 `If-None-Match`，名单没变时服务器回 **304 空响应**。
  但插件**不依赖 304**——因为有的反向代理会把 `If-None-Match` 吃掉（实测 nginx 就出现过这种情况），
  只靠 304 的话插件会每分钟空转一次、重复写盘+刷日志。rev 比对是兜底。

`/check` 的响应是两行：

```
ALLOW
Layson
```

或者

```
DENY
MC ID NotInList 还没有绑定到任何账号，请先到网站绑定
```

错误响应（第一行以 `ERR` 开头）：

| 状态码 | 含义 |
| --- | --- |
| 400 | 参数不对（比如 MC ID 格式非法） |
| 401 | Key 不对 |
| 429 | 请求太频繁（每 IP 每分钟有上限） |
| 503 | 网站没配 `PLUGIN_API_KEY`，插件接口整体关闭 |

### 安全上的几个约定

- Key 存在环境变量里，不落数据库；比较用 `hmac.compare_digest`，避免计时攻击。
- 所有接口限流（每 IP 每分钟），防止有人拿它当名单爆破入口。
- 鉴权失败会写审计日志：`AUDIT 插件接口鉴权失败 | ...`
- 心跳会写进 `plugin_heartbeat` 表，后台「插件在线」页面能看到每台服务器最后一次联系网站的时间。
- 接口只读：插件**不能**通过 API 改名单，改名单只能走网站页面或 `/admin`。这样 Key 泄露的
  后果只是"别人知道你有哪些玩家"，而不是"别人能给自己加白名单"。
