# -*- coding: utf-8 -*-
"""AI找工作：功能级独立模型设置、联网搜索接口的请求格式、事件日志数据库、去重与时效、AI 初筛与深读的后处理、导入后标记。
不联网、不调真模型、不碰真表格：_http / chat / analyze 都换成假的，设置文件、日志、表格都在临时目录。"""
import datetime
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

import ai_providers as ai
import db
import intake
import job_finder as jf
import live
import web_search as ws
from importer import Importer

TODAY = datetime.date(2026, 11, 30)
PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='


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


def reply(body):
    return {'choices': [{'finish_reason': 'stop', 'message': {'content': body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)}}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 20}}


class Base(unittest.TestCase):
    def setUp(self):
        FakeKeychain.store = {}
        ai._session_keys.clear()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        for target, value in (('ai_providers.SETTINGS_FILE', os.path.join(self.tmp, 'ai_settings.json')), ('ai_providers.Keychain', FakeKeychain),
                              ('job_finder.DATA_DIR', os.path.join(self.tmp, 'finder_data')),
                              ('job_eval.PROFILE_FILE', os.path.join(self.tmp, 'ai_profile.md'))):
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        for cache in (ai._CAPS, ai._MODEL_CACHE):
            cache.clear()
            self.addCleanup(cache.clear)
        jf._QI.update(sig=None, index=None)
        self.calls = []
        self.fdb = jf.FinderDB(os.path.join(self.tmp, 'finder_data'))

    def http(self, answers):
        answers = list(answers)

        def fake(pid, path, key, body=None, timeout=0, settings=None):
            self.calls.append({'pid': pid, 'path': path, 'body': body, 'model': (body or {}).get('model')})
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            if path == '/chat/completions':
                return a if isinstance(a, dict) and 'choices' in a else reply(a)
            return a
        return fake


# ------------------------------------------------------------------ 独立模型设置
class Scope(Base):
    def global_setup(self):
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        ai.save_settings(text_separate=True, text_provider='glm', text_model='glm-5.3')
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_key('deepseek', 'k-deepseek-1', 'session')

    def test_follow_by_default_then_own_without_touching_global(self):
        self.global_setup()
        with ai.use_scope('finder'):
            self.assertEqual(ai.resolve('vision'), ('glm', 'glm-5.3-flash'))
            self.assertEqual(ai.resolve('text'), ('glm', 'glm-5.3'))
        ai.save_settings(scope='finder', follow=False)  # 起点 = 全局当前设置
        with ai.use_scope('finder'):
            self.assertEqual(ai.resolve('text'), ('glm', 'glm-5.3'))
        ai.save_settings(scope='finder', follow=False, active='deepseek', provider='deepseek', model='deepseek-flash',
                         text_separate=False)
        with ai.use_scope('finder'):
            self.assertEqual(ai.resolve('vision'), ('deepseek', 'deepseek-flash'))
            self.assertEqual(ai.resolve('text'), ('deepseek', 'deepseek-flash'))  # 统一：思考也用它
        self.assertEqual(ai.resolve('text'), ('glm', 'glm-5.3'))  # 全局不受影响
        self.assertEqual(ai.resolve('text', scope='finder'), ('deepseek', 'deepseek-flash'))
        st = ai.status()
        self.assertFalse(st['scopes']['finder']['follow'])
        self.assertEqual(st['text']['effective']['model'], 'glm-5.3')
        self.assertNotIn('k-glm', json.dumps(st))
        ai.save_settings(scope='finder', follow=True)
        with open(ai.SETTINGS_FILE, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['scopes']['finder'], {'follow': True})
        with self.assertRaises(ai.AIError):
            ai.save_settings(follow=False)  # 全局没有“跟随”这一说
        with self.assertRaises(ai.AIError):
            ai.save_settings(scope='nope', follow=False)

    def test_chat_and_analyze_route_by_scope(self):
        self.global_setup()
        ai.save_settings(scope='finder', follow=False, active='glm', provider='glm', model='glm-5.3-flash',
                         text_separate=True, text_provider='deepseek', text_model='deepseek-v4-pro')
        with patch('ai_providers._http', self.http(['{"a":1}', '转写稿', '{"b":2}', '{"c":3}'])):
            with ai.use_scope('finder'):
                ai.chat([{'role': 'user', 'content': 'x'}])
                out, u = ai.analyze('分析', [PNG])
            ai.chat([{'role': 'user', 'content': 'y'}])  # 出了 with：回到全局
        got = [(c['pid'], c['model']) for c in self.calls]
        self.assertEqual(got, [('deepseek', 'deepseek-v4-pro'), ('glm', 'glm-5.3-flash'), ('deepseek', 'deepseek-v4-pro'), ('glm', 'glm-5.3')])
        self.assertIn('看图', u['display'])
        self.assertIsNone(ai.current_scope())

    def test_test_connection_uses_scope_models(self):
        self.global_setup()
        ai.save_settings(scope='finder', follow=False, active='glm', provider='glm', model='glm-4.6v')
        with patch('ai_providers._http', self.http(['可用'])):
            msg = ai.test('glm', role='vision', scope='finder')
        self.assertEqual(self.calls[0]['model'], 'glm-4.6v')
        self.assertTrue(msg['ok'])


# ------------------------------------------------------------------ 流式调用（实时反馈）：用本机起的假服务按 SSE 格式回放
class Streaming(Base):
    def setUp(self):
        super().setUp()
        import http.server
        import threading
        test = self
        self.script = []      # [(延时秒, 字节)]；None 表示结束
        self.reqs = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])).decode('utf-8'))
                test.reqs.append(body)
                kind, payload = test.script.pop(0)
                if kind == 'json':
                    raw = json.dumps(payload).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if kind == 'http_error':
                    raw = json.dumps({'error': {'message': payload[1]}}).encode('utf-8')
                    self.send_response(payload[0])
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                for delay, line in payload:
                    if delay:
                        time.sleep(delay)
                    try:
                        self.wfile.write(line.encode('utf-8'))
                        self.wfile.flush()
                    except OSError:
                        return
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        p = patch('ai_providers._base', return_value='http://127.0.0.1:%d' % self.httpd.server_address[1])
        p.start()
        self.addCleanup(p.stop)
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-4.6')

    @staticmethod
    def sse(*chunks, done=True):
        out = [(0, 'data: %s\n\n' % json.dumps(c, ensure_ascii=False)) for c in chunks]
        return out + ([(0, 'data: [DONE]\n\n')] if done else [])

    def test_stream_reasoning_and_answer(self):
        self.script = [('sse', self.sse({'choices': [{'delta': {'reasoning_content': '先看'}}]}, {'choices': [{'delta': {'reasoning_content': '标题'}}]},
                                         {'choices': [{'delta': {'content': '{"a": '}}]}, {'choices': [{'delta': {'content': '1}'}}]},
                                         {'choices': [{'delta': {}, 'finish_reason': 'stop'}],
                                          'usage': {'prompt_tokens': 30, 'completion_tokens': 9, 'prompt_tokens_details': {'cached_tokens': 20}}}))]
        got = []
        text, u = ai.chat([{'role': 'user', 'content': 'x'}], json_mode=True, on_delta=lambda k, t: got.append((k, t)))
        self.assertEqual(text, '{"a": 1}')
        self.assertEqual((u['input'], u['output'], u['cached']), (30, 9, 20))
        self.assertIs(self.reqs[0]['stream'], True)
        self.assertEqual(got[0], ('model', '智谱 GLM · glm-4.6'))
        self.assertEqual([t for k, t in got if k == 'reasoning'], ['先看', '标题'])
        self.assertEqual(''.join(t for k, t in got if k == 'content'), '{"a": 1}')
        self.assertTrue(ai._caps('glm', 'glm-4.6')['thinks'])  # 回复里有思考 → 记住它会思考

    def test_stream_broken_error_chunk_stall_and_plain_json(self):
        self.script = [('sse', self.sse({'choices': [{'delta': {'content': '{"a":'}}]}, done=False))]
        with self.assertRaises(ai.AIError) as e:
            ai.chat([{'role': 'user', 'content': 'x'}], on_delta=lambda k, t: None)
        self.assertIn('中途断开', str(e.exception))
        self.script = [('sse', self.sse({'error': {'message': '并发超限 sk-abcdefghijk'}}))]
        with self.assertRaises(ai.AIError) as e:
            ai.chat([{'role': 'user', 'content': 'x'}], on_delta=lambda k, t: None)
        self.assertIn('回答途中报错', str(e.exception))
        self.assertNotIn('abcdefghijk', str(e.exception))  # 不回显像密钥的东西
        self.script = [('sse', [(0, 'data: %s\n\n' % json.dumps({'choices': [{'delta': {'reasoning_content': '想'}}]})), (2.5, 'data: [DONE]\n\n')])]
        with self.assertRaises(ai.AIError) as e:
            ai.chat([{'role': 'user', 'content': 'x'}], on_delta=lambda k, t: None, timeout=1)
        self.assertIn('没有返回任何新内容', str(e.exception))
        self.script = [('json', {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"b": 2}'}}], 'usage': {'prompt_tokens': 3, 'completion_tokens': 2}})]
        got = []
        text, u = ai.chat([{'role': 'user', 'content': 'x'}], on_delta=lambda k, t: got.append(k))
        self.assertEqual(text, '{"b": 2}')  # 服务商没按流式返回：当普通回复
        self.assertIn('content', got)

    def test_stream_retry_after_rejected_parameter(self):
        self.script = [('http_error', (400, 'unknown parameter: thinking')),
                       ('sse', self.sse({'choices': [{'delta': {'content': '{"c": 3}'}, 'finish_reason': 'stop'}]}))]
        got = []
        text, _ = ai.chat([{'role': 'user', 'content': 'x'}], on_delta=lambda k, t: got.append(k))
        self.assertEqual(text, '{"c": 3}')
        self.assertIn('thinking', self.reqs[0])
        self.assertNotIn('thinking', self.reqs[1])
        self.assertIn('retry', got)


# ------------------------------------------------------------------ 搜索接口
class Search(Base):
    def test_deepseek_request_and_normalize(self):
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        ans = {'results': [
            {'title': 'A集团2027届校园招聘', 'url': 'https://a.com/job', 'snippet': 's', 'summary': 'long', 'date': '2026-11-20T23:30:00Z',
             'site_name': 'A', 'rerank_score': 1.8, 'authority': 3},
            {'title': '重复', 'url': 'https://a.com/job'}, {'title': '坏链接', 'url': 'javascript:alert(1)'}]}
        with patch('ai_providers._http', self.http([ans])):
            r = ws.search('deepseek', '2027届 产品', sites=['gov.cn'], exclude=['x.com'], after=datetime.date(2026, 10, 1), count=10, today=TODAY)
        c = self.calls[0]
        self.assertEqual((c['pid'], c['path']), ('deepseek', '/v1/tools/search'))
        self.assertEqual(c['body']['query'], '2027届 产品 site:gov.cn -site:x.com after:2026-10-01')
        self.assertEqual(len(r['results']), 1)
        self.assertEqual(r['results'][0]['date'], ws.parse_date('2026-11-20T23:30:00Z', TODAY))
        self.assertTrue(r['billed'])
        long_q = ws.deepseek_query('词' * 60, ['zhaopin.com', '51job.com', 'liepin.com', 'zhipin.com', 'a.com', 'b.com'], ['c.com'], datetime.date(2026, 10, 1))
        self.assertLessEqual(len(long_q), 128)
        self.assertIn('after:2026-10-01', long_q)

    def test_glm_request_and_normalize(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ans = {'search_result': [{'title': 'B公司招聘', 'link': 'https://b.com/x', 'content': '内容', 'media': 'B', 'publish_date': '2026-11-02'}]}
        with patch('ai_providers._http', self.http([ans, ans])):
            r = ws.search('glm_sogou', '2027届 产品', domain='mp.weixin.qq.com', words='公众号', after=datetime.date(2026, 11, 25), count=7, today=TODAY)
            ws.search('glm_std', '2027届 产品', words='人社 事业单位', after=datetime.date(2026, 10, 1), today=TODAY)
        b1, b2 = self.calls[0]['body'], self.calls[1]['body']
        self.assertEqual((self.calls[0]['path'], b1['search_engine'], b1['count'], b1['search_domain_filter'], b1['search_recency_filter']),
                         ('/web_search', 'search_pro_sogou', 10, 'mp.weixin.qq.com', 'oneWeek'))
        self.assertEqual(b1['search_query'], '2027届 产品')  # 有限定域名时不追加关键词
        self.assertEqual((b2['search_query'], b2['search_recency_filter']), ('2027届 产品 人社 事业单位', 'oneYear'))
        self.assertIs(b1['search_intent'], False)
        self.assertEqual(r['results'][0]['date'], '2026-11-02')

    def test_missing_key_and_fetch_errors(self):
        with self.assertRaises(ai.AIError) as e:
            ws.search('deepseek', '产品', today=TODAY)
        self.assertIn('API Key', str(e.exception))
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        err = ai.AIError('x')
        err.http_code = 404
        with patch('ai_providers._http', self.http([err])):
            with self.assertRaises(ai.AIError) as e:
                ws.fetch('https://a.com/x')
        self.assertIn('没读到', str(e.exception))
        with self.assertRaises(ai.AIError):
            ws.fetch('http://127.0.0.1/admin')

    def test_parse_date(self):
        self.assertEqual(ws.parse_date('2026年11月3日', TODAY), '2026-11-03')
        self.assertEqual(ws.parse_date('3天前', TODAY), '2026-11-27')
        self.assertEqual(ws.parse_date('2027-03-01', TODAY), '')  # 未来的不认
        self.assertEqual(ws.parse_date('乱写', TODAY), '')


# ------------------------------------------------------------------ 数据库、去重、时效
def hit(n, title=None, date='2026-11-20', url=None, snippet='2027届校园招聘 产品岗'):
    return {'title': title or ('单位%d 2027届校园招聘公告' % n), 'url': url or ('https://c%d.com/job?id=%d&utm_source=x' % (n, n)),
            'snippet': snippet, 'summary': snippet + ' 详情', 'date': date, 'site': 'c%d' % n, 'score': 1.0, 'authority': 2}


PATHS = [{'id': i, 'name': n, 'kind': '岗位', 'queries': ['2027届 %s 校招' % n, '%s 应届 招聘' % n, '%s 校园招聘 公告' % n]}
         for i, n in [('p_major', '产品'), ('p_soe', '央国企'), ('p_energy', '能源'), ('p_bank', '银行'), ('p_ops', '运营'), ('p_data', '数据'), ('p_hr', '人力')]]


class FinderBase(Base):
    def setUp(self):
        super().setUp()
        self.settings = jf.save_settings({'paths': PATHS})
        self.focus = dict(jf.pick_focus(self.settings), text='不看外包')
        self.index = {'links': {jf.link_key('https://lib.com/job/1'): 'J0001'}, 'recs': [('J0001', '已有单位', '产品岗', False)]}

    def task(self, path='p_major', channel='corp', query=None):
        p = next(x for x in self.settings['paths'] if x['id'] == path)
        return {'tid': 'x', 'path': path, 'channel': channel, 'query': query or p['queries'][0], 'engine': 'deepseek', 'after': '2026-10-01'}

    def search(self, results, **kw):
        with patch('web_search.search', return_value={'engine': 'deepseek', 'query': 'q', 'results': results, 'billed': True, 'cost': 0.005}):
            return jf.run_search(self.fdb, self.settings, self.task(**kw), self.focus, self.index, 'r1', TODAY)

    @staticmethod
    def answer(message, spec=None):
        """按用户消息里那一条结果的标题生成模型回答。spec：{hit 编号: 覆盖的字段，或 'BAD'（模型没按要求输出 JSON）}。"""
        import re
        spec = spec or {}
        n = int(re.search(r'单位(\d+)', re.search(r'标题：(.+)', message).group(1)).group(1))
        if spec.get(n) == 'BAD':
            return '这不是 JSON'
        d = {'keep': True, '单位名称': '中国某某集团%d' % n, '岗位': '产品岗', '地点': '杭州', '类型': '校招', '届别': '2027届',
             '单位性质': '央国企', '标签': ['央企'], '薪资': '约15–20K/月（依据：央企）', '薪资来源': '估算', '月薪K': 17.5,
             '地点评估': '符合', '地点说明': '杭州本地', '匹配度': 85, '理由': '对口', '待核': '届别窗口', '发布日期': '', '截止时间': '2026-12-20'}
        d.update(spec.get(n) or {})
        return json.dumps(d, ensure_ascii=False)

    def triage(self, spec=None, live_id='t1'):
        """一条一条地交给假模型，直到没有待处理的；同时检查每次对话里只有一条结果。"""
        test = self

        def fake(messages, **k):
            test.assertEqual([m['role'] for m in messages], ['system', 'user'])
            test.assertNotIn('标题：', messages[0]['content'])  # 固定说明里没有任何一条结果
            test.assertEqual(messages[1]['content'].count('标题：'), 1)  # 一次对话只有这一条
            test.assertTrue(callable(k.get('on_delta')))  # 流式，页面能看到实时反馈
            k['on_delta']('reasoning', '先看标题……')
            return self.answer(messages[1]['content'], spec), {'input': 10, 'output': 5, 'label': '智谱 GLM', 'model': 'glm-5.3'}
        out = {'processed': 0, 'kept': 0, 'errors': 0, 'pending': None}
        with patch('ai_providers.chat', side_effect=fake) as m:
            for _ in range(60):
                try:
                    r = jf.triage_one(self.fdb, self.settings, self.focus, self.index, 'r1', live_id=live_id, today=TODAY)
                except ai.AIError as e:
                    if not jf._COUNTABLE.search(str(e)):
                        raise
                    out['errors'] += 1
                    continue
                if r['done']:
                    out['pending'] = r['pending']
                    break
                out['processed'] += 1
                out['kept'] += int(r['kept'])
        return out, m


class Finder(FinderBase):
    def test_defaults_and_settings_round_trip(self):
        s = jf._norm_settings({})
        self.assertEqual(s['paths'], [])                   # 出厂不带任何人的求职方向
        self.assertIsNone(s['focus'][0]['min_salary_k'])
        self.assertEqual(s['focus'][0]['max_age_days'], 60)
        self.assertEqual([c['id'] for c in s['channels']], ['gov', 'corp', 'wechat', 'iguopin', 'campus', 'boards'])
        out = jf.save_settings({'engine': 'glm_std', 'budget': {'searches': 9999, 'workers': 9},
                                'paths': [{'name': '能源产品', 'kind': '行业', 'queries': ['能源 产品 2027届', 'site:x.com 坏的']}]})
        self.assertEqual((out['engine'], out['budget']['searches'], out['budget']['workers']), ('glm_std', 200, 5))
        self.assertEqual(out['paths'][0]['queries'], ['能源 产品 2027届'])  # 带运算符的搜索词不收
        self.assertEqual(jf.load_settings()['engine'], 'glm_std')
        for bad in ({'engine': 'bing'}, {'focus': []}, {'channels': []}):
            with self.assertRaises(ValueError):
                jf.save_settings(bad)

    def test_plan_round_robin_incremental_and_recent(self):
        self.settings['budget']['searches'] = 7
        pl = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY)
        self.assertEqual(len(pl['tasks']), 7)
        self.assertEqual(len({t['path'] for t in pl['tasks']}), 7)  # 各路径轮流，不是一条路径吃光预算
        self.assertTrue(all(t['after'] == '2026-10-01' for t in pl['tasks']))  # 首次：今天往前 60 天
        t = pl['tasks'][0]
        self.fdb.append([{'k': 'query', 'ts': jf.now_ms(), 'qk': t['tid'], 'n': 3, 'new': 1}])
        pl2 = jf.plan(self.settings, self.fdb, path_ids=[t['path']], channel_ids=[t['channel']], focus=self.focus, today=TODAY)
        self.assertNotIn(t['tid'], [x['tid'] for x in pl2['tasks']])  # 刚搜过的跳过
        self.assertGreaterEqual(pl2['estimate']['recent'], 1)
        self.settings['budget']['min_gap_hours'] = 0
        pl3 = jf.plan(self.settings, self.fdb, path_ids=[t['path']], channel_ids=[t['channel']], focus=self.focus, today=TODAY)
        again = next(x for x in pl3['tasks'] if x['tid'] == t['tid'])
        expect = (datetime.date.today() - datetime.timedelta(days=2))
        self.assertEqual(again['after'], max(expect, datetime.date(2026, 10, 1)).isoformat())  # 增量：只要上次之后的
        self.assertTrue(again['incremental'])
        with self.assertRaises(ValueError):
            jf.plan(self.settings, self.fdb, channel_ids=[], focus=self.focus, today=TODAY)
        pl4 = jf.plan(self.settings, self.fdb, path_ids=[t['path']], channel_ids=[t['channel']], focus=self.focus, today=TODAY, append='长沙')
        self.assertTrue(all(x['query'].endswith(' 长沙') and not x['incremental'] for x in pl4['tasks']))  # 追加词 = 另一组搜索
        with self.assertRaises(ValueError):
            jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, append='site:x.com')

    def test_search_filters_before_ai_and_never_repeats(self):
        res = [hit(1), hit(2, date='2026-08-01'), hit(3, url='https://lib.com/job/1/?utm_source=y'), hit(4, url='https://zhihu.com/q/1'),
               hit(5, title='2027届就业质量报告', snippet='就业率统计'), hit(6, title='单位6 2027届校园招聘 实习专场')]
        self.focus['exclude_words'] = ['实习']
        r = self.search(res)
        self.assertEqual(r['new'], 1)
        self.assertEqual(r['skipped'], {'too_old': 1, 'in_library': 1, 'blocked_site': 1, 'not_recruit': 1, 'exclude_word': 1})
        self.assertEqual(r['pending'], 1)
        r2 = self.search(res)  # 同样的结果再搜一次：全是见过的，什么都不新增
        self.assertEqual((r2['new'], r2['skipped']), (0, {'dup_url': 6}))
        same_title_other_site = hit(7, title='单位1 2027届校园招聘公告')
        r3 = self.search([same_title_other_site])
        self.assertEqual(r3['skipped'], {'dup_title': 1})
        r4 = self.search([hit(1)], path='p_soe')  # 被另一条路径搜到：只记标签
        self.assertEqual(r4['new'], 0)
        st = self.fdb.state()
        self.assertIn('p_soe', jf._paths_of(st, 'u:' + jf.link_key(hit(1)['url'])))
        steps = [e for e in st['steps'] if e['type'] == 'search']
        self.assertEqual(len(steps), 4)

    def test_triage_post_processing(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        self.search([hit(1), hit(2), hit(3, date='', snippet='2027届校园招聘 发布时间：8月5日 产品'), hit(4), hit(5)])
        out, m = self.triage({2: {'keep': False, 'drop': '不是招聘'}, 3: {'发布日期': '2026-08-05'},
                              4: {'发布日期': '2026-11-11', '单位名称': '已有单位', '岗位': '产品岗', '薪资': '月薪8–10K', '薪资来源': '披露'},
                              5: 'BAD'})
        self.assertEqual((out['processed'], out['errors']), (5, 1))  # 第 5 条第一次输出不可用、重试一次仍不行 → 记为过滤
        self.assertEqual(m.call_count, 6)
        items = {it['url']: it for it in self.fdb.state()['items'].values()}
        a = items[hit(1)['url']]
        self.assertEqual((a['status'], a['nature'], a['score'], a['loc_fit'], a['deadline']), ('new', '央国企', 85, '符合', '2026-12-20'))
        self.assertTrue(a['salary'].startswith('估算：'))
        self.assertEqual(items[hit(2)['url']]['status'], 'filtered')
        c = items[hit(3)['url']]  # AI 读出的发布日期在摘要里出现过 → 采用；超过 60 天 → 过滤
        self.assertEqual((c['publish'], c['status']), ('2026-08-05', 'filtered'))
        self.assertIn('超过 60 天', c['drop'])
        d = items[hit(4)['url']]  # 摘要里没有这个日期 → 不认，仍用搜索引擎的日期
        self.assertEqual(d['publish'], '2026-11-20')
        self.assertTrue(d['salary'].startswith('披露：'))
        self.assertTrue(d['in_library'].startswith('J0001'))
        e = items[hit(5)['url']]
        self.assertEqual(e['status'], 'filtered')
        self.assertIn('两次', e['drop'])
        self.assertEqual(out['pending'], 0)
        system = m.call_args[0][0][0]['content']
        self.assertIn('不看外包', system)  # 侧重点在固定说明里
        out2, m2 = self.triage()
        self.assertEqual(out2['processed'], 0)
        m2.assert_not_called()  # 没有新结果就不调模型
        steps = [x for x in self.fdb.state()['steps'] if x['type'] == 'triage']
        self.assertEqual((len(steps), sum(x['processed'] for x in steps)), (5, 5))  # 每条一步，运行记录照样能合计

    def test_triage_uses_finder_scope_and_requires_key(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        ai.save_settings(scope='finder', follow=False, active='deepseek', provider='deepseek', model='deepseek-flash')
        self.search([hit(1)])
        with self.assertRaises(ai.AIError) as e:
            self.triage()
        self.assertIn('DeepSeek', str(e.exception))  # 找工作单独选了 DeepSeek，没有它的密钥
        self.assertEqual(len(self.fdb.state()['raw']), 1)  # 没处理成，仍然在待处理里
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        seen = []
        real = ai.chat

        def spy(messages, **k):
            seen.append(ai.resolve('text'))
            return self.answer(messages[1]['content']), {'input': 1, 'output': 1, 'label': 'DeepSeek', 'model': 'deepseek-flash'}
        with patch('ai_providers.chat', side_effect=spy):
            jf.triage_one(self.fdb, self.settings, self.focus, self.index, 'r1', today=TODAY)
        self.assertEqual(seen, [('deepseek', 'deepseek-flash')])
        self.assertIs(real, ai.chat)

    def test_parallel_workers_take_each_result_once(self):
        import threading
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        self.search([hit(i) for i in range(1, 9)])
        seen, lock = [], threading.Lock()

        def slow(messages, **k):
            time.sleep(0.03)
            with lock:
                seen.append(messages[1]['content'])
            n = int(__import__('re').search(r'单位(\d+)', messages[1]['content']).group(1))
            return self.answer(messages[1]['content'], {n: {'单位名称': '单位甲乙丙%d' % n, '岗位': '岗位%d' % n}}), {'input': 1, 'output': 1, 'label': 'x', 'model': 'm'}

        def worker(w):
            while True:
                r = jf.triage_one(self.fdb, self.settings, self.focus, self.index, 'r1', live_id='w%d' % w, today=TODAY)
                if r['done']:
                    return
        with patch('ai_providers.chat', side_effect=slow):
            ts = [threading.Thread(target=worker, args=(w,)) for w in range(3)]
            [t.start() for t in ts]
            [t.join(10) for t in ts]
        self.assertEqual(len(seen), 8)
        self.assertEqual(len(set(seen)), 8)  # 每条只交给模型一次
        st = self.fdb.state()
        self.assertEqual((len(st['raw']), len(st['items'])), (0, 8))

    def test_live_feed(self):
        lv = live.Live('w1', '某某集团2027届校园招聘')
        lv('model', '智谱 GLM · glm-5.3')
        self.assertEqual(live.get(['w1'])['live']['w1']['phase'], '已发出请求，等模型开始回应')
        lv('reasoning', '想' * 2000)
        lv('content', '{"keep": true')
        e = live.get(['w1', 'nope'])['live']
        self.assertEqual(list(e), ['w1'])
        self.assertEqual((len(e['w1']['think']), e['w1']['think_n'], e['w1']['phase'], e['w1']['state']), (live.THINK_TAIL, 2000, '写回答', 'running'))
        self.assertIn('elapsed', e['w1'])
        lv.done(result='留下 · 85 分')
        lv('content', '迟到的内容')  # 结束后的回调不再改它
        e = live.get(['w1'])['live']['w1']
        self.assertEqual((e['state'], e['result'], e['answer']), ('done', '留下 · 85 分', '{"keep": true'))
        live.Live('bad id!', 'x')('content', 'y')  # 页面给的编号不合格：静默忽略

    def test_duplicate_jobs_merge_into_one_with_alternate_links(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        self.search([hit(1), hit(2)])
        self.triage({2: {'单位名称': '中国某某集团1'}})  # 两个网站转载同一家同一岗位
        st = self.fdb.state()
        live = [it for it in st['items'].values() if it['status'] == 'new']
        self.assertEqual(len(live), 1)
        self.assertEqual(len(live[0]['alts']), 1)
        merged = hit(1)['url'] if live[0]['url'] == hit(2)['url'] else hit(2)['url']
        self.assertEqual(live[0]['alts'][0]['url'], merged)
        self.assertEqual(st['seen']['u:' + jf.link_key(merged)]['why'], 'dup_job')

    def test_two_windows_and_broken_lines(self):
        self.search([hit(1)])
        other = jf.FinderDB(self.fdb.dir)
        with patch('web_search.search', return_value={'engine': 'deepseek', 'query': 'q', 'results': [hit(1), hit(9)], 'billed': True, 'cost': 0}):
            r = jf.run_search(other, self.settings, self.task(), self.focus, self.index, 'r2', TODAY)
        self.assertEqual(r['new'], 1)  # 另一个窗口见过 hit(1)
        path_b = os.path.join(self.fdb.dir, 'events.jsonl')
        with open(path_b, 'a', encoding='utf-8') as f:
            f.write('{"k":"query","ts":12,"qk":"half')  # 写到一半的残行
        reader = jf.FinderDB(self.fdb.dir)
        self.assertEqual(len(reader.state()['raw']), 2)
        with open(path_b, 'a', encoding='utf-8') as f:
            f.write('"}\n')  # 写完了：下次只读新增的部分，也能把这一行读到
        self.assertIn('half', reader.state()['queries'])
        with open(path_b, 'w', encoding='utf-8') as f:
            f.write('')  # 文件被整体换成更短的
        self.assertEqual(len(reader.state()['raw']), 0)

    def test_status_clear_pending_and_runs(self):
        self.search([hit(1), hit(2)])
        self.assertEqual(jf.clear_pending(self.fdb, 'r1')['cleared'], 2)
        st = self.fdb.state()
        self.assertEqual(len(st['raw']), 0)
        self.assertEqual(st['seen']['u:' + jf.link_key(hit(1)['url'])]['why'], 'cleared')
        runs = jf.runs(self.fdb)
        self.assertEqual((runs[0]['searches'], runs[0]['new']), (1, 2))
        with self.assertRaises(ValueError):
            jf.set_status(self.fdb, ['x'], 'imported')

    def test_deep_read_whitelists_apply_url_and_uses_scope(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        self.search([hit(1)])
        self.triage()
        iid = next(iter(self.fdb.state()['items']))
        g = {'sources': [{'type': '网页', 'label': 't', 'text': '中国某某集团1 2027届校园招聘 产品岗 杭州 网申：https://hr.a.com/apply 截止 2026-12-15 发布 2026-11-18' * 3,
                          'note': '', 'url': hit(1)['url']}], 'qrs': [], 'allowed': [hit(1)['url'], 'https://hr.a.com/apply'], 'ai_images': [PNG],
             'warnings': [], 'article_urls': [hit(1)['url']]}
        answer = {'是招聘信息': True, '单位名称': '中国某某集团1', '单位性质': '央国企', '可投递岗位': '产品岗、运营岗', '工作地点': '杭州',
                  '发布日期': '2026-11-18', '投递截止时间': '2026-12-15', '投递网址': 'https://hr.a.com/apply', '类型': '校招', '届别': '2027届',
                  '硬条件': '硕士，信息管理', '薪资': '', '薪资来源': '估算', '月薪K': None, '地点评估': '符合', '匹配度': 90, '理由': '很对口', '待核': ''}
        scopes = []

        def fake_analyze(prompt, images, **k):
            scopes.append((ai.current_scope(), len(images)))
            self.assertIn('材料开始', prompt)  # 这一条的原文在用户消息里
            self.assertIn('求职者情况', k['system'])  # 固定说明和个人情况在系统消息里
            self.assertTrue(callable(k['on_delta']))
            return json.dumps(answer, ensure_ascii=False), {'input': 1, 'output': 1, 'label': '智谱 GLM', 'model': 'glm-5.3-flash'}
        with patch('intake.gather', return_value=g), patch('ai_providers.analyze', side_effect=fake_analyze):
            out = jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        it = out['item']
        self.assertEqual(scopes, [('finder', 1)])
        self.assertEqual((it['apply_url'], it['position'], it['publish'], it['deadline'], it['score']),
                         ('https://hr.a.com/apply', '产品岗、运营岗', '2026-11-18', '2026-12-15', 90))
        self.assertTrue(it['salary'].startswith('估算'))
        self.assertIn('看了 1 张图', it['deep']['state'])
        answer['投递网址'] = 'https://evil.example/apply'  # 不在原文里的网址
        with patch('intake.gather', return_value=g), patch('ai_providers.analyze', side_effect=fake_analyze):
            out = jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        self.assertEqual(out['item']['apply_url'], 'https://hr.a.com/apply')  # 保留上次核对过的，不被模型乱写的覆盖
        self.assertIn('不在原文里', out['issues'][0])
        empty = {'sources': [{'type': '网页', 'label': 't', 'text': '', 'note': '需要登录', 'url': hit(1)['url'], 'failed': True}], 'qrs': [],
                 'allowed': [], 'ai_images': [], 'warnings': ['链接读取失败'], 'article_urls': []}
        with patch('intake.gather', return_value=empty), patch('ai_providers.analyze') as m:
            with self.assertRaises(ValueError):
                jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        m.assert_not_called()  # 没读到正文不调模型、不让它“脑补”


# ------------------------------------------------------------------ 高校就业网深挖
class Campus(FinderBase):
    def crawl_result(self, n=3, old=False):
        items = [{'title': '【关于单位9人寿保险股份有限公司】', 'url': 'https://job.example.edu.cn/f/recruitmentinfo/show?recruitmentId=a1',
                  'snippet': '单位：示例保险｜学历：硕士', 'summary': '【关于单位9人寿保险股份有限公司】｜单位：示例保险', 'date': '2026-11-28',
                  'deadline': '2026-12-25', 'company': '示例保险', 'site': 'job.example.edu.cn', 'source': 'campus',
                  'list': 'https://job.example.edu.cn/frontpage/demo/html/recruitmentinfoList.html?type=1'}]
        for i in range(1, n):
            items.append(dict(items[0], title='单位%d 2027届校园招聘公告' % i, url='https://job.example.edu.cn/f/recruitmentinfo/show?recruitmentId=b%d' % i))
        if old:
            items.append(dict(items[0], title='很早的招聘', url='https://job.example.edu.cn/f/recruitmentinfo/show?recruitmentId=old', date='2026-06-01'))
        return {'site': 'job.example.edu.cn', 'items': items, 'notes': [],
                'lists': [{'url': items[0]['list'], 'text': '招聘信息', 'how': 'json', 'pages': 2, 'count': len(items), 'note': ''}]}

    def save_sites(self, *sites, **kw):
        c = {'sites': list(sites)}
        c.update(kw)
        self.settings = jf.save_settings({'campus': c})
        return self.settings

    def test_settings_normalize(self):
        s = self.save_sites({'url': 'job.example.edu.cn', 'label': '某校'}, 'https://job.example.edu.cn', 'not a url', '192.168.1.1',
                            {'url': 'https://job.example2.edu.cn/list', 'on': False}, max_pages=99)
        self.assertEqual([x['url'] for x in s['campus']['sites']], ['https://job.example.edu.cn', 'https://job.example2.edu.cn/list'])
        self.assertEqual(s['campus']['sites'][0]['label'], '某校')
        self.assertFalse(s['campus']['sites'][1]['on'])
        self.assertEqual(s['campus']['max_pages'], 30)
        self.assertTrue(jf.load_settings()['campus']['on'])

    def test_plan_puts_campus_first_and_respects_gap(self):
        self.save_sites('job.example.edu.cn', {'url': 'job.example2.edu.cn', 'on': False})
        pl = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY)
        self.assertEqual(pl['tasks'][0]['kind'], 'campus')
        self.assertEqual(pl['tasks'][0]['query'], 'https://job.example.edu.cn')
        self.assertEqual(sum(1 for t in pl['tasks'] if t.get('kind') == 'campus'), 1)   # 关掉的不挖
        self.assertEqual(pl['estimate']['campus'], 1)
        self.assertLessEqual(pl['estimate']['searches'], self.settings['budget']['searches'])  # 不占搜索次数
        one = jf.plan(self.settings, self.fdb, path_ids=['p_major'], focus=self.focus, today=TODAY)
        self.assertFalse(any(t.get('kind') == 'campus' for t in one['tasks']))   # 选了某条路径时不挖（就业网不分路径）
        only = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, campus_only=True)
        self.assertEqual([t['kind'] for t in only['tasks']], ['campus'])
        with patch('campus_sites.crawl', return_value=self.crawl_result()):
            jf.run_search(self.fdb, self.settings, only['tasks'][0], self.focus, self.index, 'r1', TODAY)
        again = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, campus_only=True)
        self.assertEqual(again['tasks'], [])
        self.assertEqual(again['estimate']['recent'], 1)
        forced = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, campus_only=True, force=True)
        self.assertEqual(len(forced['tasks']), 1)
        self.save_sites()
        with self.assertRaises(ValueError):
            jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, campus_only=True)

    def test_run_campus_filters_and_dedups_then_triage_one_by_one(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        self.save_sites({'url': 'job.example.edu.cn', 'label': '某校就业网'})
        t = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, campus_only=True)['tasks'][0]
        with patch('campus_sites.crawl', return_value=self.crawl_result(old=True)) as m:
            r = jf.run_search(self.fdb, self.settings, t, self.focus, self.index, 'r1', TODAY, live_id='c1')
        self.assertEqual(m.call_args[0][0], 'https://job.example.edu.cn')
        self.assertEqual(m.call_args[0][1]['max_age_days'], self.focus['max_age_days'])
        self.assertEqual((r['hits'], r['new'], r['cost']), (4, 3, 0))
        self.assertEqual(r['skipped'], {'too_old': 1})   # 标题只有单位名的那条也留下（来自招聘信息接口）
        self.assertIn('招聘信息 4 条', r['lists'])
        raws = list(self.fdb.state()['raw'].values())
        self.assertEqual({x['ch'] for x in raws}, {'campusweb'})
        self.assertEqual({tuple(x['paths']) for x in raws}, {()})
        self.assertEqual(live.get(['c1'])['live']['c1']['state'], 'done')
        with patch('campus_sites.crawl', return_value=self.crawl_result(n=4)):   # 第二次：见过的不再交给 AI
            r2 = jf.run_search(self.fdb, self.settings, t, self.focus, self.index, 'r2', TODAY)
        self.assertEqual((r2['new'], r2['skipped'].get('dup_url')), (1, 3))
        out, m = self.triage(spec={})
        self.assertEqual(out['processed'], 4)
        self.assertEqual(m.call_count, 4)    # 一条一次对话
        self.assertEqual({x['channel'] for x in self.fdb.state()['items'].values()}, {'campusweb'})

    def test_run_campus_browser_error_is_reported(self):
        import campus_sites
        self.save_sites('job.example.edu.cn')
        t = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, campus_only=True)['tasks'][0]
        with patch('campus_sites.crawl', side_effect=campus_sites.cdp.BrowserError('没有找到 Chrome')):
            with self.assertRaises(ValueError) as e:
                jf.run_search(self.fdb, self.settings, t, self.focus, self.index, 'r1', TODAY)
        self.assertIn('Chrome', str(e.exception))
        self.assertEqual(self.fdb.state()['raw'], {})
        self.save_sites()
        with self.assertRaises(ValueError):   # 设置里删掉了
            jf.run_search(self.fdb, self.settings, t, self.focus, self.index, 'r1', TODAY)

    def test_deep_read_falls_back_to_browser_for_campus_pages(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        self.save_sites('job.example.edu.cn')
        t = jf.plan(self.settings, self.fdb, focus=self.focus, today=TODAY, campus_only=True)['tasks'][0]
        with patch('campus_sites.crawl', return_value=self.crawl_result(n=1)):
            jf.run_search(self.fdb, self.settings, t, self.focus, self.index, 'r1', TODAY)
        self.triage()
        iid = next(iter(self.fdb.state()['items']))
        empty = {'sources': [{'type': '网页', 'label': 't', 'text': '', 'note': '脚本加载', 'url': 'x', 'failed': True}], 'qrs': [],
                 'allowed': [], 'ai_images': [], 'warnings': [], 'article_urls': []}
        page = {'title': '职位详情', 'url': 'https://job.example.edu.cn/frontpage/demo/html/recruitmentinfoForm.html?positionDetailId=a1',
                'text': '示例保险股份有限公司2027校园招聘 产品岗 北京 投递：https://example.hotjob.cn/ 截止 2026-12-25 ' * 4}
        answer = {'是招聘信息': True, '单位名称': '示例保险股份有限公司', '可投递岗位': '产品岗', '工作地点': '北京', '投递网址': 'https://example.hotjob.cn/',
                  '投递截止时间': '2026-12-25', '匹配度': 80, '薪资': '', '薪资来源': '估算', '月薪K': None}
        with patch('intake.gather', return_value=empty), patch('campus_sites.read_page', return_value=page) as rp, \
                patch('ai_providers.analyze', return_value=(json.dumps(answer, ensure_ascii=False), {'input': 1, 'output': 1, 'label': '智谱 GLM', 'model': 'm'})):
            out = jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        rp.assert_called_once()
        self.assertEqual(out['item']['apply_url'], 'https://example.hotjob.cn/')   # 浏览器读到的正文也算原文，网址白名单照常
        self.assertIn('专用浏览器读取', out['item']['deep']['state'])
        self.settings = jf.save_settings({'campus': dict(self.settings['campus'], browser_read=False)})
        empty['sources'] = empty['sources'][:1]   # 上一次深读往这份材料里追加过
        with patch('intake.gather', return_value=empty), patch('campus_sites.read_page') as rp2, patch('ai_providers.analyze') as m:
            with self.assertRaises(ValueError):
                jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        rp2.assert_not_called()
        m.assert_not_called()


# ------------------------------------------------------------------ 追源头
class Trace(FinderBase):
    def setup_item(self):
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')
        self.search([hit(1, url='https://mp.weixin.qq.com/s/repost1')], channel='wechat')
        self.triage()
        return next(iter(self.fdb.state()['items']))

    @staticmethod
    def gathered(links, text='转载：中国某某集团1 2027届校园招聘公告，产品岗，杭州。详情请阅读原文。'):
        return {'sources': [{'type': '公众号文章', 'label': '某号：转载', 'text': text * 3, 'note': '', 'url': 'https://mp.weixin.qq.com/s/repost1', 'links': links}],
                'qrs': [], 'allowed': ['https://mp.weixin.qq.com/s/repost1'] + [l['url'] for l in links], 'ai_images': [], 'warnings': [],
                'article_urls': ['https://mp.weixin.qq.com/s/repost1']}

    @staticmethod
    def deep_answer(apply=''):
        d = {'是招聘信息': True, '单位名称': '中国某某集团1', '可投递岗位': '产品岗', '工作地点': '杭州', '投递网址': apply, '匹配度': 85,
             '薪资': '', '薪资来源': '估算', '月薪K': None}
        return json.dumps(d, ensure_ascii=False), {'input': 1, 'output': 1, 'label': '智谱 GLM', 'model': 'm'}

    def test_follow_read_original_to_ats(self):
        iid = self.setup_item()
        g = self.gathered([{'url': 'https://www.unit-example.com.cn/news/zp2027.html', 'text': '阅读原文'}])
        notice = {'url': 'https://www.unit-example.com.cn/news/zp2027.html', 'final_url': 'https://www.unit-example.com.cn/news/zp2027.html', 'kind': 'html',
                  'title': '中国某某集团1 2027届校园招聘公告', 'text': '中国某某集团1 2027届校园招聘公告：请登录招聘系统投递简历，截止 12 月 20 日。' * 4,
                  'links': [{'url': 'https://unit-example.zhiye.com/campus', 'text': '招聘系统'}], 'images': [], 'note': ''}
        seen = []

        def fake_analyze(prompt, images, **k):
            seen.append(prompt)
            return self.deep_answer('')   # 模型没挑出入口
        with patch('intake.gather', return_value=g), patch('web_fetch.fetch_page', return_value=notice) as fp, \
                patch('ai_providers.analyze', side_effect=fake_analyze), patch('web_search.search') as ws_:
            out = jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        fp.assert_called_once_with('https://www.unit-example.com.cn/news/zp2027.html')
        ws_.assert_not_called()   # 原文链接里追到了，不用搜
        self.assertIn('程序追到的线索', seen[0])
        self.assertIn('追到的原始页面', seen[0])   # 原始公告作为材料交给模型
        it = out['item']
        self.assertEqual(it['apply_url'], 'https://unit-example.zhiye.com/campus')
        self.assertEqual(it['trace']['src'], 'trace')
        self.assertEqual(it['trace']['chain'][0]['url'], 'https://www.unit-example.com.cn/news/zp2027.html')
        self.assertIn('追到原始页面 1 个', it['deep']['state'])
        rows = jf.draft_rows(self.fdb, [iid], TODAY)['rows']
        self.assertEqual(rows[0]['投递网址'], 'https://unit-example.zhiye.com/campus')
        self.assertTrue(any('追到的' in x for x in rows[0]['_issues']))
        # 模型自己从白名单里挑了入口：以模型的为准
        with patch('intake.gather', return_value=self.gathered([{'url': 'https://www.unit-example.com.cn/news/zp2027.html', 'text': '阅读原文'},
                                                                 {'url': 'https://unit-example.zhiye.com/s', 'text': '点此网申'}])), \
                patch('web_fetch.fetch_page', return_value=notice), patch('ai_providers.analyze', return_value=self.deep_answer('https://unit-example.zhiye.com/s')):
            out = jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        self.assertEqual((out['item']['apply_url'], out['item']['trace']['src']), ('https://unit-example.zhiye.com/s', 'ai'))

    def test_nothing_in_links_then_search_gives_candidates_only(self):
        iid = self.setup_item()
        ai.save_key('deepseek', 'k-deepseek-1', 'session')
        g = self.gathered([{'url': 'https://mp.weixin.qq.com/s/old', 'text': '往期回顾'}], text='中国某某集团1 招聘产品岗位若干名，工作地点杭州，简历请发邮箱，邮件标题写明姓名和学校。' * 4)
        res = {'engine': 'deepseek', 'query': 'q', 'billed': True, 'cost': 0.005, 'results': [
            {'title': '中国某某集团1 2027届校园招聘', 'url': 'https://zhaopin.unit-example.com.cn/campus', 'snippet': '', 'summary': '', 'date': '', 'site': ''},
            {'title': '中国某某集团1 招聘 转载', 'url': 'https://www.gaoxiaojob.com/1', 'snippet': '', 'summary': '', 'date': '', 'site': ''}]}
        with patch('intake.gather', return_value=g), patch('web_fetch.fetch_page') as fp, \
                patch('ai_providers.analyze', return_value=self.deep_answer('')), patch('web_search.search', return_value=res) as ws_:
            out = jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        fp.assert_not_called()
        self.assertIn('中国某某集团1', ws_.call_args[0][1])
        it = out['item']
        self.assertEqual(it['apply_url'], '')     # 搜到的不在原文里：不自动当投递网址
        self.assertEqual([o['url'] for o in it['trace']['official']], ['https://zhaopin.unit-example.com.cn/campus'])
        rows = jf.draft_rows(self.fdb, [iid], TODAY)['rows']
        self.assertTrue(any('官方入口' in x and 'zhaopin.unit-example.com.cn' in x for x in rows[0]['_issues']))
        step = [e for e in self.fdb.state()['steps'] if e.get('type') == 'deep'][-1]
        self.assertAlmostEqual(step['cost'], ws.ENGINES[self.settings['engine']]['price'])
        # 关掉追源头：不读、不搜
        self.settings = jf.save_settings({'deep': dict(self.settings['deep'], trace=False)})
        with patch('intake.gather', return_value=self.gathered([{'url': 'https://www.unit-example.com.cn/n', 'text': '阅读原文'}])), patch('web_fetch.fetch_page') as fp2, \
                patch('ai_providers.analyze', return_value=self.deep_answer('')), patch('web_search.search') as ws2:
            out = jf.deep_read(self.fdb, self.settings, self.focus, iid, 'd1', self.index, TODAY)
        fp2.assert_not_called()
        ws2.assert_not_called()


# ------------------------------------------------------------------ 服务层
class Routes(FinderBase):
    def test_finder_routes(self):
        import server
        store = db.Store(self.tmp, dict(db.DEFAULT_CONFIG))
        db.write_xlsx(store.path, [], [], store.cfg)
        h = server.Handler.__new__(server.Handler)
        with patch.object(server, 'STORE', store), patch('job_finder.get_db', return_value=self.fdb):
            st = h._tool('/api/finder/state', {})
            self.assertEqual(st['ai']['scope'], 'finder')
            self.assertEqual(len(st['engines']), 6)
            self.assertNotIn('key', json.dumps(st['engines']).lower().replace('keychain', ''))
            pl = h._tool('/api/finder/plan', {'paths': ['p_soe'], 'channels': ['gov']})
            self.assertEqual(len(pl['tasks']), 3)
            with self.assertRaises(ValueError):
                h._tool('/api/finder/plan', {'run': 'bad run id!'})
            with self.assertRaises(ValueError):
                h._tool('/api/finder/nope', {})
            out = h._tool('/api/finder/settings', {'patch': {'engine': 'glm_pro'}})
            self.assertEqual(out['settings']['engine'], 'glm_pro')
            items = h._tool('/api/finder/items', {'focus': {'max_age_days': 30, 'text': 'x'}})
            self.assertEqual((items['items'], items['pending']), ([], 0))


# ------------------------------------------------------------------ 导入企业表
class Import(FinderBase):
    def setUp(self):
        super().setUp()
        self.store = db.Store(self.tmp, dict(db.DEFAULT_CONFIG))
        r = db.blank_record()
        r.update({'岗位ID': 'J0001', '单位名称': '已有单位', '可投递岗位': '产品岗', '更新日期': '2026-11-01', 'AI岗位解读': '人工评估过'})
        db.write_xlsx(self.store.path, [r], [], self.store.cfg)
        self.store.log.append([{'v': 1, 'kind': 'data', 'id': 'J0001', 'ts': 1000, 'time': 'x', 'who': 'AI', 'fields': {k: r.get(k, '') for k in db.DATA_FIELDS}}])
        self.store._records = None
        ai.save_key('glm', 'k-glm-12345', 'session')
        ai.save_settings(active='glm', provider='glm', model='glm-5.3-flash')

    def test_draft_import_mark_and_ai_columns(self):
        self.search([hit(1), hit(2)])
        self.triage({2: {'单位名称': '已有单位', '岗位': '产品岗', '地点': ''}})
        ids = [it['id'] for it in self.fdb.state()['items'].values()]
        rows = jf.draft_rows(self.fdb, ids, TODAY)['rows']
        a = next(r for r in rows if r['单位名称'] == '中国某某集团1')
        self.assertEqual((a['更新日期'], a['投递截止时间'], a['单位性质']), ('2026-11-20', '2026年12月20日', '央国企'))
        self.assertTrue(a['备注'].startswith('AI找工作'))
        self.assertTrue(any('还没深读' in x for x in a['_issues']))
        imp = Importer(self.store)
        pv = imp.preview([dict({k: v for k, v in r.items() if not k.startswith('_')}, _fillOnly=True) for r in rows], who='AI找工作')
        kinds = sorted(x['kind'] for x in pv['items'])
        self.assertEqual(kinds, ['新增', '更新'])  # 已有单位：只补空白（工作地点等）
        res = imp.apply(pv['token'])
        out = jf.mark_imported(self.fdb, self.store, rows, res['created'], write_ai=True, today=TODAY)
        self.assertTrue(all(x['ok'] for x in out['linked']))
        self.assertEqual(out['ai_written'], res['created'])  # 只写新建行
        st = self.fdb.state()
        self.assertEqual({it['status'] for it in st['items'].values()}, {'imported'})
        self.store._records = None
        new = self.store.get(res['created'][0])
        self.assertIn('估算', new['薪资预估'])
        self.assertIn('匹配85', new['AI标签'])
        self.assertEqual(new['投递状态'], '')  # 不碰投递跟踪
        self.assertEqual(self.store.get('J0001')['AI岗位解读'], '人工评估过')  # 已有岗位的 AI 解读不动


if __name__ == '__main__':
    unittest.main()
