"""OOBE（Out-of-Box Experience）首次安装向导。

只在项目没有 ``.env`` 时由 ``app.py`` 调用 ``init_oobe(app, log)`` 挂载。
向导先要求阅读并确认开源许可、输入控制台里打印的一次性 OOBE Token，随后分五步生成 ``.env`` 与 ``frontend.json``：
站点品牌 → 站点与管理员 → 发件邮箱 → 登录验证 → 确认写入。截图、前端资源都在本目录内，
除复用主站的字体外不依赖主站模板或 CSS。

安全约定：

* OOBE Token 每个进程随机生成，只在控制台与日志出现；先通过它才可提交配置。
* 临时 session 密钥应由主站在启动时随机生成，不能用写在源码里的常量。
* 管理员密码、邮箱授权码、Turnstile / Microsoft / 插件密钥不写进浏览器 Cookie，
  只保存在本进程内存里；写完 ``.env`` 后立即丢弃。
* 输出文件不含测试密钥（公网必须用真 Turnstile），POSIX 权限为 0600。
"""

import os
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(BASE_DIR, 'templates')
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(BASE_DIR)))  # src/npwl/oobe -> 项目根

# 启动密钥：模块加载时生成一次，整个进程生命周期内有效。
# 存成模块级变量，供 wizard 里的校验函数读取。
STARTUP_KEY = secrets.token_urlsafe(9)  # 12 字符左右，好抄也好认

# 防止 banner 重复打印：Flask 开发服务器的 reloader 会 fork 子进程，
# 或 init_oobe 在重载时被多次调用，导致启动密钥打印几十遍。
# 用模块级标记确保每个进程只广播一次。
_ANNOUNCED = False


def _announce_key(log):
    """把启动密钥打印到控制台，并写进日志。

    用户看不到控制台的话，也能从日志文件里翻到（虽然对小白来说更友好的是控制台）。

    只广播一次：用模块级 _ANNOUNCED 标记 + 日志里重复初始化保护，避免
    Flask reloader 或重复挂载导致同一密钥打印几十遍刷屏。
    """
    global _ANNOUNCED
    if _ANNOUNCED:
        return
    _ANNOUNCED = True

    # 注意：不要用「隐式字符串拼接 + 字符串乘法（"=" * 60）」的组合。
    # 这是 CPython 3.13.x 常量折叠的一个 bug，会把 = 错误展开成「每个 = 后跟一个换行」，
    # 导致启动密钥 banner 竖排、重复刷屏。先把分隔线算出来，再用显式 + 拼接，绕开该 bug。
    sep = "=" * 60
    banner = (
        "\n"
        + sep + "\n"
        + "  NPWL 首次安装向导（OOBE）\n"
        + "  检测到还没有 .env，服务已进入安装模式。\n"
        + "\n"
        + "  在浏览器打开 /oobe（或直接打开首页，会自动跳转），先阅读并确认开源许可，\n"
        + "  再输入下面的 OOBE Token：\n"
        + "\n"
        + f"      OOBE-Token: {STARTUP_KEY}\n"
        + "\n"
        + "  （这个密钥只在本次启动有效，重启后会重新生成。）\n"
        + sep + "\n"
    )
    # 控制台输出（用 print 直接打，不依赖 logger 是否已初始化）
    try:
        print(banner, flush=True)
    except Exception:
        pass
    # 日志输出（尽力而为，logger 可能还没建好）
    try:
        if log is not None:
            log.info("OOBE-Token: %s", STARTUP_KEY)
    except Exception:
        pass


def init_oobe(app, log=None):
    """把 OOBE 向导挂到指定的 Flask app 上。

    参数：
        app：Flask 应用实例
        log：可选的 logger，用于记录启动密钥（app.py 传入它自己的 log）
    """
    from . import wizard  # 延迟导入，避免循环依赖

    # 给这个 app 额外注册 OOBE 自己的模板目录（放在主 templates 之前，
    # 确保 oobe/ 下的模板优先命中）。
    if TEMPLATE_DIR not in app.jinja_loader.searchpath:
        app.jinja_loader.searchpath.insert(0, TEMPLATE_DIR)

    # 把 Token 和生成 .env 的根目录注入到 wizard 的上下文里
    wizard.STARTUP_KEY = STARTUP_KEY
    wizard.BASE_DIR = PROJECT_ROOT

    # 注册 OOBE 路由
    wizard.register(app)

    # 注：CSRF 豁免放在 app.py 的 CSRFProtect 初始化之后（见 app.py）。

    # 广播 OOBE Token（控制台 + 日志）
    _announce_key(log)

    return app
