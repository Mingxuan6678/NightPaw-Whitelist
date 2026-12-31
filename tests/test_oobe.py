r"""OOBE 首次安装向导的回归测试（不启动主站、不碰真实 .env / 数据库）。

运行：
    .\.venv\Scripts\python.exe tests\test_oobe.py
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dotenv import dotenv_values
from flask import Flask

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from npwl import oobe  # noqa: E402
from npwl.oobe import wizard  # noqa: E402


class OobeTests(unittest.TestCase):
    TOKEN = 'test-oobe-token-X7k2'

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='npwl-oobe-test-')
        self.base = Path(self._tmp.name)
        self._old_base = wizard.BASE_DIR
        self._old_token = oobe.STARTUP_KEY
        self._old_announced = oobe._ANNOUNCED
        oobe._ANNOUNCED = True
        oobe.STARTUP_KEY = self.TOKEN
        wizard.reset_runtime_state()

        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='unit-test-session-secret')
        oobe.init_oobe(self.app, None)
        wizard.BASE_DIR = str(self.base)
        self.client = self.app.test_client()

    def tearDown(self):
        wizard.reset_runtime_state()
        oobe._ANNOUNCED = self._old_announced
        oobe.STARTUP_KEY = self._old_token
        wizard.BASE_DIR = self._old_base
        self._tmp.cleanup()

    # ---- helpers ---------------------------------------------------------

    def accept_license(self):
        resp = self.client.post('/oobe/license', data={'agree': 'yes'})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers['Location'].endswith('/oobe'))

    def unlock(self):
        self.accept_license()
        resp = self.client.post('/oobe', data={'key': self.TOKEN})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/oobe/step/1', resp.headers['Location'])

    def state(self):
        with self.client.session_transaction() as sess:
            sid = sess['oobe_sid']
        return wizard._states[sid]

    def fill_site(self, url='https://account.example.com',
                  username='Root_01', password='Str0ng pass#with"quote',
                  email='root@example.com'):
        if self.state()['reach'] < 2:
            self.assertEqual(self.fill_brand().status_code, 302)
        return self.client.post('/oobe/step/2', data={
            'site_url': url,
            'admin_username': username,
            'admin_email': email,
            'admin_password': password,
            'admin_password_confirm': password,
        })

    def fill_brand(self, site_name='测试站点', site_name_en='TestSite',
                   tagline='自助通行证', logo='', site_language='zh-CN'):
        return self.client.post('/oobe/step/1', data={
            'site_name': site_name, 'site_name_en': site_name_en,
            'site_tagline': tagline, 'site_logo': logo,
            'site_language': site_language,
        })

    def skip_mail(self):
        resp = self.client.post('/oobe/step/3', data={'action': 'skip'})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/oobe/step/4', resp.headers['Location'])

    def fill_public_access(self):
        return self.client.post('/oobe/step/4', data={
            'turnstile_site_key': '0x4AAAAAAA_site_key_example',
            'turnstile_secret_key': '0x4AAAAAAA_secret_key_example',
            'turnstile_hostnames': 'account.example.com,www.account.example.com',
            'ms_client_id': '11111111-2222-3333-4444-555555555555',
            'ms_client_secret': 'ms~secret~value',
            'ms_tenant': 'common',
        })

    def fill_connect(self, mode='plugin', **kwargs):
        data = {'whitelist_mode': mode}
        if mode == 'mcsm':
            data.update({
                'mcsmanager_api_url': kwargs.get('api_url', 'https://mcsm.example.com/api/protected_instance/command'),
                'mcsmanager_instance_uuid': kwargs.get('instance_uuid', 'instance-uuid-example'),
                'mcsmanager_daemon_id': kwargs.get('daemon_id', 'daemon-id-example'),
                'mcsmanager_api_key': kwargs.get('api_key', 'mcsmanager-key-example'),
            })
        return self.client.post('/oobe/step/5', data=data)

    # ---- tests -----------------------------------------------------------

    def test_license_is_mandatory_before_token(self):
        first = self.client.get('/oobe')
        self.assertEqual(first.status_code, 302)
        self.assertTrue(first.headers['Location'].endswith('/oobe/license'))

        page = self.client.get('/oobe/license')
        html = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn('必读', html)
        self.assertIn('Apache License 2.0', html)
        self.assertIn('name="agree"', html)
        self.assertIn('确认后才会进入 Token 验证', html)

        # 不勾选确认：不能进入 Token，也不能解锁
        no_agree = self.client.post('/oobe/license', data={})
        self.assertEqual(no_agree.status_code, 200)
        self.assertIn('请先阅读并勾选确认项', no_agree.get_data(as_text=True))
        skipped = self.client.post('/oobe', data={'key': self.TOKEN})
        self.assertEqual(skipped.status_code, 302)
        self.assertTrue(skipped.headers['Location'].endswith('/oobe/license'))
        with self.client.session_transaction() as sess:
            self.assertNotIn('oobe_sid', sess)
            self.assertNotIn('oobe_license_ok', sess)
        # 直接跳步骤也必须先过许可
        direct = self.client.get('/oobe/step/2')
        self.assertEqual(direct.status_code, 302)
        self.assertTrue(direct.headers['Location'].endswith('/oobe'))

        accepted = self.client.post('/oobe/license', data={'agree': 'yes'})
        self.assertEqual(accepted.status_code, 302)
        self.assertTrue(accepted.headers['Location'].endswith('/oobe'))
        with self.client.session_transaction() as sess:
            self.assertTrue(sess.get('oobe_license_ok'))
        # 已确认后再次打开许可页，只给“继续输入 Token”，不再拦人
        again = self.client.get('/oobe/license').get_data(as_text=True)
        self.assertIn('继续输入 Token', again)
        self.assertNotIn('name="agree"', again)

    def test_start_page_matches_gate_and_wrong_token_is_rejected(self):
        self.accept_license()
        resp = self.client.get('/oobe')
        html = resp.get_data(as_text=True)
        self.assertEqual(resp.status_code, 200)
        for text in ('旅程', '即将开始。', '欢迎', '键入 Token', 'OOBE-Token'):
            self.assertIn(text, html)
        self.assertIn('oobe.css', html)

        bad = self.client.post('/oobe', data={'key': 'wrong-token'})
        self.assertEqual(bad.status_code, 200)
        self.assertIn('Token 不正确', bad.get_data(as_text=True))
        with self.client.session_transaction() as sess:
            self.assertNotIn('oobe_sid', sess)

    def test_normal_routes_are_sent_to_oobe_before_unlock(self):
        for path in ('/', '/login', '/register', '/admin/'):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 302, path)
            self.assertTrue(resp.headers['Location'].endswith('/oobe'), path)
        # OOBE 的静态资源不能被劫持到验证页
        static = self.client.get('/oobe/static/oobe.css')
        self.assertEqual(static.status_code, 200)
        self.assertTrue(static.is_json is False)
        static.close()

    def test_token_attempts_are_throttled(self):
        self.accept_license()
        for _ in range(wizard.UNLOCK_MAX_FAILURES):
            resp = self.client.post('/oobe', data={'key': 'wrong-token'})
            self.assertEqual(resp.status_code, 200)
        blocked = self.client.post('/oobe', data={'key': self.TOKEN})
        self.assertEqual(blocked.status_code, 200)
        self.assertIn('尝试次数过多', blocked.get_data(as_text=True))

    def test_license_is_readable_without_unlocking(self):
        resp = self.client.get('/oobe/license')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Apache License 2.0', html)
        self.assertIn('All Rights Reserved', html)

    def test_site_validation_and_secret_never_written_to_cookie(self):
        self.unlock()
        bad = self.fill_site(url='http://public.example.com')
        self.assertEqual(bad.status_code, 200)
        self.assertIn('公网站点必须使用 https://', bad.get_data(as_text=True))
        self.assertEqual(self.state()['reach'], 2)

        # 两次密码不一致：不能写入状态，也不能把密码回显到 HTML
        resp = self.client.post('/oobe/step/2', data={
            'site_url': 'https://account.example.com',
            'admin_username': 'Root_01',
            'admin_password': 'abcdefgh',
            'admin_password_confirm': 'abcdefgX',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn('两次输入的密码不一致', resp.get_data(as_text=True))
        self.assertNotIn('abcdefgh', resp.get_data(as_text=True))
        with self.client.session_transaction() as sess:
            self.assertEqual(set(sess.keys()), {'oobe_sid', 'oobe_license_ok'})
            self.assertNotIn('abcdefgh', repr(dict(sess)))
        self.assertEqual(self.state()['reach'], 2)

        ok = self.fill_site()
        self.assertEqual(ok.status_code, 302)
        self.assertIn('/oobe/step/3', ok.headers['Location'])
        self.assertEqual(self.state()['data']['admin_password'], 'Str0ng pass#with"quote')
        with self.client.session_transaction() as sess:
            self.assertEqual(set(sess.keys()), {'oobe_sid', 'oobe_license_ok'})

    def test_public_site_requires_real_turnstile(self):
        self.unlock()
        self.assertEqual(self.fill_site().status_code, 302)
        self.skip_mail()
        empty = self.client.post('/oobe/step/4', data={})
        self.assertEqual(empty.status_code, 200)
        self.assertIn('请填写 Turnstile Site Key', empty.get_data(as_text=True))
        self.assertEqual(self.state()['reach'], 4)

        dummy = self.client.post('/oobe/step/4', data={
            'turnstile_site_key': '1x00000000000000000000AA',
            'turnstile_secret_key': '1x0000000000000000000000000000000AA',
        })
        self.assertEqual(dummy.status_code, 200)
        self.assertIn('公开测试 Key', dummy.get_data(as_text=True))
        self.assertEqual(self.state()['reach'], 4)

        ok = self.fill_public_access()
        self.assertEqual(ok.status_code, 302)
        self.assertIn('/oobe/step/5', ok.headers['Location'])

    def test_local_bypass_allowed_only_locally(self):
        self.unlock()
        self.assertEqual(self.fill_site(url='http://localhost:5000').status_code, 302)
        self.skip_mail()
        ok = self.client.post('/oobe/step/4', data={'local_bypass': '1'})
        self.assertEqual(ok.status_code, 302)
        d = self.state()['data']
        self.assertTrue(d['turnstile_disabled'])
        self.assertNotIn('turnstile_site_key', d)
        self.assertNotIn('turnstile_secret_key', d)

    def test_connection_step_offers_plugin_and_mcsm(self):
        self.unlock()
        self.assertEqual(self.fill_site().status_code, 302)
        self.skip_mail()
        self.assertEqual(self.fill_public_access().status_code, 302)
        page = self.client.get('/oobe/step/5')
        html = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn('连接 Minecraft 服务器', html)
        self.assertIn('NPWLWhitelist 插件', html)
        self.assertIn('MCSManager 下发', html)
        self.assertIn('PLUGIN TOKEN', html)
        self.assertIn('name="whitelist_mode"', html)

        missing = self.client.post('/oobe/step/5', data={'whitelist_mode': 'mcsm'})
        self.assertEqual(missing.status_code, 200)
        self.assertIn('请填写 MCSManager 的 command 接口地址', missing.get_data(as_text=True))
        self.assertEqual(self.state()['reach'], 5)

        insecure = self.fill_connect('mcsm', api_url='http://mcsm.example.com/api/protected_instance/command')
        self.assertEqual(insecure.status_code, 200)
        self.assertIn('必须使用 HTTPS', insecure.get_data(as_text=True))

        ok = self.fill_connect('mcsm')
        self.assertEqual(ok.status_code, 302)
        self.assertIn('/oobe/step/6', ok.headers['Location'])
        d = self.state()['data']
        self.assertEqual(d['whitelist_mode'], 'mcsm')
        self.assertEqual(d['mcsmanager_api_url'], 'https://mcsm.example.com/api/protected_instance/command')
        self.assertNotIn('plugin_api_key', d)

        done = self.client.post('/oobe/step/6', data={})
        self.assertEqual(done.status_code, 302)
        self.assertIn('/oobe/complete', done.headers['Location'])
        values = dotenv_values(self.base / '.env', interpolate=False)
        self.assertEqual(values['WHITELIST_MODE'], 'mcsm')
        self.assertEqual(values['MCSMANAGER_INSTANCE_UUID'], 'instance-uuid-example')
        self.assertEqual(values['MCSMANAGER_DAEMON_ID'], 'daemon-id-example')
        self.assertEqual(values['MCSMANAGER_API_KEY'], 'mcsmanager-key-example')
        self.assertEqual(values['OUT_SERVER'], 'False')
        self.assertNotIn('PLUGIN_API_KEY', values)
        html = self.client.get('/oobe/complete').get_data(as_text=True)
        self.assertIn('接入方式：MCSManager 下发', html)
        self.assertNotIn('PLUGIN TOKEN', html)
        self.assertNotIn('mcsmanager-key-example', html)

    def test_oobe_auto_restarts_when_supervised(self):
        self.unlock()
        self.assertEqual(self.fill_site().status_code, 302)
        self.skip_mail()
        self.assertEqual(self.fill_public_access().status_code, 302)
        self.assertEqual(self.fill_connect('plugin').status_code, 302)

        with mock.patch.object(wizard, 'schedule_supervised_restart', return_value=True) as scheduled:
            done = self.client.post('/oobe/step/6', data={})
            self.assertEqual(done.status_code, 302)
            self.assertIn('/oobe/complete', done.headers['Location'])
            scheduled.assert_called_once_with()

        self.assertTrue(self.state()['result']['auto_restart'])
        html = self.client.get('/oobe/complete').get_data(as_text=True)
        self.assertIn('自动重启已触发', html)
        self.assertIn('PLUGIN TOKEN', html)
        self.assertIn('本页不会自动刷新', html)
        self.assertNotIn('回到运行服务的终端', html)

    def test_full_public_flow_writes_exclusive_private_env(self):
        self.unlock()
        self.assertEqual(self.fill_site().status_code, 302)
        smtp = self.client.post('/oobe/step/3', data={
            'action': 'next',
            'smtp_server': 'smtp.example.com',
            'smtp_port': '465',
            'smtp_username': 'mailer@example.com',
            'smtp_password': 'smtp auth code#123',
            'from_email': 'no-reply@example.com',
        })
        self.assertEqual(smtp.status_code, 302)
        self.assertIn('/oobe/step/4', smtp.headers['Location'])
        self.assertEqual(self.fill_public_access().status_code, 302)
        self.assertEqual(self.fill_connect().status_code, 302)
        review = self.client.get('/oobe/step/6')
        self.assertEqual(review.status_code, 200)
        for text in ('account.example.com', 'Root_01', 'smtp.example.com', '已配置'):
            self.assertIn(text, review.get_data(as_text=True))
        self.assertIn('account.example.com +1', review.get_data(as_text=True))
        self.assertIn('NPWLWhitelist 插件', review.get_data(as_text=True))
        self.assertNotIn('Str0ng pass#with"quote', review.get_data(as_text=True))

        done = self.client.post('/oobe/step/6', data={
            'trust_proxy_hops': '1', 'secure_cookie': '1',
        })
        self.assertEqual(done.status_code, 302)
        self.assertIn('/oobe/complete', done.headers['Location'])
        env_path = self.base / '.env'
        self.assertTrue(env_path.exists())
        if os.name != 'nt':
            self.assertEqual(env_path.stat().st_mode & 0o777, 0o600)

        values = dotenv_values(env_path, interpolate=False)
        self.assertEqual(values['ADMIN_USERNAME'], 'Root_01')
        self.assertEqual(values['ADMIN_PASSWORD'], 'Str0ng pass#with"quote')
        self.assertEqual(values['ADMIN_EMAIL'], 'root@example.com')
        self.assertEqual(values['ENABLE_ADMIN'], 'True')
        self.assertEqual(values['OAUTH_ISSUER'], 'https://account.example.com')
        self.assertEqual(values['WHITELIST_MODE'], 'plugin')
        self.assertEqual(values['OUT_SERVER'], 'False')
        self.assertEqual(values['DEBUG'], 'False')
        self.assertGreaterEqual(len(values['PLUGIN_API_KEY']), 32)
        self.assertEqual(len(values['SECRET_KEY']), 64)
        self.assertEqual(values['SMTP_SERVER'], 'smtp.example.com')
        self.assertEqual(values['SMTP_PASSWORD'], 'smtp auth code#123')
        self.assertEqual(values['MS_CLIENT_SECRET'], 'ms~secret~value')
        self.assertEqual(values['TURNSTILE_SITE_KEY'], '0x4AAAAAAA_site_key_example')
        self.assertEqual(values['TURNSTILE_HOSTNAMES'], 'account.example.com,www.account.example.com')
        self.assertEqual(values['TRUST_PROXY_HOPS'], '1')
        self.assertEqual(values['SESSION_COOKIE_SECURE'], 'True')
        self.assertNotIn('TURNSTILE_DISABLED', values)
        front = json.loads((self.base / 'frontend.json').read_text(encoding='utf-8'))
        self.assertEqual(front['server']['name'], '测试站点')
        self.assertEqual(front['server']['name_en'], 'TestSite')
        self.assertEqual(front['server']['description'], '自助通行证')
        self.assertEqual(front['server']['language'], 'zh-CN')
        self.assertNotIn('SITE_NAME', values)  # 前端品牌配置不再写进 .env

        html = self.client.get('/oobe/complete').get_data(as_text=True)
        self.assertIn('配置已写入', html)
        self.assertIn('Root_01', html)
        self.assertIn('PLUGIN TOKEN', html)
        self.assertIn(values['PLUGIN_API_KEY'], html)
        self.assertEqual(self.state()['data'], {})
        self.assertNotIn('Str0ng pass#with"quote', html)

        before = env_path.read_bytes()
        again = self.client.post('/oobe/step/6', data={})
        self.assertEqual(again.status_code, 302)
        self.assertIn('/oobe/complete', again.headers['Location'])
        self.assertEqual(env_path.read_bytes(), before)

    def test_existing_env_is_never_overwritten(self):
        self.unlock()
        self.assertEqual(self.fill_site().status_code, 302)
        self.skip_mail()
        self.assertEqual(self.fill_public_access().status_code, 302)
        self.assertEqual(self.fill_connect().status_code, 302)
        env_path = self.base / '.env'
        env_path.write_text('KEEP=me\n', encoding='utf-8')
        resp = self.client.post('/oobe/step/6', data={})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers['Location'].endswith('/oobe'))
        self.assertEqual(env_path.read_text(encoding='utf-8'), 'KEEP=me\n')
        self.assertFalse(self.state()['completed'])
        # 即使换一个没有会话的浏览器，也只会看到“请重启”，不会再次要求填 Token
        fresh = self.app.test_client()
        page = fresh.get('/oobe')
        self.assertEqual(page.status_code, 200)
        self.assertIn('配置已写好', page.get_data(as_text=True))
        self.assertIn('等待重启', page.get_data(as_text=True))

    def test_branding_step_validates_and_writes_env_overrides(self):
        self.unlock()
        page = self.client.get('/oobe/step/1').get_data(as_text=True)
        for text in ('站点名称与 Logo', 'name="site_name"', 'name="site_logo"', 'name="site_language"'):
            self.assertIn(text, page)

        empty_name = self.fill_brand(site_name='')
        self.assertEqual(empty_name.status_code, 200)
        self.assertIn('请给站点起个名字', empty_name.get_data(as_text=True))
        bad_logo = self.fill_brand(logo='http://example.com/logo.png')
        self.assertEqual(bad_logo.status_code, 200)
        self.assertIn('Logo 只支持站内路径', bad_logo.get_data(as_text=True))
        bad_lang = self.fill_brand(site_language='not-a-locale')
        self.assertEqual(bad_lang.status_code, 200)
        self.assertIn('语言文件不存在', bad_lang.get_data(as_text=True))
        self.assertEqual(self.state()['reach'], 1)

        ok = self.fill_brand(site_name='星港', site_name_en='StarPort',
                             tagline='一路顺风', logo='/static/images/my-logo.png')
        self.assertEqual(ok.status_code, 302)
        self.assertIn('/oobe/step/2', ok.headers['Location'])
        self.assertEqual(self.state()['data']['site_name'], '星港')
        self.assertEqual(self.state()['data']['site_logo'], '/static/images/my-logo.png')
        self.assertEqual(self.fill_site().status_code, 302)
        self.skip_mail()
        self.assertEqual(self.fill_public_access().status_code, 302)
        self.assertEqual(self.fill_connect().status_code, 302)
        self.assertEqual(self.client.post('/oobe/step/6', data={}).status_code, 302)
        values = dotenv_values(self.base / '.env', interpolate=False)
        front = json.loads((self.base / 'frontend.json').read_text(encoding='utf-8'))
        self.assertEqual(front['server']['name'], '星港')
        self.assertEqual(front['server']['name_en'], 'StarPort')
        self.assertEqual(front['server']['description'], '一路顺风')
        self.assertEqual(front['server']['logo'], '/static/images/my-logo.png')
        self.assertEqual(front['server']['language'], 'zh-CN')
        self.assertGreaterEqual(len(front['nav']), 5)   # 新建 frontend.json 时带完整默认导航
        self.assertNotIn('SITE_NAME', values)

    def test_frontend_is_created_from_example_when_missing(self):
        example = (ROOT / 'frontend.example.json').read_text(encoding='utf-8')
        expected = json.loads(example)
        (self.base / 'frontend.example.json').write_text(example, encoding='utf-8')

        self.unlock()
        self.assertEqual(self.fill_brand(
            site_name='星港', site_name_en='StarPort', tagline='一路顺风',
            logo='/static/images/my-logo.png',
        ).status_code, 302)
        self.assertEqual(self.fill_site().status_code, 302)
        self.skip_mail()
        self.assertEqual(self.fill_public_access().status_code, 302)
        self.assertEqual(self.fill_connect().status_code, 302)
        self.assertEqual(self.client.post('/oobe/step/6', data={}).status_code, 302)

        frontend = self.base / 'frontend.json'
        self.assertTrue(frontend.exists())
        saved = json.loads(frontend.read_text(encoding='utf-8'))
        self.assertEqual(set(saved), set(expected))
        self.assertEqual(saved['links'], expected['links'])
        self.assertEqual(saved['nav'], expected['nav'])
        self.assertEqual(saved['mascot'], expected['mascot'])
        self.assertEqual(saved['server']['name'], '星港')
        self.assertEqual(saved['server']['logo'], '/static/images/my-logo.png')
        self.assertEqual(saved['server']['language'], 'zh-CN')

    def test_invalid_edit_does_not_destroy_previous_valid_state(self):
        self.unlock()
        self.assertEqual(self.fill_site(url='https://good.example.com').status_code, 302)
        resp = self.client.post('/oobe/step/2', data={
            'site_url': 'http://not-https.example.com',
            'admin_username': 'Root_01',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn('公网站点必须使用 https://', resp.get_data(as_text=True))
        d = self.state()['data']
        self.assertEqual(d['site_url'], 'https://good.example.com')
        self.assertEqual(d['admin_username'], 'Root_01')
        self.assertEqual(self.state()['reach'], 3)

    def test_mail_skip_is_real_and_clears_previous_settings(self):
        self.unlock()
        self.assertEqual(self.fill_site().status_code, 302)
        saved = self.client.post('/oobe/step/3', data={
            'action': 'next',
            'smtp_server': 'smtp.example.com',
            'smtp_port': '465',
            'smtp_username': 'mailer@example.com',
            'smtp_password': 'auth-code',
        })
        self.assertEqual(saved.status_code, 302)
        skipped = self.client.post('/oobe/step/3', data={'action': 'skip'})
        self.assertEqual(skipped.status_code, 302)
        self.assertIn('仍然跳过', self.client.get('/oobe/step/3').get_data(as_text=True))
        d = self.state()['data']
        self.assertFalse(d['smtp_enabled'])
        self.assertNotIn('smtp_password', d)
        self.assertNotIn('smtp_server', d)

    def test_optional_secrets_can_be_kept_on_revisit(self):
        self.unlock()
        self.assertEqual(self.fill_site().status_code, 302)
        self.assertEqual(self.client.post('/oobe/step/3', data={
            'action': 'next', 'smtp_server': 'smtp.example.com', 'smtp_port': '465',
            'smtp_username': 'mailer@example.com', 'smtp_password': 'first-auth-code',
        }).status_code, 302)
        # 回来改发件地址，授权码留空：沿用已保存的那一份
        again = self.client.post('/oobe/step/3', data={
            'action': 'next', 'smtp_server': 'smtp.example.com', 'smtp_port': '465',
            'smtp_username': 'mailer@example.com', 'smtp_password': '',
            'from_email': 'noreply@example.com',
        })
        self.assertEqual(again.status_code, 302)
        self.assertEqual(self.state()['data']['smtp_password'], 'first-auth-code')
        self.assertEqual(self.state()['data']['from_email'], 'noreply@example.com')

        self.assertEqual(self.fill_public_access().status_code, 302)
        revisit = self.client.post('/oobe/step/4', data={
            'turnstile_site_key': '0x4AAAAAAA_site_key_example',
            'turnstile_secret_key': '',
            'turnstile_hostnames': 'account.example.com',
            'ms_client_id': '11111111-2222-3333-4444-555555555555',
            'ms_client_secret': '',
            'ms_tenant': 'common',
        })
        self.assertEqual(revisit.status_code, 302)
        d = self.state()['data']
        self.assertEqual(d['turnstile_secret_key'], '0x4AAAAAAA_secret_key_example')
        self.assertEqual(d['ms_client_secret'], 'ms~secret~value')


if __name__ == '__main__':
    unittest.main(verbosity=2)
