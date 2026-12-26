"""Flask 扩展的单例。

模型拆到 ``src/npwl/models.py`` 后，两边都需要同一个 ``db``；放到独立模块可以避免循环导入。
"""

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
