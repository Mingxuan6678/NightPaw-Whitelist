"""后台 .env 编辑器的掩码合并与原子写入测试。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from npwl.env_editor import (  # noqa: E402
    EnvEditError,
    MASK_VALUE,
    backup_env_file,
    changed_keys,
    deprecated_frontend_keys,
    mask_env_text,
    merge_env_submission,
    read_env_file,
    write_env_file,
)


class EnvEditorTests(unittest.TestCase):
    def test_sensitive_values_are_masked_and_preserved(self):
        original = '# site\nSECRET_KEY="abc123"\nSMTP_PASSWORD=\'a b#c\'\nPUBLIC_TITLE=Home\nTURNSTILE_SITE_KEY=public\n'
        masked = mask_env_text(original)
        self.assertNotIn('abc123', masked)
        self.assertNotIn('a b#c', masked)
        self.assertIn('SECRET_KEY=' + MASK_VALUE, masked)
        self.assertIn('TURNSTILE_SITE_KEY=public', masked)  # site key 是公开值
        self.assertEqual(merge_env_submission(original, masked), original)
        self.assertEqual(changed_keys(original, merge_env_submission(original, masked)), [])

    def test_masked_secret_keeps_original_when_other_keys_change(self):
        original = 'SMTP_PASSWORD="a b#c"\nFOO=1\n'
        submitted = 'SMTP_PASSWORD=********\nFOO=2\nNEW_API_KEY=new-secret\n'
        merged = merge_env_submission(original, submitted)
        self.assertIn('SMTP_PASSWORD="a b#c"', merged)
        self.assertIn('FOO=2', merged)
        self.assertIn('NEW_API_KEY=new-secret', merged)
        self.assertEqual(changed_keys(original, merged), ['FOO', 'NEW_API_KEY'])

    def test_blank_value_clears_secret_and_new_secret_can_be_set(self):
        original = 'SMTP_PASSWORD=old\nFOO=1\n'
        merged = merge_env_submission(original, 'SMTP_PASSWORD=\nFOO=1\nMS_CLIENT_SECRET="new secret"\n')
        self.assertIn('SMTP_PASSWORD=\n', merged)
        self.assertIn('MS_CLIENT_SECRET="new secret"', merged)
        self.assertIn('MS_CLIENT_SECRET', changed_keys(original, merged))

    def test_invalid_text_is_rejected(self):
        with self.assertRaises(EnvEditError):
            merge_env_submission('FOO=1\n', 'this is not an env line\n')
        with self.assertRaises(EnvEditError):
            merge_env_submission('FOO=1\n', '# only comment\n')
        with self.assertRaises(EnvEditError):
            merge_env_submission('FOO=1\n', 'NEW_SECRET_KEY=********\n')
        with self.assertRaises(EnvEditError):
            merge_env_submission('FOO=1\n', 'BAD KEY=1\n')
        with self.assertRaises(EnvEditError) as caught:
            merge_env_submission('FOO=1\n', 'SITE_HOME_URL=https://example.com\n')
        self.assertIn('属于前端设置', str(caught.exception))
        self.assertEqual(deprecated_frontend_keys('SITE_NAME=Old\n# SITE_NAME=commented\nFOO=1\n'), ['SITE_NAME'])

    def test_comment_change_does_not_count_as_value_change(self):
        self.assertEqual(changed_keys('FOO=1\n', '# updated\nFOO=1\n'), [])
        self.assertEqual(changed_keys('FOO=1\n', 'FOO=2\n'), ['FOO'])

    def test_write_is_replaced_and_backup_rotates(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / '.env'
            write_env_file(env, 'A=1\n')
            self.assertEqual(read_env_file(env), 'A=1\n')
            write_env_file(env, 'A=2\n')
            self.assertEqual(env.read_text(encoding='utf-8'), 'A=2\n')
            backups = Path(tmp) / 'backups'
            made = []
            for _ in range(4):
                made.append(backup_env_file(env, backups, keep=2))
            self.assertTrue(made[-1] and made[-1].exists())
            self.assertEqual(len(list(backups.glob('.env.*.bak'))), 2)
            if os.name != 'nt':
                self.assertEqual(env.stat().st_mode & 0o777, 0o600)
                self.assertEqual(made[-1].stat().st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main(verbosity=2)
