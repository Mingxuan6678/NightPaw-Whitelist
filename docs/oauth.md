# OAuth 2.0 接入指南

这份文档是给**第三方应用开发者**看的（论坛、QQ 机器人、面板、自己写的小工具）。
读完你应该能实现"用落叶飘零账号登录"。

> 如果你是服务器管理员，只需要看第 1 节；怎么创建应用在第 1 节最后。

---

## 0. 三十秒理解这套东西

```
玩家浏览器            第三方应用               落叶飘零
    │                     │                      │
    │ 点"用落叶飘零登录"   │                      │
    │────────────────────>│                      │
    │  302 到 /oauth/authorize?client_id=...     │
    │<────────────────────│                      │
    │──────────────────────────────────────────> │ 玩家看到"授权页"
    │                                             │ 点"同意"
    │ <──── 302 回 redirect_uri?code=abc ──────── │
    │────────────────────>│                      │
    │                     │ POST /oauth/token    │
    │                     │ (code + secret)      │
    │                     │─────────────────────>│
    │                     │ <── access_token ────│
    │                     │ GET /oauth/userinfo  │
    │                     │ (Bearer access_token)│
    │                     │─────────────────────>│
    │                     │ <── {用户名, MC ID} ─│
    │ <───── 你已登录 ─────│                      │
```

关键点：**第三方应用永远拿不到玩家的密码**。它只拿到一个令牌，而且玩家随时能撤销。

---

## 1. 登记你的应用（需要服务器管理员操作）

落叶飘零**不允许第三方自助注册应用**（否则谁都能伪造一个登录页钓鱼）。登记必须由站点管理员完成。
现在有两种方式，用的是同一张表：

### 1.1 后台页面（推荐）

用管理员账号登录站点 → `/admin` →「第三方应用」→ 右上「新建应用」：

1. 填应用名（会显示在玩家的授权页上）；
2. 回调地址一行一个，必须和代码里用的一字不差；
3. 勾选允许申请的 scope；
4. 选择保密客户端（有 `client_secret`）或公开客户端（纯前端/桌面程序，必须 PKCE）；
5. 创建成功后，页面顶部把 `client_id` 和 `client_secret` **只显示这一次**，旁边有复制按钮。
   刷新后页面不再显示明文，数据库里只有哈希；丢了只能在同页「换新密钥」。

同一页还能改回调地址、换密钥、停用/启用、删除应用。截图见
[后台第三方应用页](preview/admin-oauth-apps.png)。

### 1.2 命令行（脚本化 / 批量时用）

在服务器项目目录执行：

```powershell
# 进项目目录，用项目自己的虚拟环境
.\.venv\Scripts\python.exe tools\manage_oauth_client.py create `
    --name "落叶飘零论坛" `
    --redirect-uri https://bbs.example.com/oauth/callback `
    --scope profile,email,minecraft
```

会输出 `client_id` 和 `client_secret`。**secret 只显示这一次**，丢了只能重新生成（后台或 `rotate-secret`）。

- `--redirect-uri` 可以写多个（`--redirect-uri` 重复写），必须和代码里用的**一字不差**
- `--scope` 决定这个应用最多能要哪些权限（见第 5 节）
- 纯前端 / 桌面程序（藏不住 secret）加 `--public`，此时没有 secret，但**必须用 PKCE**

其他管理命令：

```powershell
# 看所有应用
.\.venv\Scripts\python.exe tools\manage_oauth_client.py list
# 换密钥（旧密钥立即失效）
.\.venv\Scripts\python.exe tools\manage_oauth_client.py rotate-secret <client_id>
# 停用（保留记录，令牌全部失效）
.\.venv\Scripts\python.exe tools\manage_oauth_client.py revoke <client_id>
# 彻底删除
.\.venv\Scripts\python.exe tools\manage_oauth_client.py delete <client_id>
```

`/admin` →「第三方应用」和命令行是同一份数据；后台早就可以新建应用，旧的“后台只能看不能建”说法已作废。

---

## 2. 端点一览

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/.well-known/oauth-authorization-server` | 自动发现所有端点（RFC 8414） |
| GET | `/oauth/authorize` | 授权页，把玩家导到这里 |
| POST | `/oauth/authorize` | 授权页表单提交（玩家点同意），由页面自己提交，第三方不用管 |
| POST | `/oauth/token` | 用授权码换令牌 / 用刷新令牌换新令牌 |
| GET | `/oauth/userinfo` | 用访问令牌读玩家资料 |
| POST | `/oauth/revoke` | 撤销令牌（RFC 7009） |
| POST | `/oauth/introspect` | 校验令牌是否有效（RFC 7662） |

授权服务器地址填你的站点根地址，例如 `https://wly.example.com`。
建议在 `.env` 里配置 `OAUTH_ISSUER=https://wly.example.com`，
否则元数据里的 issuer 会按请求推断，被代理改写时可能不一致。

> **已知问题**：元数据的 `service_documentation` 目前仍指向站点的 `/docs/oauth`，但 Flask 没有提供这个路由，
> 线上访问它是 404。开发者请看本文件（由管理员提供）而不是那个链接；改掉这个字段是待办。

---

## 3. 完整流程（保密客户端，有 client_secret）

### 3.1 把玩家导到授权页

```
https://wly.example.com/oauth/authorize
  ?response_type=code
  &client_id=你登记得到的ID
  &redirect_uri=https%3A%2F%2Fbbs.example.com%2Foauth%2Fcallback
  &scope=profile%20email%20minecraft
  &state=一个随机字符串
```

参数说明：

| 参数 | 必须 | 说明 |
|---|---|---|
| `response_type` | ✅ | 固定写 `code`（本服务不支持 implicit 流程） |
| `client_id` | ✅ | 登记时拿到的 |
| `redirect_uri` | ✅ | 必须和登记的一字不差，否则直接报错 |
| `scope` | 建议 | 空格分隔，不传默认 `profile` |
| `state` | **强烈建议** | 随机串，回调时原样带回，用来防 CSRF/串号 |
| `code_challenge` | 公开客户端必须 | PKCE，见第 4 节 |
| `code_challenge_method` | 配合上面 | **公开客户端必须用 `S256`**。保密客户端可以不用 PKCE（不推荐），要用也只建议 `S256`；`plain` 会把校验值暴露在 URL 里，公开客户端已强制禁止 |

玩家如果没登录，会先跳到登录页，登录后**自动回到这个授权页**，不会丢参数。
如果玩家的登录状态已经闲置超过 30 分钟，也会重新走一次登录——授权属于敏感操作，
不沿用过期会话。

### 3.2 回调里拿授权码

玩家点"同意授权"后，浏览器会被跳到：

```
https://bbs.example.com/oauth/callback?code=RsK1...&state=你传的那个state
```

先校验 `state` 和你之前发出去的一致，再继续。如果玩家点了拒绝，会收到：

```
https://bbs.example.com/oauth/callback?error=access_denied&state=...
```

### 3.3 用授权码换令牌（服务端，别在前端做）

```bash
curl -s -X POST https://wly.example.com/oauth/token \
  -u "$CLIENT_ID:$CLIENT_SECRET" \
  -d grant_type=authorization_code \
  -d code="$CODE" \
  -d redirect_uri=https://bbs.example.com/oauth/callback
```

成功返回：

```json
{
  "access_token": "2wXj...",
  "token_type": "Bearer",
  "expires_in": 3600,
  "refresh_token": "Lk9d...",
  "scope": "profile email minecraft"
}
```

注意：

- 授权码 **5 分钟内有效，且只能用一次**。重复使用会被判定为泄漏，
  这条授权已发出的令牌会**全部作废**（这是规范要求，不是 bug）。
- `access_token` 有效期 1 小时，`refresh_token` 30 天。
- 服务端可以用 HTTP Basic（`-u`）传密钥，也可以把 `client_id` / `client_secret` 放在表单里。

### 3.4 读玩家资料

```bash
curl -s https://wly.example.com/oauth/userinfo \
  -H "Authorization: Bearer $ACCESS_TOKEN"
```

```json
{
  "sub": "12",
  "preferred_username": "Layson",
  "name": "Layson",
  "scope": "profile email minecraft",
  "email": "layson@example.com",
  "email_verified": true,
  "mc_ids": ["layson", "layson2"]
}
```

**用 `sub` 当你在自己数据库里的外键**，不要用用户名（用户名以后可能允许改）。
`email` 只在 scope 含 `email` 时返回，`mc_ids` 只在含 `minecraft` 时返回。

### 3.5 刷新令牌（access_token 过期后）

```bash
curl -s -X POST https://wly.example.com/oauth/token \
  -u "$CLIENT_ID:$CLIENT_SECRET" \
  -d grant_type=refresh_token \
  -d refresh_token="$REFRESH_TOKEN"
```

每次刷新都会拿到**新的 access + 新的 refresh**，旧的这一对立刻失效（令牌轮换）。
所以刷新时一定要把新的 `refresh_token` 存回数据库，别还留着旧的。

> **玩家取消授权之后，刷新一定会失败**，返回：
>
> ```json
> {"error": "invalid_grant", "error_description": "refresh_token 已被撤销"}
> ```
>
> 这不是 bug，而是授权被取消的正常结果。正确做法是：**清掉本地保存的令牌，
> 引导用户重新走一次授权**。不要把它当成"服务器抽风"去重试——重试永远失败。
>
> 同理，`/oauth/userinfo` 这时会返回 `401 invalid_token`，也应该按"需要重新授权"处理。

### 3.6 撤销 / 退出登录

```bash
curl -s -X POST https://wly.example.com/oauth/revoke \
  -u "$CLIENT_ID:$CLIENT_SECRET" \
  -d token="$REFRESH_TOKEN"
```

撤销其中任何一个令牌，**同一次授权的全部令牌一起失效**（相当于"把我这个应用的访问权全收回"）。
玩家也可以自己在落叶飘零首页的「授权管理」分区里点"取消授权"，效果一样。

**一个应用对玩家只有一条授权。** 玩家每次登录都会重新走一遍授权流程，但不会在"授权管理"里
多出一条：再次授权复用原来那条记录（时间更新为最近一次），同时**作废上一次登录发出去的令牌**。
所以：

- 同一时间只有最近一次登录的令牌可用（一个应用一个活会话），旧令牌调 userinfo 会拿到 401；
- 玩家列表里一个应用只有一行，点一次"取消授权"就撤销这个应用的全部令牌；
- 刷新令牌（`grant_type=refresh_token`）仍然正常轮换，轮换后旧的 access_token / refresh_token 立即失效。

如果你的应用需要"多个会话同时在线"，告诉我，我可以改成每个会话一对独立令牌。

---

## 4. 公开客户端（纯前端 / 桌面程序）必须用 PKCE

后台创建时勾选「公开客户端」（或命令行加 `--public`）的应用没有 `client_secret`，
必须用 PKCE 防止授权码被截走后直接被换令牌。

```javascript
// 1) 生成 code_verifier（43~128 个随机字符），存进 sessionStorage / 内存
function randomVerifier(len = 64) {
  const bytes = new Uint8Array(len);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, b => ('0' + b.toString(16)).slice(-2)).join('').slice(0, len);
}

// 2) 算出 code_challenge = base64url(sha256(verifier))
async function challengeOf(verifier) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return btoa(String.fromCharCode(...new Uint8Array(digest)))
    .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

const verifier = randomVerifier();
sessionStorage.setItem('pkce_verifier', verifier);

// 3) 跳转授权页，带上 code_challenge
location.href = 'https://wly.example.com/oauth/authorize'
  + '?response_type=code'
  + '&client_id=你的公开client_id'
  + '&redirect_uri=' + encodeURIComponent('http://localhost:8080/callback')
  + '&scope=' + encodeURIComponent('profile')
  + '&state=' + encodeURIComponent(state)
  + '&code_challenge=' + await challengeOf(verifier)
  + '&code_challenge_method=S256';
```

换令牌时把 `code_verifier` 一起交上去（注意：公开客户端**不带** `client_secret`）：

```bash
curl -s -X POST https://wly.example.com/oauth/token \
  -d grant_type=authorization_code \
  -d code="$CODE" \
  -d redirect_uri=http://localhost:8080/callback \
  -d client_id=你的公开client_id \
  -d code_verifier="$VERIFIER"
```

---

## 5. 权限范围（scope）

| scope | 能读到什么 | 说明 |
|---|---|---|
| `profile` | `sub`、`preferred_username`、`name` | 默认权限，任何应用都需要 |
| `email` | 额外返回 `email`、`email_verified` | 请只在真的需要联系玩家时要 |
| `minecraft` | 额外返回 `mc_ids`（最多 2 个） | 论坛想显示"你的 MC ID"时才要 |

申请应用时用 `--scope` 限定这个应用**最多**能要哪些；
玩家授权时看到的是被申请的那几个，可以拒绝。

---

## 6. 错误码

授权页（`/oauth/authorize`）出错时会显示一个页面，告诉你是哪个参数不对：

| 提示 | 原因 |
|---|---|
| client_id 不存在，或该应用已被停用 | `client_id` 写错，或管理员 `revoke` 了 |
| redirect_uri 与该应用登记的地址不一致 | 多一个斜杠、http/https 不一致、端口不一致都会报这个 |
| 不支持的 response_type | 只支持 `code` |
| 公开客户端必须使用 PKCE | `--public` 创建的应用没带 `code_challenge` |
| 该应用没有 xxx 的权限 | 申请了登记时没给的 scope |

令牌端点（`/oauth/token`）返回 JSON：

| error | 含义 |
|---|---|
| `invalid_client` | client_id/secret 不对（HTTP 401） |
| `invalid_grant` | 授权码或刷新令牌无效、过期、已用过、redirect_uri 不符、PKCE 不匹配 |
| `invalid_scope` | 刷新时想扩大权限（不允许） |
| `unsupported_grant_type` | 只支持 `authorization_code` 和 `refresh_token` |
| `temporarily_unavailable` | 请求太频繁（每个 IP 每分钟 60 次），稍后重试 |

`/oauth/userinfo` 用 HTTP 401 + `WWW-Authenticate: Bearer error="invalid_token"` 表示令牌不可用。

---

## 7. 安全守则（别偷懒）

1. **`client_secret` 只能待在你服务器的环境变量里**，绝不能塞进前端 JS、别提交到 git。
2. **永远校验 `state`**：不然别人可以构造一个链接，把受害者登录到你控制的账号上。
3. **换令牌的请求必须从服务端发出**（公开客户端除外，那种情况请用 PKCE）。
4. **`redirect_uri` 精确匹配**：落叶飘零这边就是这么做的，你自己的回调也要校验来源。
5. **线上必须 HTTPS**：授权码走明文 HTTP 会被中间人截走。
6. 别把 `access_token` 放进 URL 参数（会进浏览器历史、代理日志），放 `Authorization` 头里。
7. 玩家取消授权后，你的令牌会立刻失效——请处理好 401，引导用户重新授权。

---

## 8. 我自己要先测一下怎么办（本地）

> **地址一律用 `localhost`，不要用 `127.0.0.1`。**
> `redirect_uri` 是精确匹配，`localhost` 和 `127.0.0.1` 算两个不同地址；Turnstile 的域名白名单也要
> 包含你在用的本地主机名，或者只在本地自动化测试时临时用 `TURNSTILE_DISABLED=true`。

最省事的做法是跑仓库里已经写好的示例。**示例不会自动登记 client_id**：先在后台新建一个公开客户端
（回调 `http://localhost:8080/callback`，scope 勾 `profile`、`minecraft`），然后按示例文档填环境变量：

```powershell
# 终端 A：本机主站（或已在运行的生产站，WHITELIST_BASE 填它的地址）
.\.venv\Scripts\python.exe app.py
# 终端 B：
$env:WHITELIST_BASE = 'http://localhost:5000'
$env:DEMO_CLIENT_ID = '刚才新建应用的 client_id'
$env:DEMO_REDIRECT_URI = 'http://localhost:8080/callback'
$env:DEMO_SCOPE = 'profile minecraft'
.\.venv\Scripts\python.exe examples\demo_client.py
# 浏览器打开 http://localhost:8080
```

示例代码里内置的 `client_id` 和默认回调不一定适用于你的库，别直接依赖。详见 [../examples/README.md](../examples/README.md)。

如果你想自己从零走一遍：

1. 用 `--public` 创建一个指向本机的小应用：

```powershell
.\.venv\Scripts\python.exe tools\manage_oauth_client.py create `
    --name "本地调试" --redirect-uri http://localhost:8080/callback --public --scope profile,minecraft
```

2. 启动项目：`.\.venv\Scripts\python.exe app.py`
3. 浏览器打开：
   ```
   http://localhost:5000/oauth/authorize?response_type=code&client_id=你的ID&redirect_uri=http%3A%2F%2Flocalhost%3A8080%2Fcallback&scope=profile%20minecraft&state=1
   ```
4. 登录、点同意，浏览器会跳到 `http://localhost:8080/callback?code=...`（这个端口没服务会打不开，正常，从地址栏把 code 复制出来）。
5. 用 curl 换令牌、调 userinfo。

回调地址写错了不用删了重建，用 `set-redirect` 改（client_id 不会变）：

```powershell
.\.venv\Scripts\python.exe tools\manage_oauth_client.py set-redirect <client_id> `
    --redirect-uri http://localhost:8080/callback
```

---

## 9. 现在这套东西**还没做**的事

写在这里免得你以后发现"怎么没有"：

- 没有面向第三方开发者的**自助应用控制台**（不能自己注册/管理应用）；管理员可用后台「第三方应用」页面或命令行
- 没有 **OIDC 的 id_token / JWT**，只发不透明令牌（对论坛登录够用；如果要接标准 OIDC 客户端，需要再加 JWT 签名）
- 不支持 `client_credentials`（机器对机器）、不支持 implicit
- 没有 `offline_access` 概念：refresh_token 是默认发的
- 玩家授权时没有"记住这个应用"，每次登录都要点一次同意
  （但同一个应用只会更新玩家的那一条授权记录，不会越点越多）
