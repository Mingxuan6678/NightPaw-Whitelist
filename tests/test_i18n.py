"""语言文件 / .env 品牌覆盖的回归测试。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from npwl import i18n  # noqa: E402


class I18nTests(unittest.TestCase):
    def setUp(self):
        self.info = i18n.load_locale()

    def tearDown(self):
        i18n.load_locale()

    def test_default_locale_has_brand_and_formats(self):
        self.assertEqual(i18n.current_language(), 'zh-CN')
        self.assertEqual(i18n.t('brand.name'), '落叶飘零')
        self.assertEqual(i18n.t('brand.name_en'), 'FallenLeaves')
        self.assertEqual(i18n.t('brand.network_name'), 'FallenLeaves Network™ Account')
        self.assertEqual(i18n.t('home.welcome', username='alice'), '欢迎回来，alice。')
        self.assertEqual(i18n.t('no.such.key'), 'no.such.key')

    def test_frontend_overrides_name_english_and_tagline(self):
        info = i18n.load_locale(overrides={
            'brand.name': '星港', 'brand.name_en': 'StarPort', 'brand.tagline': '通行证系统',
        })
        self.assertEqual(info['site_name'], '星港')
        self.assertEqual(info['site_name_en'], 'StarPort')
        self.assertEqual(info['site_tagline'], '通行证系统')
        self.assertEqual(i18n.t('auth.login.lede'), '登录 StarPort Network™ Account')
        self.assertEqual(i18n.t('home.feedback_subject'), '星港问题反馈')
        self.assertEqual(i18n.t('email.verification_subject'), '星港 - 邮箱验证码')
        self.assertIn('——星港管理团队·洛夜', i18n.t('email.verification_body', code='123456', minutes=10))

    def test_empty_site_name_is_ignored_but_empty_english_hides_it(self):
        info = i18n.load_locale(overrides={'brand.name': '   ', 'brand.name_en': ''})
        self.assertEqual(info['site_name'], '落叶飘零')
        self.assertEqual(info['site_name_en'], '')
        # 直接用 brand.network_name 会留下英文名的空位；页面用的是已 strip 的 {network}
        self.assertEqual(i18n.t('auth.login.lede'), '登录 Network™ Account')

    def test_partial_custom_locale_falls_back_and_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'zh-CN.json').write_text(
                (ROOT / 'locales' / 'zh-CN.json').read_text(encoding='utf-8'), encoding='utf-8')
            (folder / 'xx-test.json').write_text(json.dumps({
                'brand': {'name': '自定站', 'name_en': 'Custom Site'},
                'home': {'welcome': 'Hello, {username}.'},
            }, ensure_ascii=False), encoding='utf-8')
            info = i18n.load_locale('xx-test', directory=folder)
            self.assertEqual(info['language'], 'xx-test')
            self.assertEqual(i18n.t('brand.name'), '自定站')
            self.assertEqual(i18n.t('brand.tagline'), '白名单自助系统')  # 未覆盖 -> 回退中文
            self.assertEqual(i18n.t('home.welcome', username='alice'), 'Hello, alice.')
            self.assertEqual(i18n.t('brand.network_name'), 'Custom Site Network™ Account')

    def test_broken_or_unknown_locale_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'zh-CN.json').write_text(
                (ROOT / 'locales' / 'zh-CN.json').read_text(encoding='utf-8'), encoding='utf-8')
            (folder / 'broken.json').write_text('{not json', encoding='utf-8')
            info = i18n.load_locale('broken', directory=folder)
            self.assertEqual(info['language'], 'broken')  # 文件名合法，内容坏了 -> 回退中文文案
            self.assertEqual(i18n.t('brand.name'), '落叶飘零')
            info = i18n.load_locale('../nope', directory=folder)
            self.assertEqual(info['language'], 'zh-CN')


if __name__ == '__main__':
    unittest.main(verbosity=2)
