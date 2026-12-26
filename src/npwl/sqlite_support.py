"""SQLite 连接参数与 PRAGMA 优化（仅针对文件型 SQLite）。

默认值：
- ``journal_mode=WAL``：读写并发更顺，读不挡写；
- ``synchronous=NORMAL``：WAL 下的 SQLite 官方推荐折中，掉电最多丢最近一两个事务，不会损坏库；
- ``busy_timeout=15000``：遇到瞬时锁等待 15 秒，避免多线程 Waitress 下立刻报 database is locked。

都可通过 .env 调回保守值（见 .env.example）。非 SQLite 的 DATABASE_URL 不会受这些设置影响。
WAL 设置写在数据库文件里，是一次性/持久化的；synchronous 和 busy_timeout 在每次新连接时设置。
"""

import os

from sqlalchemy import event

_ALLOWED_JOURNAL = {'WAL', 'DELETE', 'TRUNCATE', 'PERSIST'}
_ALLOWED_SYNC = {'FULL', 'NORMAL', 'EXTRA'}


def _int_env(name, default, low, high):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(str(raw).split('#', 1)[0].strip())
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def sqlite_settings_from_env():
    mode = os.environ.get('SQLITE_JOURNAL_MODE', 'WAL').strip().upper()
    if mode not in _ALLOWED_JOURNAL:
        mode = 'WAL'
    sync = os.environ.get('SQLITE_SYNCHRONOUS', 'NORMAL').strip().upper()
    if sync not in _ALLOWED_SYNC:
        sync = 'NORMAL'
    return {
        'journal_mode': mode,
        'synchronous': sync,
        'busy_timeout_ms': _int_env('SQLITE_BUSY_TIMEOUT_MS', 15000, 0, 120000),
    }


def sqlite_engine_options(settings):
    """给 Flask-SQLAlchemy 的 SQLALCHEMY_ENGINE_OPTIONS（必须在 init_app 前设置）。"""
    return {
        'connect_args': {
            # sqlite3.connect(timeout=...) 本身就会设置 busy_timeout 的初值；
            # 连接建立后 configure_sqlite 还会再设一次，覆盖连接池可能带来的旧值。
            'timeout': settings['busy_timeout_ms'] / 1000.0,
        }
    }


def configure_sqlite(app, db, settings, log=None):
    """给 SQLite 连接挂 PRAGMA，并尝试切 WAL。失败只降级，不让服务起不来。"""
    result = {
        'enabled': False,
        'requested_journal_mode': settings['journal_mode'],
        'journal_mode': None,
        'synchronous': settings['synchronous'],
        'busy_timeout_ms': settings['busy_timeout_ms'],
        'warning': '',
    }
    uri = str(app.config.get('SQLALCHEMY_DATABASE_URI', ''))
    if not uri.startswith('sqlite'):
        return result

    with app.app_context():
        engine = db.engine
        if engine.dialect.name != 'sqlite':
            return result
        marker = '_npwl_sqlite_pragmas'
        if not getattr(engine, marker, False):
            timeout = int(settings['busy_timeout_ms'])
            sync = settings['synchronous']

            @event.listens_for(engine, 'connect')
            def _set_pragmas(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute(f'PRAGMA busy_timeout = {timeout}')
                    cursor.execute(f'PRAGMA synchronous = {sync}')
                finally:
                    cursor.close()

            setattr(engine, marker, True)

        try:
            raw = engine.raw_connection()
            try:
                cursor = raw.cursor()
                try:
                    cursor.execute(f'PRAGMA journal_mode = {settings["journal_mode"]}')
                    row = cursor.fetchone()
                    actual = str(row[0]).lower() if row and row[0] is not None else 'unknown'
                finally:
                    cursor.close()
                raw.commit()
            finally:
                raw.close()
            result.update(enabled=True, journal_mode=actual)
            if actual not in ('wal', 'delete', 'truncate', 'persist'):
                # 内存库会返回 memory；这不算错，只是 WAL 不适用。
                if ':memory:' not in uri and 'mode=memory' not in uri:
                    result['warning'] = f'SQLite 返回的 journal_mode={actual}，与请求值不一致'
        except Exception as exc:  # 只读文件、网络盘或 SQLite 太老：保持可用，不冒进
            result['warning'] = f'WAL/PRAGMA 设置失败：{exc}'
            if log is not None:
                log.warning('SQLite 优化未完全生效（继续运行）：%s', exc)
        if result['enabled'] and log is not None and not result['warning']:
            log.info('SQLite：journal_mode=%s synchronous=%s busy_timeout=%dms',
                     result['journal_mode'], result['synchronous'], result['busy_timeout_ms'])
    return result
