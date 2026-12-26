"""管理接入的第三方应用（OAuth 客户端）

为什么要有这个工具：第三方应用必须由管理员手动登记，否则任何人都能
自己注册一个"应用"来伪装成你的登录页钓鱼。这个工具不联网、不开端口，
只操作本地数据库，跑完就退出。

⚠️ 现在更推荐直接在后台页面操作：登录后打开 /admin →「第三方应用」，
   建应用、改回调、换密钥、停用、删除都能点。这个脚本留着给脚本化 / 批量场景用，
   两边操作的是同一张表，不冲突。

用法（在项目根目录执行）：

    # 查看所有已登记的应用
    .venv\\Scripts\\python.exe tools\\manage_oauth_client.py list

    # 新建一个应用（密钥只会显示一次，记得存好）
    .venv\\Scripts\\python.exe tools\\manage_oauth_client.py create ^
        --name "落叶飘零论坛" ^
        --redirect-uri https://bbs.example.com/oauth/callback ^
        --scope profile,email,minecraft

    # 新建一个公开客户端（纯前端 / 桌面程序，藏不住密钥，必须用 PKCE）
    .venv\\Scripts\\python.exe tools\\manage_oauth_client.py create ^
        --name "我的小工具" --redirect-uri http://127.0.0.1:8080/callback --public

    # 改回调地址（不用删了重建，client_id 不会变）
    .venv\\Scripts\\python.exe tools\\manage_oauth_client.py set-redirect <client_id> ^
        --redirect-uri http://localhost:8080/callback

    # 重新生成密钥（旧密钥立刻失效）
    .venv\\Scripts\\python.exe tools\\manage_oauth_client.py rotate-secret <client_id>

    # 停用（保留记录，令牌全部失效）
    .venv\\Scripts\\python.exe tools\\manage_oauth_client.py revoke <client_id>

    # 彻底删除（连同令牌记录）
    .venv\\Scripts\\python.exe tools\\manage_oauth_client.py delete <client_id>
"""
import argparse
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
os.chdir(ROOT)

# 这个工具只操作数据库，不需要后台管理面板，关掉免得输出一堆初始化日志
os.environ['ENABLE_ADMIN'] = 'False'
# 没有 .env 的源码 checkout 里也能直接跑：不要让 app 进入 OOBE 安装模式。
# 脚本不启动 Web 服务，只读写数据库；这个临时密钥不会用于任何对外会话。
os.environ.setdefault('SECRET_KEY', secrets.token_hex(32))

import npwl.app as application  # noqa: E402


def _fail(message):
    print(f'错误：{message}')
    sys.exit(1)


def _check_redirect_uri(uri):
    """回调地址必须是完整的绝对地址；http 只允许本机调试"""
    parts = urlsplit(uri or '')
    if parts.scheme not in ('http', 'https'):
        _fail(f'回调地址必须是 http:// 或 https:// 开头：{uri}')
    if not parts.netloc:
        _fail(f'回调地址缺少域名：{uri}')
    if parts.fragment:
        _fail(f'回调地址不能带 # 片段：{uri}')
    if parts.scheme == 'http' and parts.hostname not in ('localhost', '127.0.0.1', '::1'):
        print(f'提醒：{uri} 用的是明文 http，线上请换成 https，否则授权码可能被中间人截走')


def _parse_scopes(value):
    scopes = [s.strip() for s in (value or '').split(',') if s.strip()]
    if not scopes:
        _fail(f'scope 不能为空，可选：{", ".join(application.OAUTH_SCOPES)}')
    unknown = [s for s in scopes if s not in application.OAUTH_SCOPES]
    if unknown:
        _fail(f'不认识的 scope：{" ".join(unknown)}（可选：{", ".join(application.OAUTH_SCOPES)}）')
    return scopes


def _print_client(row, secret=None):
    print()
    print('名称        :', row.name)
    print('client_id   :', row.client_id)
    if row.is_confidential:
        if secret:
            print('client_secret:', secret)
            print()
            print('  ⚠️  这串密钥只会显示这一次，请立刻保存到对方应用的配置里。')
            print('      丢了只能重新生成（rotate-secret），旧密钥会立即失效。')
        else:
            print('client_secret:（只存了哈希，无法再次查看；要换请用 rotate-secret）')
    else:
        print('client_secret:（公开客户端，没有密钥，必须使用 PKCE）')
    print('回调地址    :')
    for uri in row.redirect_uri_list():
        print('   -', uri)
    print('可申请权限  :', ', '.join(row.scope_list()))
    print('状态        :', '已停用' if row.revoked else '正常')
    print()


def cmd_create(args):
    scopes = _parse_scopes(args.scope)
    uris = args.redirect_uri or []
    if not uris:
        _fail('至少要给一个 --redirect-uri')
    for uri in uris:
        _check_redirect_uri(uri)

    with application.app.app_context():
        if application.OAuthClient.query.filter_by(name=args.name).first():
            _fail(f'已经有一个叫「{args.name}」的应用了，请换个名字或先删掉旧的')

        client_id = secrets.token_hex(16)
        secret = None
        secret_hash = None
        if not args.public:
            secret = secrets.token_urlsafe(32)
            secret_hash = application._hash_secret(secret)

        row = application.OAuthClient(
            client_id=client_id,
            client_secret_hash=secret_hash,
            name=args.name,
            redirect_uris='\n'.join(uris),
            allowed_scopes=','.join(scopes),
            is_confidential=not args.public,
        )
        application.db.session.add(row)
        application.db.session.commit()

        print('已创建第三方应用：')
        _print_client(row, secret=secret)

        issuer = os.environ.get('OAUTH_ISSUER', '').strip() or 'https://你的域名'
        print('把下面这些填到对方应用里：')
        print(f'  授权地址 : {issuer}/oauth/authorize')
        print(f'  令牌地址 : {issuer}/oauth/token')
        print(f'  资料地址 : {issuer}/oauth/userinfo')
        print(f'  撤销地址 : {issuer}/oauth/revoke')
        print(f'  自动发现 : {issuer}/.well-known/oauth-authorization-server')
        print()
        print('接入细节见 docs/oauth.md')


def cmd_list(args):
    with application.app.app_context():
        rows = application.OAuthClient.query.order_by(application.OAuthClient.created_at).all()
        if not rows:
            print('还没有登记任何第三方应用。用 create 子命令新建一个。')
            return
        for row in rows:
            print('-' * 60)
            _print_client(row)


def cmd_set_redirect(args):
    """改回调地址（以前只能删掉重建，client_id 会变，对方配置就全废了）"""
    uris = args.redirect_uri or []
    if not uris:
        _fail('至少给一个 --redirect-uri')
    for uri in uris:
        _check_redirect_uri(uri)

    with application.app.app_context():
        row = application.OAuthClient.query.filter_by(client_id=args.client_id).first()
        if not row:
            _fail(f'找不到 client_id = {args.client_id}')

        row.redirect_uris = '\n'.join(uris)
        application.db.session.commit()

        print('回调地址已更新：')
        _print_client(row)


def cmd_rotate_secret(args):
    with application.app.app_context():
        row = application.OAuthClient.query.filter_by(client_id=args.client_id).first()
        if not row:
            _fail(f'找不到 client_id = {args.client_id}')
        if not row.is_confidential:
            _fail('这是公开客户端，本来就没有密钥，不需要轮换')

        secret = secrets.token_urlsafe(32)
        row.client_secret_hash = application._hash_secret(secret)
        application.db.session.commit()

        print('密钥已重新生成：')
        _print_client(row, secret=secret)


def cmd_revoke(args):
    with application.app.app_context():
        row = application.OAuthClient.query.filter_by(client_id=args.client_id).first()
        if not row:
            _fail(f'找不到 client_id = {args.client_id}')

        row.revoked = True
        tokens = application.OAuthToken.query.filter_by(client_id=row.client_id).all()
        for token in tokens:
            token.revoked = True
        application.db.session.commit()

        print(f'已停用「{row.name}」，同时作废 {len(tokens)} 条令牌。')
        print('记录还留着，玩家首页不会再显示它。需要彻底清掉用 delete。')


def cmd_delete(args):
    with application.app.app_context():
        row = application.OAuthClient.query.filter_by(client_id=args.client_id).first()
        if not row:
            _fail(f'找不到 client_id = {args.client_id}')

        name = row.name
        application.OAuthToken.query.filter_by(client_id=row.client_id).delete(synchronize_session=False)
        application.OAuthAuthorizationCode.query.filter_by(client_id=row.client_id).delete(synchronize_session=False)
        application.db.session.delete(row)
        application.db.session.commit()

        print(f'已彻底删除「{name}」及其所有令牌记录。')


def main():
    parser = argparse.ArgumentParser(
        description='管理落叶飘零 OAuth 接入应用',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest='command', required=True)

    p_create = sub.add_parser('create', help='新建一个第三方应用')
    p_create.add_argument('--name', required=True, help='应用名，会显示在玩家看到的授权页上')
    p_create.add_argument('--redirect-uri', action='append',
                          help='回调地址，可以写多次；必须和对方实际使用的一字不差')
    p_create.add_argument('--scope', default='profile',
                          help=f'允许申请的权限，逗号分隔（可选：{", ".join(application.OAUTH_SCOPES)}）')
    p_create.add_argument('--public', action='store_true',
                          help='公开客户端（纯前端/桌面程序，没有密钥，强制 PKCE）')
    p_create.set_defaults(func=cmd_create)

    p_list = sub.add_parser('list', help='列出所有应用')
    p_list.set_defaults(func=cmd_list)

    p_redirect = sub.add_parser('set-redirect', help='修改回调地址（client_id 不变）')
    p_redirect.add_argument('client_id')
    p_redirect.add_argument('--redirect-uri', action='append', required=True,
                            help='新的回调地址，可以写多次；必须和对方实际使用的一字不差')
    p_redirect.set_defaults(func=cmd_set_redirect)

    p_rotate = sub.add_parser('rotate-secret', help='重新生成客户端密钥')
    p_rotate.add_argument('client_id')
    p_rotate.set_defaults(func=cmd_rotate_secret)

    p_revoke = sub.add_parser('revoke', help='停用应用并作废其全部令牌')
    p_revoke.add_argument('client_id')
    p_revoke.set_defaults(func=cmd_revoke)

    p_delete = sub.add_parser('delete', help='彻底删除应用及其令牌记录')
    p_delete.add_argument('client_id')
    p_delete.set_defaults(func=cmd_delete)

    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
