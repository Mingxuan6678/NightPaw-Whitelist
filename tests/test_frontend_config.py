"""frontend.json 前端配置文件测试。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from npwl.frontend_config import (  # noqa: E402
    FrontendConfigError,
    format_frontend_text,
    load_frontend_config,
    nav_for_request,
    validate_frontend_text,
)


class FrontendConfigTests(unittest.TestCase):
    def test_builtin_defaults_load_without_runtime_file(self):
        # frontend.json 是运行时生成且不入库；这里用不存在的路径验证内置默认值。
        cfg = load_frontend_config(ROOT / 'tests' / '__no_runtime_frontend.json')
        self.assertEqual(cfg['warnings'], [])
        self.assertTrue(cfg['server']['name'])
        self.assertEqual(cfg['server']['language'], 'zh-CN')
        # 未配置 mascot 时默认隐藏，不自动套用欢迎猫
        self.assertEqual(cfg['mascot'], {'image': '', 'alt': ''})
        self.assertGreaterEqual(len(cfg['nav']), 5)
        first = cfg['nav'][0]
        self.assertEqual(first['href'], cfg['links']['site_home'])
        nav = nav_for_request(cfg['nav'], '/login')
        account = next(item for item in nav if item['label'] == '账号管理')
        self.assertTrue(account['active'])
        nav_home = nav_for_request(cfg['nav'], '/rules')
        self.assertFalse(next(item for item in nav_home if item['label'] == '账号管理')['active'])
        little = next(item for item in cfg['nav'] if item['label'] == 'LittleSkin')
        self.assertTrue(little['hide_mobile'] and little['new_tab'])

    def test_partial_config_merges_defaults_and_resolves_placeholders(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'frontend.json'
            p.write_text(json.dumps({
                'server': {'name': '星港', 'name_en': 'StarPort', 'description': '新描述'},
                'links': {'site_home': 'https://portal.example', 'community': 'https://chat.example'},
                # 兼容用户手滑把 label 写成 lable；自定义 nav 不写 active_on 时按当前路径判断
                'nav': [
                    {'lable': '首页', 'href': '{site_home}'},
                    {'label': '群聊', 'href': '{community}', 'new_tab': True},
                    {'label': '管理', 'href': '/admin/', 'active_on': ['/admin/']},
                ],
            }, ensure_ascii=False), encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertEqual(cfg['warnings'], [])
            self.assertEqual(cfg['server']['name'], '星港')
            self.assertEqual(cfg['server']['language'], 'zh-CN')  # 没写 -> 默认
            self.assertEqual(cfg['links']['docs'], '')             # 默认里是空 -> 保留
            self.assertEqual(cfg['mascot'], {'image': '', 'alt': ''})
            self.assertEqual(cfg['nav'][0]['href'], 'https://portal.example')
            self.assertEqual(cfg['nav'][1]['href'], 'https://chat.example')
            self.assertTrue(cfg['nav'][1]['new_tab'])
            self.assertTrue(nav_for_request(cfg['nav'], '/admin/')[2]['active'])
            self.assertFalse(nav_for_request(cfg['nav'], '/admin/')[0]['active'])

    def test_bad_values_fall_back_with_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'frontend.json'
            p.write_text(json.dumps({
                'server': {'name': '   ', 'language': '../bad'},
                'links': {'docs': ['not', 'a', 'string']},
                'nav': [
                    {'label': '缺链接'},
                    {'label': 'ok', 'href': '/ok'},
                    'not-an-object',
                ],
            }, ensure_ascii=False), encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertTrue(cfg['server']['name'])
            self.assertEqual(cfg['server']['language'], 'zh-CN')
            self.assertEqual(cfg['links']['docs'], '')
            self.assertEqual([x['label'] for x in cfg['nav']], ['ok'])
            self.assertTrue(any('缺 label/href' in w for w in cfg['warnings']))
            self.assertTrue(any('links.docs' in w for w in cfg['warnings']))

    def test_broken_json_falls_back_and_invalid_nav_uses_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'frontend.json'
            p.write_text('{broken', encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertTrue(cfg['warnings'])
            self.assertTrue(cfg['server']['name'])
            self.assertGreaterEqual(len(cfg['nav']), 5)
            p.write_text(json.dumps({'nav': []}), encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertEqual(cfg['nav'], [])   # 显式空数组 = 不显示导航
            self.assertEqual(cfg['warnings'], [])

    def test_mascot_and_nav_are_optional(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'frontend.json'
            p.write_text(json.dumps({
                'mascot': None,
                'nav': None,
            }), encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertEqual(cfg['mascot'], {'image': '', 'alt': ''})
            self.assertEqual(cfg['nav'], [])
            self.assertEqual(cfg['warnings'], [])
            # 不写 mascot 也不显示
            p.write_text(json.dumps({'server': {'name': 'No Mascot'}}), encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertEqual(cfg['mascot'], {'image': '', 'alt': ''})
            p.write_text(json.dumps({
                'mascot': {'image': '/static/images/other.png', 'alt': 'Other mascot'},
                'nav': [{'label': 'Only', 'href': '/only'}],
            }, ensure_ascii=False), encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertEqual(cfg['mascot']['image'], '/static/images/other.png')
            self.assertEqual(cfg['mascot']['alt'], 'Other mascot')
            self.assertEqual([x['label'] for x in cfg['nav']], ['Only'])

    def test_empty_image_hides_mascot_and_alt(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'frontend.json'
            p.write_text(json.dumps({'mascot': {'image': '  '}}), encoding='utf-8')
            cfg = load_frontend_config(p)
            self.assertEqual(cfg['mascot'], {'image': '', 'alt': ''})

    def test_admin_validation_rejects_broken_json_and_bad_fields(self):
        with self.assertRaises(FrontendConfigError):
            validate_frontend_text('{not json')
        with self.assertRaises(FrontendConfigError):
            validate_frontend_text('["not", "an", "object"]')
        with self.assertRaises(FrontendConfigError):
            validate_frontend_text('{"server": {"name": "Okay"}, "nav": [{"label": "缺链接"}]}')
        raw, cfg = validate_frontend_text('{"server": {"name": "星港"}, "nav": []}')
        self.assertEqual(raw['server']['name'], '星港')
        self.assertEqual(cfg['nav'], [])
        formatted = format_frontend_text('{"server":{"name":"星港"}}')
        self.assertEqual(json.loads(formatted)['server']['name'], '星港')
        self.assertTrue(formatted.endswith('\n'))
        example = (ROOT / 'frontend.example.json').read_text(encoding='utf-8')
        _, example_cfg = validate_frontend_text(example)
        self.assertEqual(example_cfg['mascot'], {'image': '', 'alt': ''})  # 示例默认也不显示吉祥物
        self.assertTrue(example_cfg['nav'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
