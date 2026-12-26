"""仓库根目录的开发启动器（兼容旧的 ``python app.py`` 用法）。

真正的 Flask 应用在 ``src/npwl/app.py``；生产请用 ``wsgi.py`` 或 ``waitress ... npwl.app:app``。
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, 'src')
if SRC not in sys.path:
    sys.path.insert(0, SRC)

if __name__ == '__main__':
    os.chdir(ROOT)
    from npwl.app import run_dev
    run_dev()
else:
    from npwl.app import app, application  # noqa: F401
