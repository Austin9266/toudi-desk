# -*- coding: utf-8 -*-
"""智谱密钥 {ID}.{secret}、Coding 套餐接口、按业务码区分报错。不联网。"""
import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import ai_providers as ai
from test_model_roles import FakeKeychain


def glm_err(http, code, msg):
    return urllib.error.HTTPError('u', http, 'x', {}, io.BytesIO(json.dumps({'error': {'code': code, 'message': msg}}, ensure_ascii=False).encode()))


class T(unittest.TestCase):
    def setUp(self):
        FakeKeychain.store = {}
        ai._session_keys.clear()
        d = tempfile.mkdtemp()
        for p in (patch('ai_providers.SETTINGS_FILE', os.path.join(d, 's.json')), patch('ai_providers.Keychain', FakeKeychain)):
            p.start(); self.addCleanup(p.stop)

    def test_full_key(self):
        self.assertEqual(ai.glm_full_key('abc.def'), 'abc.def')
        self.assertEqual(ai.glm_full_key('secret123', '5ae3fa37d1fc46ea'), '5ae3fa37d1fc46ea.secret123')
        self.assertEqual(ai.glm_full_key('5ae3fa37d1fc46ea.s', '5ae3fa37d1fc46ea'), '5ae3fa37d1fc46ea.s')
        for bad in [('secret123', None), ('a.b', 'zzzzzzzzzz'), ('.b', None), ('s123', 'id-has-dash')]:
            with self.assertRaises(ai.AIError):
                ai.glm_full_key(*bad)

    def test_save_key_strict_and_shape(self):
        with self.assertRaises(ai.AIError):
            ai.save_key('glm', 'onlysecret1', 'keychain', require_full=True)
        ai.save_key('glm', 'onlysecret1', 'keychain')  # 旧调用（测试 / 脚本）不变
        self.assertFalse(ai.key_shape('glm')['complete'])
        p = [x for x in ai.status()['providers'] if x['id'] == 'glm'][0]
        self.assertFalse(p['key_shape']['complete'])
        ai.save_key('glm', 'onlysecret1', 'keychain', key_id='5ae3fa37d1fc46ea', require_full=True)
        self.assertEqual(ai.get_key('glm'), '5ae3fa37d1fc46ea.onlysecret1')
        p = [x for x in ai.status()['providers'] if x['id'] == 'glm'][0]
        self.assertTrue(p['key_shape']['complete'])
        self.assertNotIn('onlysecret1', json.dumps(ai.status()))
        self.assertIsNone(ai.key_shape('deepseek'))

    def test_plan_is_its_own_provider(self):
        s = ai.load_settings()
        self.assertEqual(ai._base('glm', s), 'https://open.bigmodel.cn/api/paas/v4')
        self.assertEqual(ai._base('glm-coding', s), 'https://open.bigmodel.cn/api/coding/paas/v4')
        plan = [x for x in ai.status()['providers'] if x['id'] == 'glm-coding'][0]
        self.assertTrue(plan['plan'])                      # 页面靠它显示红色提醒

    def test_error_codes(self):
        e = ai._http_error(glm_err(429, '1113', '余额不足或无可用资源包,请充值。'), '智谱 GLM', 'glm', 'glm-5.3')
        self.assertEqual(e.biz_code, '1113')
        self.assertIn('glm-5.3', str(e)); self.assertIn('适用模型', str(e)); self.assertIn('编码套餐', str(e))
        self.assertNotIn('太频繁', str(e))
        e = ai._http_error(glm_err(429, '1302', '并发过高'), '智谱 GLM', 'glm', 'glm-5.3')
        self.assertIn('不是额度问题', str(e))
        e = ai._http_error(glm_err(401, '1000', '身份验证失败'), '智谱 GLM', 'glm', 'glm-5.3')
        self.assertIn('ID', str(e))
        e = ai._http_error(glm_err(429, '1113', '余额不足或无可用资源包,请充值。'), '智谱 GLM', 'glm', None, None, '/web_search')
        self.assertIn('按次收费', str(e)); self.assertIn('浏览器', str(e))
        e = ai._http_error(glm_err(429, '9999', 'x'), 'DeepSeek', 'deepseek', 'm')
        self.assertIn('太频繁', str(e))


if __name__ == '__main__':
    unittest.main()
