# -*- coding: utf-8 -*-
"""不能破的底线：隐私脱敏和三级警告、只接受本机页面的请求、密钥不外露、三种接口协议。
服务和假模型都开在 127.0.0.1 的随机端口上，不联网。"""
import http.client
import http.server
import json
import os
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import ai_providers as ai
import db
import privacy
import resume
import server
from test_model_roles import FakeKeychain

CARD = '110101200001011234'
RESUME = '''基本信息
姓名：林小满
证件号码：%s
手机号码：138 0013 8000
电子邮箱：xiaoman@example.com
现居住地址：示例市示例区幸福路 1 号

家庭成员1：母亲
姓名：陈小雨
联系电话：139-0013-9000

自我评价：可以打我手机 13800138000 联系。
''' % CARD


class Mask(unittest.TestCase):
    def test_spaced_phone_and_free_text(self):
        import autofill as af
        out = af.Masker(RESUME).mask(RESUME)
        for secret in (CARD, '138 0013 8000', '13800138000', '139-0013-9000', 'xiaoman@example.com', '幸福路'):
            self.assertNotIn(secret, out)
        self.assertIn('姓名：林小满', out)          # 姓名不遮，README 里写明了

    def test_redact_and_restore(self):
        text, mp = resume.redact(RESUME)
        self.assertNotIn(CARD, text)
        self.assertNotIn('0013', text)
        self.assertEqual(resume.restore(text, mp), RESUME)


class Warnings(unittest.TestCase):
    def setUp(self):
        p = patch.object(privacy, 'FILE', os.path.join(tempfile.mkdtemp(), 'privacy.json'))
        p.start()
        self.addCleanup(p.stop)
        privacy.turn_on()
        self.addCleanup(privacy.turn_on)

    def test_three_levels(self):
        self.assertTrue(privacy.mask_on())                  # 默认脱敏
        privacy.gate()
        with self.assertRaises(ValueError):
            privacy.turn_off('好')                          # 不完整输入那句话就关不掉
        self.assertTrue(privacy.mask_on())
        privacy.turn_off(privacy.OFF_PHRASE)
        self.assertEqual(privacy.need(), 'each')
        with self.assertRaises(privacy.PrivacyBlocked):
            privacy.gate()                                  # 每次开始前都要先看警告
        privacy.ack()
        privacy.gate()
        with self.assertRaises(ValueError):
            privacy.snooze('不再提醒')
        privacy.snooze(privacy.SNOOZE_PHRASE)
        self.assertEqual(privacy.need(), '')
        with patch.object(privacy.time, 'time', return_value=time.time() + privacy.SNOOZE_SECONDS + 5):
            self.assertEqual(privacy.need(), 'weekly')      # 一周到了，全屏警告回来
        privacy.turn_on()
        self.assertEqual((privacy.mask_on(), privacy.need()), (True, ''))

    def test_broken_file_means_masked(self):
        with open(privacy.FILE, 'w', encoding='utf-8') as f:
            f.write('{坏的')
        self.assertTrue(privacy.mask_on())


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = db.Store(tempfile.mkdtemp(), dict(db.DEFAULT_CONFIG))
        db.write_xlsx(cls.store.path, [], [], cls.store.cfg)
        cls.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.ps = [patch.object(server, 'STORE', cls.store), patch.object(server, 'PORT', cls.port), patch.object(server.Handler, 'log_message', lambda *a: None)]
        for p in cls.ps:
            p.start()
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        for p in cls.ps:
            p.stop()

    def req(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        h = {'Host': '127.0.0.1:%d' % self.port}
        h.update({k.replace('_', '-'): v for k, v in headers.items()})
        c.request(method, path, None if body is None else json.dumps(body), h)
        r = c.getresponse()
        out = r.status, r.read().decode('utf-8', 'replace')
        c.close()
        return out

    def test_pages_open(self):
        for path in server.PAGES:
            self.assertEqual(self.req('GET', path)[0], 200, path)

    def test_only_own_pages_can_write(self):
        ok = {'X_Toudi_Request': '1'}
        self.assertEqual(self.req('POST', '/api/privacy/status', {}, **ok)[0], 200)
        self.assertEqual(self.req('POST', '/api/privacy/status', {})[0], 403)                                       # 没有自定义请求头
        self.assertEqual(self.req('POST', '/api/privacy/status', {}, Origin='https://evil.example', **ok)[0], 403)  # 别的网站发来的
        self.assertEqual(self.req('POST', '/api/privacy/status', {}, Host='evil.example:%d' % self.port, **ok)[0], 403)   # DNS 重绑定
        self.assertEqual(self.req('GET', '/api/jobs', Host='evil.example')[0], 403)

    def test_no_path_escape(self):
        for path in ('/../config.json', '/%2e%2e/config.json', '/static/../app/server.py', '/../data/privacy.json'):
            code, body = self.req('GET', path)
            self.assertEqual(code, 404, path)


class Fake(http.server.BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        Fake.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        if self.path.endswith('/messages'):
            out = {'content': [{'type': 'text', 'text': '{"a":1}'}], 'stop_reason': 'end_turn', 'usage': {'input_tokens': 3, 'output_tokens': 2}}
        elif self.path.endswith('/responses'):
            out = {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"a":1}'}]}], 'usage': {'input_tokens': 3, 'output_tokens': 2}}
        else:
            out = {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"a":1}'}}], 'usage': {'prompt_tokens': 3, 'completion_tokens': 2}}
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Protocols(unittest.TestCase):
    def setUp(self):
        FakeKeychain.store = {}
        ai._session_keys.clear()
        self.addCleanup(ai._session_keys.clear)
        Fake.seen = []
        for p in (patch('ai_providers.SETTINGS_FILE', os.path.join(tempfile.mkdtemp(), 's.json')), patch('ai_providers.Keychain', FakeKeychain)):
            p.start()
            self.addCleanup(p.stop)
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = 'http://127.0.0.1:%d/v1' % self.httpd.server_address[1]

    def test_custom_speaks_all_three(self):
        ai.save_key('custom', 'secret-key-abc123', 'session')
        for proto, path in (('chat', '/v1/chat/completions'), ('responses', '/v1/responses'), ('anthropic', '/v1/messages')):
            ai.save_settings(active='custom', provider='custom', model='m1', custom={'base': self.base, 'protocol': proto})
            text, usage = ai.chat([{'role': 'system', 'content': '规则'}, {'role': 'user', 'content': '你好'}])
            self.assertEqual((text, usage['input'], usage['output']), ('{"a":1}', 3, 2), proto)
            got, headers, body = Fake.seen[-1]
            self.assertEqual(got, path)
            self.assertIn('secret-key-abc123', headers.get('x-api-key', '') + headers.get('authorization', ''))
            self.assertEqual(body['model'], 'm1')
        self.assertNotIn('secret-key', json.dumps(ai.status()))
        with open(ai.SETTINGS_FILE, encoding='utf-8') as f:
            self.assertNotIn('secret-key', f.read())

    def test_five_families_and_plan_warning(self):
        ps = ai.status()['providers']
        self.assertEqual({p['family'] for p in ps}, {'glm', 'kimi', 'deepseek', 'openai', 'anthropic', 'custom'})
        for p in ps:
            self.assertTrue(p['buy'], p['id'])              # 每一家都告诉用户买什么
            if p['plan'] == 'coding':
                self.assertTrue(p['warn'], p['id'])
                self.assertTrue(p['warn_short'], p['id'])
        self.assertEqual(ai.load_settings()['active'], 'glm')   # 默认是标准 API，不是套餐


class NothingPersonal(unittest.TestCase):
    def test_repo_ships_without_data(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
        with open(os.path.join(root, '.gitignore'), encoding='utf-8') as f:
            self.assertIn('/data/', f.read().split())
        for name in os.listdir(os.path.join(root, 'app')):
            if name.endswith('.py'):
                with open(os.path.join(root, 'app', name), encoding='utf-8') as f:
                    self.assertFalse(re.search(r'(?<!\d)1[3-9]\d{9}(?!\d)', f.read()), name)


if __name__ == '__main__':
    unittest.main()
