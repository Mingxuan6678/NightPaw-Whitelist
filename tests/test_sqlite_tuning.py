"""SQLite WAL / busy_timeout / synchronous 设置回归。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from flask import Flask

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from npwl.extensions import db  # noqa: E402
from npwl.sqlite_support import (  # noqa: E402
    configure_sqlite,
    sqlite_engine_options,
    sqlite_settings_from_env,
)


class SqliteTuningTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='npwl-sqlite-test-')
        self.db_path = Path(self._tmp.name) / 'test.db'
        self.app = Flask(__name__)
        self.app.config.update(
            SQLALCHEMY_DATABASE_URI='sqlite:///' + self.db_path.as_posix(),
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        self.settings = {'journal_mode': 'WAL', 'synchronous': 'NORMAL', 'busy_timeout_ms': 15000}
        self.app.config['SQLALCHEMY_ENGINE_OPTIONS'] = sqlite_engine_options(self.settings)
        db.init_app(self.app)
        self.status = configure_sqlite(self.app, db, self.settings)

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        for suffix in ('', '-wal', '-shm', '-journal'):
            Path(str(self.db_path) + suffix).unlink(missing_ok=True)
        self._tmp.cleanup()

    def test_wal_normal_timeout_are_applied(self):
        self.assertTrue(self.status['enabled'])
        self.assertEqual(self.status['journal_mode'], 'wal')
        self.assertEqual(self.status['warning'], '')
        with self.app.app_context():
            with db.engine.connect() as conn:
                self.assertEqual(conn.exec_driver_sql('PRAGMA journal_mode').scalar(), 'wal')
                self.assertEqual(conn.exec_driver_sql('PRAGMA busy_timeout').scalar(), 15000)
                self.assertEqual(conn.exec_driver_sql('PRAGMA synchronous').scalar(), 1)  # NORMAL
                db.session.execute(db.text('CREATE TABLE IF NOT EXISTS wal_probe (id INTEGER)'))
                db.session.commit()
        self.assertTrue(self.db_path.exists())

    def test_second_connection_inherits_pragmas(self):
        with self.app.app_context():
            with db.engine.connect() as conn:
                self.assertEqual(conn.exec_driver_sql('PRAGMA busy_timeout').scalar(), 15000)
                self.assertEqual(conn.exec_driver_sql('PRAGMA synchronous').scalar(), 1)

    def test_env_settings_are_validated(self):
        old = {k: os.environ.get(k) for k in ('SQLITE_JOURNAL_MODE', 'SQLITE_SYNCHRONOUS', 'SQLITE_BUSY_TIMEOUT_MS')}
        try:
            os.environ['SQLITE_JOURNAL_MODE'] = 'delete'
            os.environ['SQLITE_SYNCHRONOUS'] = 'FULL'
            os.environ['SQLITE_BUSY_TIMEOUT_MS'] = '2500'
            self.assertEqual(sqlite_settings_from_env(), {
                'journal_mode': 'DELETE', 'synchronous': 'FULL', 'busy_timeout_ms': 2500,
            })
            os.environ['SQLITE_JOURNAL_MODE'] = 'OFF'
            os.environ['SQLITE_SYNCHRONOUS'] = 'OFF'
            os.environ['SQLITE_BUSY_TIMEOUT_MS'] = 'nonsense'
            self.assertEqual(sqlite_settings_from_env(), {
                'journal_mode': 'WAL', 'synchronous': 'NORMAL', 'busy_timeout_ms': 15000,
            })
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


if __name__ == '__main__':
    unittest.main(verbosity=2)
