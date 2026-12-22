# -*- coding: utf-8 -*-
"""图像识别 / 信息处理两种模型的分离；会思考的模型的额度、模型下拉列表。
不联网：_http 用假的，钥匙串用内存假货，设置文件放临时目录。"""
import datetime
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import ai_providers as ai
import cleanup_rules as cr
import intake
import job_eval

PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
TODAY = datetime.date(2026, 11, 29)


class FakeKeychain:
    store = {}

    def __init__(self, service='', account=''):
        self.service = service

    def exists(self):
        return self.service in self.store

    def get(self):
        return self.store.get(self.service)

    def set(self, v):
        self.store[self.service] = v

    def delete(self):
        self.store.pop(self.service, None)


def reply(body, finish='stop', pt=100, ct=20, reasoning=None):
    msg = {'content': body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)}
    if reasoning:
        msg['reasoning_content'] = reasoning
    return {'choices': [{'finish_reason': finish, 'message': msg}], 'usage': {'prompt_tokens': pt, 'completion_tokens': ct}}


def http_error(code, detail):
    e = ai.AIError('HTTP %s' % code)
    e.http_code = code
    e.detail = detail
    return e


def has_image(body):
    return any(isinstance(m.get('content'), list) and any(p.get('type') == 'image_url' for p in m['content']) for m in body['messages'])


class Base(unittest.TestCase):
    def setUp(self):
        FakeKeychain.store = {}
        ai._session_keys.clear()
        d = tempfile.mkdtemp()
        p = patch('ai_providers.SETTINGS_FILE', os.path.join(d, 'ai_settings.json')); p.start(); self.addCleanup(p.stop)
        p = patch('ai_providers.Keychain', FakeKeychain); p.start(); self.addCleanup(p.stop)
        for cache in (ai._CAPS, ai._MODEL_CACHE):  # 运行期学到的模型特性 / 模型列表缓存，测试之间不串
            cache.clear(); self.addCleanup(cache.clear)
        self.calls = []

    def fake_http(self, answers):
        """answers: 依次返回的内容（异常就抛出，dict 带 choices 的原样返回）；记录每次请求发给了哪家、哪个模型、有没有图。"""
        answers = list(answers)

        def http(pid, path, key, body=None, timeout=0, settings=None):
            self.calls.append({'pid': pid, 'model': body['model'], 'image': has_image(body), 'body': body, 'timeout': timeout})
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a if isinstance(a, dict) and 'choices' in a else reply(a)
        return http

    def separate(self, provider='glm', model='glm-5.1'):
        ai.save_settings(active='deepseek', provider='deepseek', model='deepseek-flash')
        ai.save_settings(text_separate=True, text_provider=provider, text_model=model)


class Settings(Base):
    def test_defaults_same_and_old_file_ok(self):
        with open(ai.SETTINGS_FILE, 'w', encoding='utf-8') as f:  # 旧版文件：没有 text 这一项
            json.dump({'active': 'deepseek', 'models': {'deepseek': 'deepseek-flash'}, 'custom_base': ''}, f)
        s = ai.load_settings()
        self.assertFalse(s['text']['separate'])
        self.assertEqual(ai.resolve('text'), ai.resolve('vision'))
        self.assertEqual(ai.resolve('vision'), ('deepseek', 'deepseek-flash'))
        self.assertEqual(s['text']['models']['deepseek'], 'deepseek-v4-pro')  # 打开单独指定时的默认文本模型

    def test_save_round_trip_and_validation(self):
        self.separate('glm', 'glm-5.1')
        self.assertEqual(ai.resolve('text'), ('glm', 'glm-5.1'))
        self.assertEqual(ai.resolve('vision'), ('deepseek', 'deepseek-flash'))
        ai.save_settings(text_provider='deepseek', text_model='deepseek-v4-pro')
        self.assertEqual(ai.resolve('text'), ('deepseek', 'deepseek-v4-pro'))
        self.assertEqual(ai.load_settings()['text']['models']['glm'], 'glm-5.1')  # 每家各记各的模型名
        ai.save_settings(text_separate=False)
        self.assertEqual(ai.resolve('text'), ('deepseek', 'deepseek-flash'))
        for bad in [dict(text_provider='nobody'), dict(text_model='bad model!'), dict(text_separate='yes')]:
            with self.assertRaises(ai.AIError):
                ai.save_settings(**bad)
        with open(ai.SETTINGS_FILE, encoding='utf-8') as f:
            self.assertNotIn('key', f.read().lower())

    def test_status_and_pipeline_info(self):
        self.separate('glm', 'glm-5.1')
        ai.save_key('deepseek', 'fake-testing-key', 'session')
        st = ai.status()
        self.assertTrue(st['text']['separate'])
        self.assertEqual((st['text']['effective']['id'], st['text']['effective']['model']), ('glm', 'glm-5.1'))
        self.assertFalse(st['text']['effective']['configured'])
        info = ai.pipeline_info(has_images=True)
        self.assertFalse(info['configured']); self.assertEqual(info['missing'], ['智谱 GLM']); self.assertIn('看图', info['name'])
        ai.save_key('glm', 'fake-testing-key2', 'session')
        self.assertTrue(ai.pipeline_info(has_images=True)['configured'])
        self.assertNotIn('fake-testing', json.dumps(ai.status()))
        # 不分离时只要图像识别那一家有密钥
        ai.save_settings(text_separate=False)
        ai.delete_key('glm')
        info = ai.pipeline_info(has_images=True)
        self.assertTrue(info['configured']); self.assertFalse(info['separate'])


class Routing(Base):
    def test_text_only_goes_to_text_model(self):
        self.separate('glm', 'glm-5.1')
        ai.save_key('deepseek', 'k-deepseek-1', 'session'); ai.save_key('glm', 'k-glm-12345', 'session')
        with patch('ai_providers._http', self.fake_http(['{"a":1}', '{"b":2}'])):
            _, u1 = ai.chat([{'role': 'user', 'content': 'x'}])
            _, u2 = ai.chat([ai.user_message('看图', [PNG])])
        self.assertEqual((self.calls[0]['pid'], self.calls[0]['model'], u1['role']), ('glm', 'glm-5.1', 'text'))
        self.assertEqual((self.calls[1]['pid'], self.calls[1]['model'], u2['role']), ('deepseek', 'deepseek-flash', 'vision'))

    def test_default_is_unchanged_single_call(self):
        ai.save_settings(active='deepseek', provider='deepseek', model='deepseek-flash')
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        with patch('ai_providers._http', self.fake_http(['{"rows":[]}'])):
            out, usage = ai.analyze('整理', [PNG, PNG])
        self.assertEqual(len(self.calls), 1); self.assertTrue(self.calls[0]['image'])
        self.assertEqual(self.calls[0]['model'], 'deepseek-flash'); self.assertNotIn('vision', usage)

    def test_separate_two_stage(self):
        self.separate('glm', 'glm-5.1')
        ai.save_key('deepseek', 'k-deepseek-1', 'session'); ai.save_key('glm', 'k-glm-12345', 'session')
        imgs = [PNG] * 5  # 每 3 张一批 → 两次看图
        with patch('ai_providers._http', self.fake_http(['【图片 1】甲公司 2027 校招', '【图片 4】截止 11 月 30 日', '{"rows":[]}'])):
            out, usage = ai.analyze('请整理', imgs, json_mode=True)
        self.assertEqual([c['pid'] for c in self.calls], ['deepseek', 'deepseek', 'glm'])
        self.assertTrue(self.calls[0]['image'] and self.calls[1]['image']); self.assertFalse(self.calls[2]['image'])
        self.assertNotIn('response_format', self.calls[0]['body'])  # 转写不要求 JSON
        self.assertIn('N 从 4 开始', self.calls[1]['body']['messages'][0]['content'][0]['text'])
        final = self.calls[2]['body']['messages'][0]['content']
        self.assertIn('请整理', final); self.assertIn('甲公司 2027 校招', final); self.assertIn('截止 11 月 30 日', final)
        self.assertEqual(ai.parse_json(out), {'rows': []})
        self.assertEqual((usage['input'], usage['output']), (300, 60))
        self.assertEqual(usage['vision']['model'], 'deepseek-flash'); self.assertEqual(usage['model'], 'glm-5.1')
        self.assertIn('看图 DeepSeek', usage['display']); self.assertIn('分析 智谱 GLM', usage['display'])

    def test_missing_text_key_fails_before_paid_vision_call(self):
        self.separate('glm', 'glm-5.1')
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        with patch('ai_providers._http', self.fake_http([])):
            with self.assertRaisesRegex(ai.AIError, '智谱 GLM'):
                ai.analyze('请整理', [PNG])
        self.assertEqual(self.calls, [])

    def test_test_connection_uses_text_model(self):
        self.separate('deepseek', 'deepseek-v4-pro')
        ai.save_key('deepseek', 'k-deepseek-1', 'session')

        def http(pid, path, key, body=None, timeout=0, settings=None):
            return reply('可用') if body else {'data': [{'id': 'deepseek-flash'}, {'id': 'deepseek-v4-pro'}]}
        with patch('ai_providers._http', http):
            self.assertIn('deepseek-v4-pro', ai.test('deepseek', role='text')['message'])
            self.assertIn('deepseek-flash', ai.test('deepseek')['message'])


class Recruit(Base):
    def test_intake_two_stage_keeps_url_whitelist(self):
        self.separate('glm', 'glm-5.1')
        ai.save_key('deepseek', 'k-deepseek-1', 'session'); ai.save_key('glm', 'k-glm-12345', 'session')
        rows = {'rows': [{'单位名称': '甲公司', '可投递岗位': '产品', '投递网址': 'https://made.up/apply', '投递截止时间': '2026-11-30'}], 'notes': ''}
        with patch('local_vision.available', return_value=False), \
                patch('ai_providers._http', self.fake_http(['【图片 1】甲公司产品岗 网申 https://made.up/apply', rows])):
            out = intake.recognize('', [], [PNG], today=TODAY)
        self.assertEqual(len(self.calls), 2)
        r = out['rows'][0]
        self.assertEqual(r['投递网址'], '')  # 只在转写稿里出现的网址不算“原文”，照旧清空
        self.assertTrue(any('不在原文' in x for x in r['_issues']))
        self.assertIn('看图', out['ai']['display'])

    def test_intake_reports_which_key_is_missing(self):
        self.separate('glm', 'glm-5.1')
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        with patch('local_vision.available', return_value=False), patch('ai_providers._http', self.fake_http([])):
            out = intake.recognize('某公司 2027 校招 产品岗 https://a.com/x', [], [], today=TODAY)
        self.assertEqual(self.calls, [])
        self.assertTrue(any('智谱 GLM 还没有配置' in w for w in out['warnings']))


class NothingChosen(Base):
    """一家都没填密钥时，不能显示成正在用默认的那家；填好第一把密钥就自动启用那一家。"""

    def setUp(self):
        super().setUp()
        ai._session_keys.clear()
        FakeKeychain.store = {}

    def test_no_key_names_no_provider(self):
        st = ai.status()
        self.assertFalse(st['ready'])
        self.assertFalse(st['scopes']['autofill']['ready'])
        info = ai.pipeline_info(True)
        self.assertEqual((info['configured'], info['missing'], info['name']), (False, ['AI'], '还没有配置'))
        with self.assertRaises(ai.AIError) as e:
            ai.get_key('glm')
        self.assertNotIn('智谱', str(e.exception))

    def test_first_key_turns_that_provider_on(self):
        ai.save_key('kimi', 'k-kimi-12345', 'session')
        st = ai.status()
        self.assertTrue(st['ready'])
        self.assertEqual(st['active'], 'kimi')
        ai.save_key('deepseek', 'k-deepseek-1', 'session')      # 已经有能用的了：不擅自换
        self.assertEqual(ai.status()['active'], 'kimi')


class Salary(unittest.TestCase):
    def test_norm_salary(self):
        self.assertEqual(job_eval.norm_salary('约12–16万/年（未披露；把握：低）', '估算'), '估算：约12–16万/年（未披露；把握：低）')
        self.assertEqual(job_eval.norm_salary('约18–25万/年（公告）', '披露'), '披露：约18–25万/年（公告）')
        self.assertEqual(job_eval.norm_salary('估算：约8–10K/月', '披露'), '估算：约8–10K/月')
        self.assertTrue(job_eval.norm_salary('', None).startswith('估算'))
        self.assertTrue(job_eval.norm_salary('未披露，按同类岗位约10万/年', None).startswith('估算：'))

    def test_estimates_never_drive_cleanup(self):
        self.assertIsNone(cr.monthly_mid('估算：约6–8万/年（未披露；把握：低）'))
        self.assertIsNone(cr.monthly_mid('【估算】约6–8K/月'))
        self.assertAlmostEqual(cr.monthly_mid('披露：约8–10万/年（公告正文）'), 7500, delta=1)
        self.assertAlmostEqual(cr.monthly_mid('约8–10万/年'), 7500, delta=1)

    def test_evaluate_labels_estimate(self):
        class FakeStore:
            def get(self, jid):
                return {'岗位ID': 'J0001', '单位名称': '甲公司', '可投递岗位': '产品', '投递网址': ''}
        answer = {'AI标签': '杭州产品；中；待核', 'AI岗位解读': '岗位实质：产品。本人匹配：信息管理背景。动作：投。', '任职要求': '硬条件：未读到明确硬条件。时效：未披露。',
                  '薪资预估': '约12–16万/年（未披露；依据：同类国企；把握：低）', '薪资来源': '估算', '匹配度': '中', '建议意向': '想投', '风险提示': ''}
        usage = {'label': 'GLM', 'model': 'glm-5.1', 'input': 1, 'output': 1, 'role': 'text'}
        seen = {}

        def fake_chat(messages, **kw):
            seen['messages'] = messages
            return json.dumps(answer, ensure_ascii=False), usage
        with patch('ai_providers.chat', side_effect=fake_chat), patch('job_eval.load_profile', return_value=''):
            out = job_eval.evaluate(FakeStore(), 'J0001', today=TODAY)
        self.assertTrue(out['fields']['薪资预估'].startswith('估算：约12–16万/年'))
        self.assertFalse(any(isinstance(m['content'], list) for m in seen['messages']))  # 纯文字 → 走信息处理模型
        self.assertIn('估算', seen['messages'][0]['content'])


class Thinking(Base):
    """会先“思考”的模型：思考的 token 也算进 max_tokens，额度不够时回答会被截断。"""

    def setUp(self):
        super().setUp()
        ai.save_key('deepseek', 'k-deepseek-1', 'session'); ai.save_key('glm', 'k-glm-12345', 'session')

    def test_glm53_cannot_disable_thinking_gets_budget(self):
        self.separate('glm', 'glm-5.3')
        with patch('ai_providers._http', self.fake_http(['{"a":1}'])):
            ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
        body = self.calls[0]['body']
        self.assertNotIn('thinking', body)  # 传 disabled 会报错
        self.assertEqual(body['reasoning_effort'], 'high')
        self.assertEqual(body['max_tokens'], 2500 + ai.REASONING_BUDGET)
        self.assertEqual(self.calls[0]['timeout'], 150 + ai.THINK_EXTRA_TIMEOUT)
        self.assertEqual(body['response_format'], {'type': 'json_object'})

    def test_glm51_still_disables_thinking(self):
        self.separate('glm', 'glm-5.1')
        with patch('ai_providers._http', self.fake_http(['{"a":1}'])):
            ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
        body = self.calls[0]['body']
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertNotIn('reasoning_effort', body)
        self.assertEqual(body['max_tokens'], 2500)

    def test_transcribe_uses_low_effort(self):
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        ai.save_settings(text_separate=True, text_provider='deepseek', text_model='deepseek-v4-pro')
        with patch('ai_providers._http', self.fake_http(['【图片 1】甲公司', '{"rows":[]}'])):
            ai.analyze('请整理', [PNG])
        self.assertEqual(self.calls[0]['body']['reasoning_effort'], 'low')
        self.assertEqual(self.calls[0]['body']['max_tokens'], 6000 + ai.REASONING_BUDGET)
        self.assertEqual(self.calls[1]['body']['thinking'], {'type': 'disabled'})
        self.assertNotIn('reasoning_effort', self.calls[1]['body'])

    def test_thinking_param_rejected_then_remembered(self):
        self.separate('glm', 'glm-5.1')
        with patch('ai_providers._http', self.fake_http([http_error(400, 'thinking.type disabled is not supported'), '{"a":1}', '{"b":2}'])):
            ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
            ai.chat([{'role': 'user', 'content': 'y'}], max_tokens=2500)
        self.assertEqual(self.calls[0]['body']['thinking'], {'type': 'disabled'})
        self.assertNotIn('thinking', self.calls[1]['body'])
        self.assertIn('response_format', self.calls[1]['body'])  # 只去掉被拒绝的那一项
        self.assertEqual(self.calls[1]['body']['max_tokens'], 2500 + ai.REASONING_BUDGET)
        self.assertNotIn('thinking', self.calls[2]['body'])  # 记住了：下次直接不传
        self.assertEqual(len(self.calls), 3)

    def test_length_after_unexpected_thinking_explains_and_enlarges(self):
        self.separate('deepseek', 'deepseek-v4-pro')
        cut = reply('{"a":', finish='length', reasoning='先想一想……')
        with patch('ai_providers._http', self.fake_http([cut, '{"a":1}'])):
            with self.assertRaisesRegex(ai.AIError, '思考.*再点一次'):
                ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
            self.assertEqual(len(self.calls), 1)  # 失败不自动重试（不重复付费）
            ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
        self.assertEqual(self.calls[1]['body']['max_tokens'], 2500 + ai.REASONING_BUDGET)

    def test_length_when_already_thinking(self):
        self.separate('glm', 'glm-5.3')
        with patch('ai_providers._http', self.fake_http([reply('', finish='length', reasoning='……')])):
            with self.assertRaisesRegex(ai.AIError, '想得太久'):
                ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
        with patch('ai_providers._http', self.fake_http([reply('{"a":', finish='length')])):
            with self.assertRaisesRegex(ai.AIError, '截断'):
                ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)

    def test_max_tokens_over_limit_is_lowered(self):
        self.separate('glm', 'glm-5.3')
        err = http_error(400, 'Invalid max_tokens value, the valid range of max_tokens is [1, 8192]')
        with patch('ai_providers._http', self.fake_http([err, '{"a":1}', '{"b":2}'])):
            ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
            ai.chat([{'role': 'user', 'content': 'y'}], max_tokens=2500)
        self.assertEqual([c['body']['max_tokens'] for c in self.calls], [2500 + ai.REASONING_BUDGET, 8192, 8192])
        self.assertEqual(self.calls[1]['body']['reasoning_effort'], 'high')  # 其他参数不动

    def test_known_small_model_capped(self):
        ai.save_settings(active='glm', provider='glm', model='glm-4.5v')
        with patch('ai_providers._http', self.fake_http(['{"rows":[]}'])):
            ai.analyze('请整理', [PNG], max_tokens=6000)
        self.assertEqual(self.calls[0]['body']['max_tokens'], 16384)
        self.assertNotIn('thinking', self.calls[0]['body'])

    def test_generic_rejection_still_two_calls(self):
        self.separate('glm', 'glm-5.3')
        with patch('ai_providers._http', self.fake_http([http_error(400, 'unknown parameter'), '{"a":1}'])):
            ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(set(self.calls[1]['body']) & {'response_format', 'reasoning_effort', 'thinking'}, set())


class ModelLists(Base):
    DS = {'data': [{'id': 'deepseek-v4-pro', 'input_modalities': ['text'], 'max_output_tokens': 393216},
                   {'id': 'deepseek-flash', 'input_modalities': ['text', 'image'], 'max_output_tokens': 65536},
                   {'id': 'bad id!'}, {'id': 'deepseek-flash'}]}

    def counting(self, data):
        def http(pid, path, key, body=None, timeout=0, settings=None):
            self.calls.append((pid, path))
            return data
        return http

    def test_glm_builtin_needs_no_key_or_network(self):
        def boom(*a, **k):
            raise AssertionError('不该联网')
        with patch('ai_providers._http', boom):
            d = ai.list_models_detail('glm')
            self.assertEqual(ai.list_models('glm'), [])  # 内置候选不算“账户可用”
        self.assertEqual(d['source'], 'builtin')
        flags = {m['id']: m['vision'] for m in d['models']}
        self.assertIs(flags['glm-5.3'], False); self.assertIs(flags['glm-5.3-flash'], True); self.assertIs(flags['glm-5.4'], True)
        self.assertIn('手动输入', d['note'])

    def test_deepseek_reads_account_models_with_flags_and_cache(self):
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        with patch('ai_providers._http', self.counting(self.DS)):
            d = ai.list_models_detail('deepseek')
            ai.list_models_detail('deepseek')
            self.assertEqual(len(self.calls), 1)  # 10 分钟内用缓存
            ai.list_models_detail('deepseek', refresh=True)
            self.assertEqual(len(self.calls), 2)
            ai.save_key('deepseek', 'k-deepseek-2', 'session')  # 换密钥 → 重新读
            ai.list_models_detail('deepseek')
            self.assertEqual(len(self.calls), 3)
        self.assertEqual(d['source'], 'api')
        self.assertEqual([(m['id'], m['vision'], m['max_output']) for m in d['models']],
                         [('deepseek-flash', True, 65536), ('deepseek-v4-pro', False, 393216)])
        self.assertEqual(self.calls[0], ('deepseek', '/models'))

    def test_vision_flag_variants(self):
        self.assertIs(ai._vision_flag({'supports_image_in': True}), True)
        self.assertIs(ai._vision_flag({'capabilities': {'vision': False}}), False)
        self.assertIsNone(ai._vision_flag({'id': 'x'}))

    def test_status_says_where_list_comes_from(self):
        kinds = {p['id']: p['model_list'] for p in ai.status()['providers']}
        self.assertEqual(kinds, dict(kinds, deepseek='api', glm='builtin', kimi='api', custom='api'))

    def test_model_list_caps_budget(self):
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        ai.save_settings(text_separate=True, text_provider='deepseek', text_model='deepseek-v4-pro')
        ai._CAPS[('deepseek', 'deepseek-v4-pro')] = {'thinks': True, 'no_disable': False, 'no_effort': False}
        ai._MODEL_CACHE['deepseek'] = (9e18, {'models': [{'id': 'deepseek-v4-pro', 'vision': False, 'max_output': 8000}], 'source': 'api', 'note': ''})
        with patch('ai_providers._http', self.fake_http(['{"a":1}'])):
            ai.chat([{'role': 'user', 'content': 'x'}], max_tokens=2500)
        self.assertEqual(self.calls[0]['body']['max_tokens'], 8000)

    def test_connection_test_with_builtin_list_sends_short_chat(self):
        self.separate('glm', 'glm-5.3')
        ai.save_key('glm', 'k-glm-12345', 'session')
        with patch('ai_providers._http', self.fake_http(['可用'])):
            out = ai.test('glm', role='text')
        self.assertIn('连接成功', out['message'])
        self.assertEqual(self.calls[0]['model'], 'glm-5.3')
        self.assertEqual(self.calls[0]['body']['reasoning_effort'], 'low')

    def test_connection_test_model_missing_from_account(self):
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        ai.save_settings(provider='deepseek', model='deepseek-old')
        with patch('ai_providers._http', self.counting(self.DS)):
            with self.assertRaisesRegex(ai.AIError, '下拉框'):
                ai.test('deepseek')


if __name__ == '__main__':
    unittest.main()
