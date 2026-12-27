# 文案与品牌自定义

不用改 Python 或 Jinja 模板，改这里就能换掉站点名称、标题、玩家端主要文案和邮件落款。

## 前端专用配置：根目录 `frontend.json`

只影响页面的设置全部集中在项目根目录的运行时 `frontend.json`，不再散落在 `.env` 里。这个实例配置文件**不入库**；首次 OOBE 会根据 [frontend.example.json](../frontend.example.json) 自动创建（后台「FRONTEND 设置」也能编辑）。
**首次安装时 OOBE 第一步的站名/英文名/描述/Logo/语言会写进 `server` 区**；OOBE 之后再改也只需编辑这个 JSON 并重启服务。

```json
{
  "server": {
    "name": "我的服务器",
    "name_en": "MyServer",
    "description": "白名单自助系统",
    "logo": "/static/images/my-logo.png",
    "language": "zh-CN"
  },
  "links": {
    "site_home": "https://example.com",
    "wiki": "https://example.com/wiki",
    "appeal": "https://example.com/appeal",
    "community": "https://qm.qq.com/q/xxxxxxxx",
    "docs": "https://example.com/docs",
    "support_email": "support@example.com"
  },
  "mascot": {
    "image": "/static/images/welcome-cat.png",
    "alt": "Layson_Q"
  },
  "rules_updated": "2026-10-26",
  "nav": [
    {"label": "首页", "href": "{site_home}"},
    {"label": "账号管理", "href": "/", "active_on": ["/", "/login", "/register"]},
    {"label": "手册", "href": "{wiki}", "new_tab": true, "hide_mobile": true}
  ]
}
```

| 分组 | 字段 |
|---|---|
| `server` | `name`（站名）、`name_en`（英文副标，可空）、`description`（首页标语，可空）、`logo`、`language`（语言文件名，不含 `.json`） |
| `links` | `site_home` / `wiki` / `appeal`、首页三入口的 `community` / `docs` / `support_email`（为空时入口显示“还没配置”，邮箱为空时回退 `FROM_EMAIL`） |
| `mascot`（可选） | 首页 Banner 的吉祥物：`image` 是图片路径/URL，`alt` 是替代文字。**默认不显示；省略、设为 `null` 或把 `image` 留空都不显示**。只有显式配置了非空 `image` 才出现。 |
| `rules_updated` | `/rules` 顶部的最后更新日期 |
| `nav` | 导航栏，按显示顺序写 `label` + `href`；详见下方 |

- `logo` 支持 `/static/...`、`data:` 或 `https://` 图片；留空用内置叶子 SVG。建议正方形透明底，显示尺寸 24–28px。
- `name` 不能为空；`name_en` / `description` 留空即隐藏。`brand` 文案文件里的站名会被这里的值覆盖。
- `.env` 里旧的 `SITE_NAME` / `SITE_NAME_EN` / `SITE_TAGLINE` / `SITE_LOGO` / `SITE_LANGUAGE` / `COMMUNITY_URL` / `DOCS_URL` / `SUPPORT_EMAIL` / `APPEAL_URL` / `SITE_HOME_URL` / `WIKI_URL` / `RULES_UPDATED` **已不再读取**，请把值搬到这里。启动日志会提示 `.env` 里残留了哪些旧键。

### 导航栏 `nav`

每个条目是 `{"label": "显示文字", "href": "链接"}`。`href` 可以使用以下占位符，由程序用 `links` 里的地址替换：
`{site_home}`、`{wiki}`、`{appeal}`、`{community}`、`{docs}`、`{support_email}`；也可以直接写 `/` 或完整 URL。

可选字段：

| 字段 | 作用 |
|---|---|
| `active_on` | 数组，例如 `["/", "/login"]`；当前路径在其中时高亮该项。不写时只有 `href` 恰好等于当前路径才高亮 |
| `new_tab` | `true` 时新标签页打开 |
| `hide_mobile` | `true` 时窄屏隐藏（原来 LittleSkin 的移动端处理） |

注意 `label` 是标准拼写，兼容误写成 `lable`；`nav` 是可选项：省略时用内置默认导航，**显式写 `"nav": []` 或 `"nav": null` 则不显示导航栏**。
写了非空数组但没有有效条目会回退默认导航并记录 warning。

## 改更细的文案：语言文件

- 默认文件：`locales/zh-CN.json`（UTF-8、纯 JSON，不要写注释）。
- 要另一种语言或只改一部分：复制 `zh-CN.json` 为例如 `zh-TW.json`，在里面只保留想覆盖的 key，然后把 `frontend.json` 的 `server.language` 改成 `zh-TW`。
- 自定义文件里**没写的 key 会自动回退到 `zh-CN.json`**；未知语言名也会回退中文。
- 改完保存并重启服务；已渲染的页面不会自动热更新。

主要分组：

| 分组 | 内容 |
|---|---|
| `brand` | 站名、英文名、标语、英文全称 `{network}`、落款 `{signature}`、首页无障碍标签 |
| `nav` / `footer` / `a11y` / `legal` | 公共导航、页脚协议链接、跳过主内容、玩家守则链接文字 |
| `home` | 首页欢迎语、未绑定提醒、封禁通知、三个入口、区块说明、邮件工单主题 |
| `auth` | 登录/注册的标题、标语、协议前缀；各认证页面的 `<title>` |
| `rules` | 玩家守则页的标题、导语和范围说明（正文条款仍在 `src/npwl/templates/rules.html`） |
| `admin` | 后台品牌名、OAuth 应用名称示例 |
| `email` / `log` | 验证码邮件、找回用户名邮件、启动日志里的站点名 |

可用占位符（由程序自动填入，不要改名）：

- `{site_name}`、`{site_name_en}`、`{brand_en}`、`{tagline}`
- `{network}` = `brand.network_name`（默认 `{brand_en} Network™ Account`）
- `{signature}` = `brand.signature`
- 具体页面还会传 `{username}`、`{code}`、`{minutes}`、`{updated}` 等。

例如把英文全称改为自己的品牌：

```json
{
  "brand": {
    "network_name": "{brand_en} Passport"
  }
}
```

> JSON 字符串里的 `{...}` 是占位符，不是注释；写普通大括号时注意不要误用占位符名。
> 标有 `*_prefix` / `*_suffix` 的 key 是为了保留页面里原有的 `<strong>` 等 HTML 结构，通常成对修改。

## 目前没有放进语言文件的内容

- 登录失败、验证码、CSRF 等**动态错误/提示消息**（在 `app.py` 和 `src/npwl/` 的代码里）仍为中文。
- 管理后台内部列名/按钮大部分仍是中文（Flask-Admin 翻译表在 `app.py`）。
- 玩家守则的**完整正文**和表单字段标签仍在模板中，可以自行改 `src/npwl/templates/`。

这样拆分是为了先覆盖日常最想改的品牌与主要文案，同时避免把动态校验逻辑也塞进 JSON。
