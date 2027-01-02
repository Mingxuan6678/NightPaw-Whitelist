"""NPWL 应用包。

``npwl.app`` 是组装入口：创建 Flask app、加载配置、注册各功能模块；
其他模块不反向导入 ``npwl.app``，需要依赖框架对象的地方由 app 显式注入。
"""

__version__ = '0.0.2-beta.1'
