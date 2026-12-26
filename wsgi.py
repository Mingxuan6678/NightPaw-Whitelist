"""WSGI 入口 —— 给 waitress / gunicorn / uWSGI / 宝塔「Python 项目」用的一句话入口。

为什么单独来一个文件：app.py 里的 Flask 对象叫 `app`，所以 `app:app` 也能跑；
但把入口名固定成 `wsgi:application` 之后，服务器 / 面板配置里不用再记
"模块里那个变量到底叫什么"，换实现也只改这一个文件。

三种启动方式（选一个，都只监听本机，公网由 Nginx 反代）：

    # 1) waitress（requirements.txt 里就有，Windows 和 Linux 都能用，推荐）
    .venv/bin/python -m waitress --listen=127.0.0.1:9178 wsgi:application

    # 2) gunicorn（Linux；pip install gunicorn）
    .venv/bin/gunicorn -w 1 --threads 8 -b 127.0.0.1:9178 wsgi:application

    # 3) 直接跑这个文件（内部还是 waitress），给 systemd / Supervisor / 宝塔用最省事
    .venv/bin/python wsgi.py

⚠️ 只能开**单进程**。发验证码的冷却、登录失败锁定、插件心跳缓存都记在进程内存里，
   `-w 2` 这种多进程会变成各记各的（限流形同虚设、锁定失效）。要并发就加线程：
   waitress 默认就是多线程（--threads），gunicorn 用 `-w 1 --threads N`。
   （`.env`、模板、静态文件都不依赖工作目录：npwl.app 按包路径找模板/静态，按项目根找 `.env`。）
"""

import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(BASE_DIR, 'src')
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

# npwl.app 在被 import 时就会：读 .env、建/补数据库表、打启动日志。
# 这是有意的 —— WSGI 服务器 import 时就该把服务准备好，而不是等第一个请求。
from npwl.app import app as application  # noqa: E402

# 有的工具（宝塔的 Python 项目管理器、部分 uWSGI 模板）找的是 app 这个名字
app = application

__all__ = ['application', 'app']


def _serve():
    """直接 `python wsgi.py` 时用 waitress 跑起来（app.py 里 __main__ 用的是 Flask
    自带的开发服务器，那个只适合本机调试，别对着公网用。）"""
    try:
        from waitress import serve
    except ImportError:
        sys.stderr.write(
            '没装 waitress：先执行 pip install -r requirements.txt'
            '（或 pip install waitress）\n')
        return 2

    host = os.environ.get('WSGI_HOST', '127.0.0.1').strip() or '127.0.0.1'
    try:
        port = int(os.environ.get('WSGI_PORT', '9178'))
    except ValueError:
        sys.stderr.write('WSGI_PORT 不是数字，按 9178 处理\n')
        port = 9178
    try:
        threads = max(1, int(os.environ.get('WSGI_THREADS', '8')))
    except ValueError:
        threads = 8

    print(f'waitress 启动：http://{host}:{port}（{threads} 线程，单进程）', flush=True)
    serve(application, host=host, port=port, threads=threads)
    return 0


if __name__ == '__main__':
    sys.exit(_serve())
