"""数据库模型（ORM）。

原在 ``app.py`` 顶部的类定义整体移到这里；``db`` 来自 ``npwl.extensions``，
这样 OAuth 服务、认证逻辑都可以直接导入模型而不会反向依赖组装入口 app.py。

表名、列和默认值没有改动；启动时的迁移/建表仍在 app.py 中执行。
"""

from datetime import datetime, timezone
from urllib.parse import urlsplit

from .extensions import db

# 用户模型
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    email_verified = db.Column(db.Boolean, default=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), default="user")  # user/admin
    mc_id1 = db.Column(db.String(16), nullable=True)
    mc_id2 = db.Column(db.String(16), nullable=True)
    # 会话版本：改密码时 +1，让其它地方已经登录的会话立刻失效
    session_version = db.Column(db.Integer, default=0, nullable=False, server_default='0')
    # 封禁：临时限制该账号。MC ID 仍保留在库里（首页照常显示），
    # 但会从白名单快照里剔除、并禁止调整绑定，直到解封。
    banned = db.Column(db.Boolean, default=False, nullable=False, server_default='0')
    banned_at = db.Column(db.DateTime, nullable=True)
    banned_by = db.Column(db.String(80), nullable=True)
    # 最后登录：后台排查 / 封禁审计用
    last_login_ip = db.Column(db.String(64), nullable=True)
    last_login_at = db.Column(db.DateTime, nullable=True)
    # 使用 Microsoft 账号登录时，存 Microsoft 的稳定用户标识（OIDC userinfo 的 sub）
    microsoft_oid = db.Column(db.String(64), nullable=True)

# 邮箱验证码模型
class EmailVerification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False)
    code = db.Column(db.String(6), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False)

# ============================================================
# OAuth 2.0 授权服务器 —— 相关的数据表
#
# 这套表的价值：以后任何第三方（论坛、QQ 机器人、服务器面板）
# 都能"用落叶飘零账号登录"，而不需要你再写一套注册登录。
#
# 全部是新表，所以 db.create_all() 会自动建出来，不需要手动迁移。
# 时间统一用 UTC 存储（和上面 EmailVerification 用的本地时间不同，
# 因为 OAuth 的 exp 是按 UTC 秒数算的，混用会出错）。
# ============================================================

def utcnow():
    """当前的 UTC 时间（不带时区信息，方便和 SQLite 的 DATETIME 比较）"""
    return datetime.now(timezone.utc).replace(tzinfo=None)

# 第三方能申请的权限范围
# 名字（scope）不能随便改，改了等于破坏已经接入的第三方应用
OAUTH_SCOPES = {
    'profile': '读取你的用户名',
    'email': '读取你的邮箱地址',
    'minecraft': '读取你绑定的 Minecraft ID',
}


def _oauth_redirect_uri_problem(uri):
    """回调地址合不合法：合法返回 None，不合法返回一句人话

    规则和 tools/manage_oauth_client.py 一致：
      · 必须是完整的 http:// 或 https:// 地址（授权码只能回给明确的地方）
      · 必须带域名
      · 不能带 # 片段（授权码是拼在 query 上的，带 fragment 拼不进去）
    明文 http 只提醒不拦——本地调试（localhost）本来就只能用 http。
    """
    parts = urlsplit((uri or '').strip())
    if parts.scheme not in ('http', 'https'):
        return '回调地址必须以 http:// 或 https:// 开头'
    if not parts.netloc:
        return '回调地址缺少域名'
    if parts.fragment:
        return '回调地址不能带 # 片段'
    return None


def _split_redirect_uris(raw):
    """把「一行一个」的回调地址文本切成列表（去空行、去重，保留顺序）"""
    uris = []
    for line in (raw or '').splitlines():
        line = line.strip()
        if line and line not in uris:
            uris.append(line)
    return uris

# 授权码 / 访问令牌 / 刷新令牌 的有效期（秒）
OAUTH_CODE_TTL = 300          # 授权码 5 分钟，一次性
OAUTH_ACCESS_TTL = 3600       # 访问令牌 1 小时
OAUTH_REFRESH_TTL = 30 * 24 * 3600  # 刷新令牌 30 天

class OAuthClient(db.Model):
    """接入的第三方应用（由管理员用命令行创建，玩家不能自己注册）"""
    __tablename__ = 'oauth_client'
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    # 只存哈希，明文只在创建那一刻显示一次
    # 公开客户端（纯前端 / 桌面程序，藏不住密钥）这里是 None
    client_secret_hash = db.Column(db.String(64), nullable=True)
    name = db.Column(db.String(80), nullable=False)
    # 允许的回调地址，一行一个，必须完全一致才能通过（不做通配符）
    redirect_uris = db.Column(db.Text, nullable=False, default='')
    # 该应用最多能申请哪些 scope，逗号分隔
    allowed_scopes = db.Column(db.String(200), nullable=False, default='profile')
    is_confidential = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    revoked = db.Column(db.Boolean, default=False)

    def redirect_uri_list(self):
        return [line.strip() for line in (self.redirect_uris or '').splitlines() if line.strip()]

    def scope_list(self):
        return [s.strip() for s in (self.allowed_scopes or '').split(',') if s.strip()]


class OAuthAuthorizationCode(db.Model):
    """授权码（一次性，5 分钟过期）"""
    __tablename__ = 'oauth_authorization_code'
    id = db.Column(db.Integer, primary_key=True)
    code_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    client_id = db.Column(db.String(64), nullable=False, index=True)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    redirect_uri = db.Column(db.String(500), nullable=False)
    scope = db.Column(db.String(200), nullable=False)
    # PKCE：防止授权码被拦截后直接换令牌
    code_challenge = db.Column(db.String(128), nullable=True)
    code_challenge_method = db.Column(db.String(10), nullable=True)
    grant_id = db.Column(db.String(64), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False)


class OAuthToken(db.Model):
    """访问令牌 / 刷新令牌（都只存哈希）"""
    __tablename__ = 'oauth_token'
    id = db.Column(db.Integer, primary_key=True)
    token_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)  # access 或 refresh
    client_id = db.Column(db.String(64), nullable=False, index=True)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    scope = db.Column(db.String(200), nullable=False)
    # 同一次授权产生的所有令牌共用一个 grant_id，
    # 这样"撤销某个应用"就能一把把这个应用的全部令牌作废
    grant_id = db.Column(db.String(64), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    revoked = db.Column(db.Boolean, default=False)

class PluginHeartbeat(db.Model):
    """MC 服务端插件的"我还活着"心跳（每台服务器一行）

    后台能通过它看出"插件到底连上网站没有"，出问题时不用去翻服务器日志。
    """
    __tablename__ = 'plugin_heartbeat'
    id = db.Column(db.Integer, primary_key=True)
    server_name = db.Column(db.String(64), unique=True, nullable=False)
    plugin_version = db.Column(db.String(32))
    online_players = db.Column(db.Integer, default=0)
    last_seen = db.Column(db.DateTime)
