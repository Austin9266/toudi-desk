# -*- coding: utf-8 -*-
"""星标 / 闪电 / 综合排序，和机械化投递窗口（batch_fill）。
前半部分是规则和接口；后半部分用无头 Chrome 开 5 个窗口、假模型，真的同时跑 5 份，看能不能各自暂停 / 停止 / 继续、会不会串页。
不联网、不调真模型；表格和资料目录都是临时的。没有 Chrome / Edge 时跳过浏览器部分。"""
import datetime
import http.server
import json
import os
import re
import shutil
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import ai_providers
import autofill as af
import autofill_skills as sk
import batch_fill as bf
import cdp
import db
import priority

TODAY = datetime.date(2026, 12, 22)


def rec(jid, **kw):
    r = db.blank_record()
    r.update({'岗位ID': jid, '单位名称': '单位' + jid, '可投递岗位': '产品岗', '更新日期': '2026-12-01', '投递截止时间': '尽快投递'})
    r.update(kw)
    return r


class Urgency(unittest.TestCase):
    def u(self, deadline, manual=''):
        x = priority.urgency(rec('J1', 投递截止时间=deadline, 紧迫程度=manual), TODAY)
        return x['n'], x['solid']

    def test_levels(self):
        for text, want in [('2026年12月22日', (3, True)), ('2026年12月29日', (3, True)), ('2026年12月30日', (2, True)), ('2027年1月21日', (2, True)),
                           ('2027年1月22日', (1, True)), ('2026年12月21日', (0, True)), ('尽快投递', (2, False)), ('未披露', (2, False)), ('', (2, False))]:
            self.assertEqual(self.u(text), want, text)

    def test_manual_wins(self):
        self.assertEqual(self.u('尽快投递', '一闪'), (1, True))
        self.assertEqual(self.u('2026年12月23日', '一闪'), (1, True))

    def test_order(self):
        rows = [rec('J1', 意向='一星', 投递截止时间='2026年12月24日'), rec('J2', 意向='三星'), rec('J3', 意向='三星', 投递截止时间='2026年12月24日'),
                rec('J4', 意向='两星', 投递截止时间='2026年12月24日'), rec('J5'), rec('J6', 意向='三星', 投递截止时间='2027年3月1日')]
        got = [r['岗位ID'] for r in sorted((priority.decorate(r, TODAY) for r in rows), key=priority.sort_key)]
        self.assertEqual(got, ['J3', 'J4', 'J2', 'J1', 'J6', 'J5'])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = db.Store(self.tmp, dict(db.DEFAULT_CONFIG))

    def seed(self, rows):
        db.write_xlsx(self.store.path, rows, [], self.store.cfg)
        self.store._records = None


class Marks(Base):
    def call(self, path, body):
        import server
        old = server.STORE
        server.STORE = self.store
        try:
            return server.Handler.__new__(server.Handler)._tool(path, body)
        finally:
            server.STORE = old

    def test_urgency_and_deadline_routes(self):
        self.seed([rec('J0001', 意向='三星', 人工备注='留着'), rec('J0002')])
        self.call('/api/library/batch-urgency', {'ids': ['J0001', 'J0002'], 'urgency': '一闪', 'who': '我'})
        r = {x['岗位ID']: x for x in self.store.snapshot()['records']}['J0001']
        self.assertEqual((r['紧迫程度'], r['_urg']['n'], r['意向'], r['人工备注']), ('一闪', 1, '三星', '留着'))
        soon = datetime.date.today() + datetime.timedelta(days=3)
        self.call('/api/library/set-deadline', {'id': 'J0001', 'date': soon.isoformat(), 'old': '尽快投递', 'who': '我'})
        r = {x['岗位ID']: x for x in self.store.snapshot()['records']}['J0001']   # 核对出日期后按日期自动定级，不再用手动的
        self.assertEqual((r['紧迫程度'], r['_urg']['n'], r['_urg']['solid'], r['_deadline']), ('', 3, True, soon.isoformat()))
        self.assertEqual((r['意向'], r['人工备注']), ('三星', '留着'))
        for path, body in [('batch-urgency', {'ids': ['J0001'], 'urgency': '九闪'}), ('set-deadline', {'id': 'J0001', 'date': '明天'}), ('set-deadline', {'id': 'J9999', 'date': '2026-12-30'})]:
            with self.assertRaises(ValueError):
                self.call('/api/library/' + path, body)


class RateLimit(unittest.TestCase):
    def test_retry(self):
        s = af.Session.__new__(af.Session)
        s.stop_req, s.live, s.logs = False, None, []
        s._log = lambda k, m, **x: s.logs.append(m)
        s._live_start = lambda label: None
        n = []

        def once(fn):
            n.append(1)
            if len(n) < 3:
                e = ai_providers.AIError('请求太频繁')
                e.http_code = 429
                raise e
            return 'ok', {}
        s._call_once = once
        with patch.object(af, 'RATE_WAITS', (0, 0, 0)), patch.object(af.random, 'random', return_value=0):
            self.assertEqual(s._call(None), ('ok', {}))
        self.assertEqual(len(s.logs), 2)


# ------------------------------------------------------------------ 真的开 5 个窗口
FIELDS = ['姓名', '学校', '专业', '班级', '学号', '社团', '特长', '爱好']
FORM = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>%(t)s 网申</title></head><body><h2>基本信息</h2>''' + ''.join(
    '<p><label for="f%d">%s：</label><input id="f%d"></p>' % (i, f, i) for i, f in enumerate(FIELDS)) + '''<a id="pop" href="/form/%(t)s?tab=2" target="_blank">在新标签页填写</a>
<button onclick="document.title='SUBMITTED'">提交申请</button></body></html>'''


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        m = re.match(r'^/form/(\w+)', self.path)
        body = (FORM % {'t': m.group(1)} if m else '').encode('utf-8')
        self.send_response(200 if m else 404)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class FakeModel(object):
    """每一步只填第一个空着的格子，填“单位名-格子名”；ask_at：某单位填到第几个格子时先问人。"""
    def __init__(self, delay=0.25):
        self.delay, self.ask_at, self.asked, self.now, self.peak, self.lock = delay, {}, set(), 0, 0, threading.Lock()

    def __call__(self, msgs, **kw):
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        try:
            time.sleep(self.delay)
            text = '\n'.join(m['content'] if isinstance(m['content'], str) else '\n'.join(p.get('text') or '' for p in m['content']) for m in msgs)
            unit = re.search(r'单位：(\w+?)；', text).group(1)
            page = text[text.rindex('【页面结构】'):]
            left = []
            for i, f in enumerate(FIELDS):
                m = re.search(r'^\W*\[(\w+)\] [^\n]*?%s([^\n]*)$' % f, page, re.M)
                if m and '%s-%s' % (unit, f) not in m.group(2):
                    left.append((i, f, m.group(1)))
            out = {'page': '基本信息', 'plan': [{'item': f, 'status': 'todo' if f in [x[1] for x in left] else 'done'} for f in FIELDS], 'actions': [], 'difficulty': 0, 'summary': '填写'}
            if not left:
                out['done'] = True
            elif self.ask_at.get(unit) == left[0][0] and unit not in self.asked:
                self.asked.add(unit)
                out['ask_human'] = {'kind': 'choice', 'question': '%s 要选哪个？' % left[0][1], 'options': ['甲', '乙'], 'el': left[0][2]}
            else:
                out['plan'][left[0][0]]['status'] = 'doing'
                out['actions'] = [{'op': 'fill', 'el': left[0][2], 'value': '%s-%s' % (unit, left[0][1])}]
            return json.dumps(out, ensure_ascii=False), {'input': 1, 'output': 1}
        finally:
            with self.lock:
                self.now -= 1


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


try:
    cdp.find_browser()
    HAVE_BROWSER = True
except cdp.BrowserError:
    HAVE_BROWSER = False


def setup_env(case, tmp, delay):
    """测试和 demo 共用：假网站、假模型、临时资料目录、专用端口。返回 (端口, 假模型, 网站地址)。"""
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port, model = free_port(), FakeModel(delay)
    data = os.path.join(tmp, 'data')
    st = af._norm_settings({'browser_port': port, 'screenshots': 'never', 'max_parallel': 5, 'sup_enabled': False})
    ok = {'configured': True, 'label': '假模型', 'model': 'fake', 'id': 'deepseek', 'storage': 'memory'}
    ps = [patch.dict(os.environ, {'TOUDI_AUTOFILL_PROFILE': os.path.join(tmp, 'profile'), 'TOUDI_AUTOFILL_HEADLESS': '1'}),
          patch.object(sk, 'SKILL_DIR', os.path.join(data, 'skills')), patch.object(sk, 'MEMORY_FILE', os.path.join(data, 'memory.json')),
          patch.object(af, 'LOG_DIR', os.path.join(data, 'logs')), patch.object(af, 'load_settings', lambda: dict(st)),
          patch.object(af, 'load_resume', lambda p: '学校：某大学\n专业：信息管理'), patch.object(bf, 'LANE_FILE', os.path.join(data, 'batch.json')),
          patch.object(bf, '_LANES', []), patch.object(bf, '_loaded', False), patch.object(af, '_SESSIONS', {}),
          patch.object(ai_providers, 'scope_status', lambda *a, **k: {'name': '假模型', 'vision_eff': ok, 'text_eff': ok, 'separate': False, 'follow': True}),
          patch.object(ai_providers, 'chat', model)]
    for p in ps:
        p.start()
        case.addCleanup(p.stop)
    os.makedirs(data, exist_ok=True)

    def close():
        for s in list(af._SESSIONS.values()):
            s.control('stop')
        end = time.time() + 5
        while time.time() < end and af.active_sessions():
            time.sleep(0.1)
        cdp.close_browser(port)
        httpd.shutdown()
        httpd.server_close()
    case.addCleanup(close)
    return port, model, 'http://127.0.0.1:%d/form/' % httpd.server_address[1]


@unittest.skipUnless(HAVE_BROWSER, '没有找到 Chrome / Edge，跳过')
class FiveLanes(Base):
    def setUp(self):
        super().setUp()
        self.port, self.model, self.base = setup_env(self, self.tmp, 0.25)
        self.ids = ['J%04d' % i for i in range(1, 7)]
        self.seed([rec(j, 单位名称='U' + j[-1], 投递网址=self.base + 'U' + j[-1], 意向='三星') for j in self.ids])

    def op(self, name, unit=None, **body):
        if unit:
            body['lane'] = next(x.id for x in bf._LANES if x.job['unit'] == unit)
        return bf.handle(self.store, name, body)

    def st(self, unit):
        return next(a for a in self.op('state')['lanes'] if a['job']['unit'] == unit)

    def wait(self, unit, *states, sec=40):
        end = time.time() + sec
        while time.time() < end:
            a = self.st(unit)
            if a['state'] in states and not (a['run'] or {}).get('stopping'):
                return a
            time.sleep(0.1)
        self.fail('%s 没有变成 %s，现在是 %s：%s' % (unit, states, a['state'], (a['run'] or {}).get('log', [])[-4:]))

    def values(self, unit):
        """直接到浏览器里看这个单位的页面，每个格子现在是什么。"""
        out = []
        for t in cdp.tabs(self.port):
            if '/form/' + unit in t['url']:
                p = cdp.Page(self.port, t)
                try:
                    out.append((t['title'], p.evaluate("Array.prototype.map.call(document.querySelectorAll('input'),function(x){return x.value})")))
                finally:
                    p.close()
        return out

    def full(self, unit):
        return ['%s-%s' % (unit, f) for f in FIELDS]

    def test_five_at_once_independent(self):
        out = self.op('open', ids=self.ids)
        self.assertEqual(out['opened'], self.ids[:5])                 # 第 6 个排不进，说明原因
        self.assertIn('最多同时 5 份', out['failed'][0]['message'])
        self.assertEqual([a['state'] for a in out['lanes']], ['ready'] * 5)
        self.assertEqual(self.store.get('J0001')['投递状态'], '')      # 只打开窗口不改进度
        self.model.ask_at = {'U3': 3}
        for i in range(1, 6):
            self.op('start', 'U%d' % i)
        self.op('control', 'U1', cmd='pause')
        self.op('control', 'U2', cmd='stop')
        self.wait('U1', 'paused')
        self.wait('U2', 'stopped')
        a = self.wait('U3', 'waiting')
        self.assertEqual(a['run']['pending']['options'], ['甲', '乙'])
        u1, u2 = self.values('U1')[0][1], self.values('U2')[0][1]
        for u in ('U4', 'U5'):                                        # 一份暂停、一份停、一份等人，另外两份照样填完
            self.wait(u, 'finished')
        self.assertEqual((self.values('U1')[0][1], self.values('U2')[0][1]), (u1, u2))   # 停下的确实没再动
        self.assertNotEqual(u1, self.full('U1'))
        self.assertEqual(self.st('U1')['state'], 'paused')
        self.op('control', 'U3', cmd='option', value='甲')
        self.op('control', 'U1', cmd='resume')
        self.op('start', 'U2')                                        # 停止后接着填
        for u in ('U1', 'U2', 'U3'):
            self.wait(u, 'finished')
        for i in range(1, 6):                                         # 没有串页，也没点过提交
            self.assertEqual(self.values('U%d' % i), [('U%d 网申' % i, self.full('U%d' % i))])
        self.assertGreaterEqual(self.model.peak, 3)                   # 确实是同时在跑，不是排队
        self.assertEqual({self.store.get(j)['投递状态'] for j in self.ids[:5]}, {'填写中'})
        self.op('complete', 'U4', set_status=True)
        self.op('complete', 'U5', set_status=False)
        self.assertEqual((self.store.get('J0004')['投递状态'], self.store.get('J0005')['投递状态']), ('已填完', '填写中'))
        self.assertEqual(self.op('open', ids=['J0006'])['opened'], ['J0006'])   # 确认过的自动让位

    def test_closed_window_and_new_tab(self):
        self.op('open', ids=self.ids[:3])
        for u in ('U1', 'U2', 'U3'):
            self.op('start', u)
        self.op('control', 'U1', cmd='pause')
        self.wait('U1', 'paused')
        tid = self.st('U1')['target']
        cdp.browser_call(self.port, [('Target.closeTarget', {'targetId': tid})])     # 使用者把 U1 的窗口关了
        time.sleep(2.2)
        self.assertFalse(self.st('U1')['window'])
        with self.assertRaises(ValueError):                           # 不会改去填别人的窗口
            self.op('control', 'U1', cmd='resume')
        self.op('reopen', 'U1')
        self.op('control', 'U1', cmd='resume')
        # U2 填写途中从自己的页面点出一个新标签页：归 U2，不会被 U3 抢走
        self.op('control', 'U2', cmd='pause')
        self.wait('U2', 'paused')
        t = next(x for x in cdp.tabs(self.port) if '/form/U2' in x['url'])
        p = cdp.Page(self.port, t)
        p.session.call('Runtime.evaluate', {'expression': "document.getElementById('pop').click()", 'userGesture': True})
        p.close()
        time.sleep(2.5)
        self.op('control', 'U2', cmd='resume')
        for u in ('U1', 'U2', 'U3'):
            self.wait(u, 'finished')
        self.assertEqual([v for _, v in self.values('U1')], [self.full('U1')])
        self.assertEqual([v for _, v in self.values('U3')], [self.full('U3')])
        self.assertIn(self.full('U2'), [v for _, v in self.values('U2')])
        self.op('remove', 'U3', close_window=True)
        self.assertEqual(self.values('U3'), [])
        bf._loaded = False                                            # 重启程序：清单还在，窗口还认得
        bf._LANES[:] = []
        self.assertEqual([a['job']['unit'] for a in self.op('state')['lanes']], ['U1', 'U2'])

    def test_not_opened(self):
        self.seed([rec('J0001', 投递网址='见公众号'), rec('J0002', 投递网址=self.base + 'U2', 单位名称='U2')])
        out = self.op('open', ids=['J0001', 'J0002', 'J0002', 'J9999'])
        self.assertEqual((out['opened'], [x['id'] for x in out['failed']]), (['J0002'], ['J0001', 'J9999']))
        self.assertIn('已经在下面了', self.op('open', ids=['J0002'])['failed'][0]['message'])


if __name__ == '__main__':
    unittest.main()
