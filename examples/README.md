# 示例：第三方应用怎么接落叶飘零的账号登录

这里有一个**能直接跑起来**的示例 —— 一个没有注册功能的"迷你论坛"，
它把登录完全交给落叶飘零。全部代码就在 [demo_client.py](demo_client.py) 一个文件里（约 300 行）。

---

## 跑起来（先登记一个示例客户端）

**示例不会自动往你的数据库里登记 client_id。** 先在落叶飘零后台建一个应用：

1. 用管理员登录 → `/admin` →「第三方应用」→「新建应用」；
2. 选**公开客户端**（PKCE，本地示例不需要 `client_secret`）；
3. 回调地址填 `http://localhost:8080/callback`；
4. 权限勾 `profile` 和 `minecraft`，创建后复制 `client_id`。

```powershell
# 终端 A：启动落叶飘零本体（默认 5000 端口）
.\.venv\Scripts\python.exe -m npwl

# 终端 B：把 client_id 换成你在后台建的那个，启动示例客户端（8080 端口）
$env:WHITELIST_BASE = 'http://localhost:5000'
$env:DEMO_CLIENT_ID = '后台新建应用得到的 client_id'
$env:DEMO_REDIRECT_URI = 'http://localhost:8080/callback'
$env:DEMO_SCOPE = 'profile minecraft'
.\.venv\Scripts\python.exe examples\demo_client.py

# 浏览器打开示例站
#    http://localhost:8080
```

主站 `.env` 要配好 Turnstile（本地真密钥的域名白名单包含 `localhost`）；只做本机自动化测试时，
才临时用 `TURNSTILE_DISABLED=true`。不要把这个开关带到线上。

`demo_client.py` 代码里其实还留着一个默认 `client_id` 和 `http://localhost:5000/callback` 的默认回调，
但**新库/别人的部署不会自动有那条应用记录**，默认回调端口也和示例的 8080 对不上。
所以实际跑本地示例时以上面的环境变量为准，不要指望省略配置就能跑。

> ### ⚠️ 别用 PyCharm 的 "Flask server" 运行配置启动示例
>
> PyCharm 的 Flask 运行配置本质是 `flask run`，**默认端口是 5000**，会和落叶飘零主站撞车。
> Windows 又允许多个进程绑定同一端口（先绑的那个继续收流量），结果就是：
> **打开 `localhost:5000` 却看到迷你论坛**。
>
> 正确做法：用普通 Python 运行配置跑 `examples/demo_client.py`（它自己监听 8080），
> 或者在 Flask 配置里把端口改成 8080。
> 示例在收到第一个请求时也会检查端口，跑在 5000 上会在控制台打醒目警告。

点"用落叶飘零账号登录" → 跳到落叶飘零的登录页 → 登录 → 出现授权页 → 点"同意授权"
→ 回到示例站，页面显示你的用户名、绑定的 MC ID、拿到的权限范围。

登录后还有两个按钮：

- **刷新令牌（演示轮换）**：调 `/oauth/token` 用 refresh_token 换新令牌，旧的立刻作废
- **退出登录 + 取消授权**：调 `/oauth/revoke` 把这个应用拿到的令牌作废

> "取消授权"还有另一个入口：登录落叶飘零首页，页面下方的 **「授权管理」** 分区，
> 列出了哪些应用拿到了你的授权，每一条后面都有 **"取消授权"** 按钮。
> 这张卡片在没有任何授权时也会显示（带空状态提示），所以不会找不到。

**取消授权之后会发生什么？** 你是可以自己试的：

1. 在示例站登录
2. 去落叶飘零首页，在「授权管理」里点"取消授权"
3. 回示例站刷新页面或点"刷新令牌"

这时示例站会显示一段说明（"落叶飘零那边已经取消了这次授权…请重新登录"），
而不是把服务器返回的 `{"error":"invalid_grant"}` 直接糊在你脸上。

这背后是 OAuth 里很容易踩的一个坑：**刷新令牌失败不一定是服务器出错**。
`invalid_grant` / `invalid_token` 基本都意味着"授权没了"，客户端该做的是
清掉本地令牌、请用户重新授权，而不是重试或报错。示例里这几处都有注释：
`is_grant_invalid()` / `token_error_text()` / `clear_login()`。

> ### ⚠️ 地址统一用 `localhost`，不要和 `127.0.0.1` 混用
>
> 1. 回调地址是**精确匹配**的，`localhost` 和 `127.0.0.1` 在 OAuth 眼里是两个不同的地址；
> 2. Turnstile 的域名白名单也要包含你访问的本地主机名。主站 `.env` 里请写 `TURNSTILE_HOSTNAMES=localhost`
>    （这是本地开发配置，生产记得换成真实域名）。
>
> 所以示例里的本机地址都按 `localhost` 填写。主站没配 Turnstile 密钥会直接拒绝登录；
> 只做本机自动化测试可临时 `TURNSTILE_DISABLED=true`。

---

## 这个示例的 client_id 不是自动创建的

旧版文档说“已经帮你登记好了”，但**应用记录只存在于作者当时那个数据库**，部署包不会带 `instance/users.db`，
新库更不会自动建。以当前 `demo_client.py` 代码为例，它内置的默认值是：

| 项 | 代码默认值 | 说明 |
|---|---|---|
| `DEMO_CLIENT_ID` | `your-client-id` | 你的库里基本不会有这一条；请在后台新建，或设置成已存在的记录 |
| `DEMO_REDIRECT_URI` | `http://localhost:5000/callback` | 与示例监听端口 8080 不一致，本地运行务必覆盖为 `http://localhost:8080/callback` |
| `WHITELIST_BASE` | `https://account.example.com` | 本地联调要改成 `http://localhost:5000` |

用后台创建并设置环境变量后就能跑。用完想删掉它：

```powershell
# 先看列表找到它（也可以直接在后台「第三方应用」里删除）
.\.venv\Scripts\python.exe tools\manage_oauth_client.py list

# 然后删掉（把 client_id 换成你自己的）
.\.venv\Scripts\python.exe tools\manage_oauth_client.py delete <你的client_id>
```

---

## 想改成自己的配置

全部通过环境变量覆盖，不用改代码：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DEMO_CLIENT_ID` | `your-client-id` | 代码里的示例值；新库不会自动登记它，本地请换成自己在后台建的应用 |
| `DEMO_CLIENT_SECRET` | 空 | 保密客户端填这个；留空就是公开客户端（走 PKCE） |
| `DEMO_REDIRECT_URI` | `http://localhost:5000/callback` | **必须覆盖**成和登记的一字不差；配示例的 8080 端口时写 `http://localhost:8080/callback` |
| `DEMO_SCOPE` | `profile minecraft` | 空格分隔，想要邮箱就加 `email` |
| `WHITELIST_BASE` | `https://account.example.com` | 落叶飘零的地址；本地联调要覆盖为 `http://localhost:5000`，线上换成你的域名 |
| `DEMO_SECRET_KEY` | 每次随机 | 示例站自己的 session 密钥 |

比如要看邮箱：

```powershell
$env:DEMO_SCOPE='profile email minecraft'
.\.venv\Scripts\python.exe examples\demo_client.py
```

---

## 换成保密客户端（真实论坛应该这么配）

公开客户端（现在的默认）没有 `client_secret`，因为它跑在用户浏览器能碰到的地方，藏不住。
但如果你的应用是**服务端渲染的论坛**，令牌交换发生在你自己服务器上，就应该用保密客户端：

```powershell
# 1) 登记一个保密客户端：后台「第三方应用」里不勾公开客户端；或命令行：
.\.venv\Scripts\python.exe tools\manage_oauth_client.py create `
    --name "我的论坛" `
    --redirect-uri https://bbs.example.com/oauth/callback `
    --scope profile,email,minecraft
# 记下输出的 client_id 和 client_secret

# 2) 用这套配置启动示例
$env:DEMO_CLIENT_ID='刚才的client_id'
$env:DEMO_CLIENT_SECRET='刚才的client_secret'
$env:DEMO_REDIRECT_URI='https://bbs.example.com/oauth/callback'
$env:WHITELIST_BASE='https://你的落叶飘零域名'
.\.venv\Scripts\python.exe examples\demo_client.py
```

`demo_client.py` 会检测到 `DEMO_CLIENT_SECRET` 不为空，自动改用 HTTP Basic 传密钥
（同时 PKCE 也照样带着，多一层保险）。

### 回调地址写错了/想加一个怎么办

不用删了重建（那样 client_id 会变，对方配置全废），直接改：

```powershell
.\.venv\Scripts\python.exe tools\manage_oauth_client.py set-redirect <client_id> `
    --redirect-uri http://localhost:8080/callback `
    --redirect-uri https://bbs.example.com/oauth/callback
```

注意 `set-redirect` 是**整体替换**，要把想保留的地址一起写上。

---

## 代码里最值得抄的四处

1. **`/login`**：生成 `state` 和 PKCE 的 `code_verifier`，把 `code_challenge` 一起放进授权 URL
2. **`/callback` 里的 `state` 校验**：不校验的话，别人能构造链接把受害者登录到黑客的账号上
3. **换令牌必须在服务端做**：`client_secret` 绝不能出现在前端
4. **刷新后要存新的 refresh_token**：每次刷新都会把旧的那对作废

（这几个文件本身就是活教材：[demo_client.py](demo_client.py) 里都有注释。）

---

## 一个本地开发的坑（我在示例里踩过）

两个应用都跑在 `localhost` 上，而 **cookie 是按域名共享的、不看端口**。
如果两边都用默认的 session cookie 名（`session`），后一个会把前一个的覆盖掉。

所以示例里加了一行：

```python
app.config['SESSION_COOKIE_NAME'] = 'demo_session'
```

你自己接的时候也记得改一下，否则本地调试会出现"登录了又像没登录"的诡异现象。

---

## 想看更细的协议说明？

- 完整参数、curl 例子、错误码对照：[../docs/oauth.md](../docs/oauth.md)
- 服务端实现：[../src/npwl/app.py](../src/npwl/app.py) 里搜 `OAuth 2.0 授权服务器`
- 登记应用的工具：[../tools/manage_oauth_client.py](../tools/manage_oauth_client.py)
