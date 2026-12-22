# -*- coding: utf-8 -*-
"""网申助手升级：监督者 AI、同时填几份、下拉 / 日期的多种匹配与视觉点选、日期精度。
不联网、不调真模型（模型一律用 unittest.mock 替换）。浏览器部分用无头 Chrome 打开测试自己提供的本机网页，没装 Chrome / Edge 时跳过。"""
import http.server
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import ai_providers
import autofill as af
import autofill_skills as sk
import cdp
import resume
from test_autofill_browser import HAVE_BROWSER, free_port


# ------------------------------------------------------------------ 纯函数
class Matching(unittest.TestCase):
    def test_option_score(self):
        self.assertEqual(af.match_option('硕士研究生', ['本科', '硕士', '博士'])[0], 1)           # 同义说法
        self.assertEqual(af.match_option('共青团员', ['中共党员', '团员', '群众'])[0], 1)
        self.assertEqual(af.match_option('浙江省', ['江苏', '浙江'])[0], 1)                       # 地名后缀
        self.assertEqual(af.match_option('全日制', ['非全日制', '统招全日制'])[0], 1)
        self.assertEqual(af.match_option('中国示例大学', ['中国示例大学（研究生院）', '中国人民大学'])[0], 0)  # 去括号
        self.assertIsNone(af.match_option('设计学', ['设计学（视觉）', '设计学（工业）'])[0])         # 两个一样接近：宁可不选
        self.assertIsNone(af.match_option('样例大学', ['Sample University'])[0])

    def test_search_terms(self):
        self.assertEqual(af.search_terms('示例大学（南校区）')[:2], ['示例大学（南校区）', '示例大学'])
        self.assertEqual(af.search_terms('浙江省'), ['浙江省', '浙江'])

    def test_dates(self):
        self.assertEqual(af.text_date('入学时间', 'YYYY.MM', '2024-08-12'), '2024.08')
        self.assertEqual(af.text_date('出生日期', 'yyyy-mm-dd', '2001-08'), '2001-08-01')
        self.assertEqual(af.text_date('毕业时间', '2024年09月', '2027-06'), '2027年06月')
        self.assertIsNone(af.text_date('毕业时间', '请输入', '2027-06'))     # 看不出格式：照模型给的写
        self.assertIsNone(af.text_date('学校名称', 'YYYY', '2027-06'))      # 不是日期格子
        self.assertEqual(af.date_formats((2024, 8, 12), 'date', '/')[:3], ['2024/08/12', '2024-08-12', '2024.08.12'])
        self.assertIn('2024-08', af.date_formats((2024, 8, None), 'date', '-'))
        self.assertTrue(af.date_matches('2024-08', (2024, 8, 12)))          # 控件只到年月
        self.assertTrue(af.date_matches('2024/8/1', (2024, 8, None)))
        self.assertFalse(af.date_matches('2024-08-15', (2024, 8, None)))    # 只有年月时应当是 1 号
        self.assertFalse(af.date_matches('2023-08', (2024, 8, 1)))

    def test_settings(self):
        s = af._norm_settings({'max_parallel': 9, 'search_wait': 1, 'sup_enabled': True, 'sup_provider': 'kimi', 'sup_model': 'kimi-k3',
                               'sup_vision': 'maybe', 'sup_max_calls': 0, 'visual': False})
        self.assertEqual((s['max_parallel'], s['search_wait'], s['sup_max_calls'], s['sup_vision'], s['visual']), (5, 3, 1, 'auto', False))
        self.assertEqual(af._norm_settings({'sup_provider': 'evil', 'sup_model': 'a b'})['sup_provider'], '')
        self.assertEqual(af._norm_settings({'sup_model': 'a b;rm'})['sup_model'], '')


class ChatModelParam(unittest.TestCase):
    """监督者用 provider + model 直接指定模型，不走看图 / 信息处理的路由。"""

    def test_explicit_model(self):
        seen = {}

        def fake_http(pid, path, key, body, timeout=0, settings=None):
            seen.update(pid=pid, model=body['model'])
            return {'choices': [{'message': {'content': '{"ok":1}'}, 'finish_reason': 'stop'}], 'usage': {}}
        with patch.object(ai_providers, '_http', fake_http), patch.object(ai_providers, 'get_key', return_value='k' * 10):
            ai_providers.chat([{'role': 'user', 'content': 'x'}], provider='kimi', model='kimi-k3')
        self.assertEqual(seen, {'pid': 'kimi', 'model': 'kimi-k3'})
        with self.assertRaises(ai_providers.AIError):
            ai_providers.chat([{'role': 'user', 'content': 'x'}], provider='nope', model='m')


# ------------------------------------------------------------------ 监督者（不开浏览器）
class FakePage(object):
    alive = True

    def __init__(self):
        self.calls = []

    def call_af(self, fn, *a, **k):
        self.calls.append(fn)
        if fn == 'val':
            return {'v': ''}
        if fn == 'prep':
            return {'ok': True, 'x': 1, 'y': 1}
        return {}

    def evaluate(self, *a, **k):
        return None

    def bring_to_front(self):
        pass


class Supervisor(unittest.TestCase):
    def make(self, **st):
        settings = af._norm_settings(dict({'sup_enabled': True, 'sup_provider': 'kimi', 'sup_model': 'kimi-k3', 'screenshots': 'never'}, **st))
        s = af.Session(settings=settings)
        s.masker = af.Masker('')
        s.ex = af.Executor(FakePage(), s.masker, settings=settings)
        s.ex.set_view({'7': {'id': '7', 'k': 'select', 'lab': '毕业院校', 'w': 'xx-select'}}, 'd1')
        s.page = s.ex.page
        s.system = '规则和简历'
        snap = {'url': 'https://a.example.com/apply', 'title': '网申', 'els': [{'id': '7', 'k': 'select', 'lab': '毕业院校', 'w': 'xx-select', 'val': ''}]}
        s._observe = lambda: (snap, False)
        return s

    def reply(self, *outs):
        seq = list(outs)
        calls = []

        def fake_chat(msgs, **kw):
            calls.append((msgs, kw))
            return json.dumps(seq.pop(0), ensure_ascii=False), {'input': 10, 'output': 5}
        return fake_chat, calls

    def test_advice_resolves_without_human(self):
        s = self.make()
        chat, calls = self.reply({'diagnosis': '学校要搜英文名', 'decision': 'advise', 'advice': '在弹窗里搜 Sample University'})
        with patch.object(ai_providers, 'chat', chat):
            s._ask('stuck', '“毕业院校”试了 2 次都没成功', el='7', from_model=False)
        self.assertIsNone(s.pending)                       # 没有去问使用者
        self.assertIn('监督者：在弹窗里搜 Sample University', s.hints)
        self.assertEqual(s.sup_calls, 1)
        self.assertEqual(calls[0][1]['provider'], 'kimi')
        self.assertEqual(calls[0][1]['model'], 'kimi-k3')
        self.assertIn('规则和简历', calls[0][0][0]['content'])   # 监督者也拿到执行的 AI 的规则和简历

    def test_human_gets_rewritten_question(self):
        s = self.make()
        chat, _ = self.reply({'diagnosis': '简历里没有身高', 'decision': 'human', 'question': '网站要填身高，简历里没有，请告诉我', 'options': []})
        s.answer = {'type': 'skip', 'text': '', 'value': ''}   # 使用者的回复（预先放好，免得测试卡住）
        asked = []
        orig = s._wait_answer
        s._wait_answer = lambda: (asked.append(dict(s.pending)), orig())[1]
        with patch.object(ai_providers, 'chat', chat):
            s._ask('input', '身高要填什么？', el='7')
        self.assertIn('网站要填身高', asked[0]['question'])
        self.assertIn('监督者 AI 看过了：简历里没有身高', asked[0]['question'])

    def test_login_goes_straight_to_human_and_budget(self):
        s = self.make(sup_max_calls=1)
        chat, calls = self.reply({'diagnosis': 'x', 'decision': 'advise', 'advice': 'y'})
        with patch.object(ai_providers, 'chat', chat):
            self.assertIsNone(s._supervise('login', '请登录', None, ''))
            self.assertTrue(s._supervise('stuck', '卡住了', None, '7'))
            self.assertIsNone(s._supervise('stuck', '又卡住了', None, '7'))   # 次数用完
        self.assertEqual(len(calls), 1)

    def test_same_problem_twice_then_human(self):
        s = self.make()
        chat, calls = self.reply(*[{'diagnosis': 'x', 'decision': 'advise', 'advice': 'y'}] * 3)
        with patch.object(ai_providers, 'chat', chat):
            self.assertTrue(s._supervise('stuck', 'a', None, '7'))
            self.assertTrue(s._supervise('stuck', 'a', None, '7'))
            self.assertIsNone(s._supervise('stuck', 'a', None, '7'))   # 同一个格子已经处理过两次还回来：问人
        self.assertEqual(len(calls), 2)

    def test_text_only_supervisor_gets_description(self):
        """纯文本的监督者：截图先由图像识别模型描述，再把描述交给它。"""
        s = self.make(screenshots='auto', sup_vision='no')
        s._shoot = lambda snap: 'data:image/jpeg;base64,AAAA'
        msgs_seen = []

        def chat(msgs, **kw):
            msgs_seen.append((msgs, kw))
            if kw.get('json_mode') is False:
                return '截图里学校弹窗打开着', {}
            return json.dumps({'diagnosis': 'd', 'decision': 'advise', 'advice': 'a'}), {}
        with patch.object(ai_providers, 'chat', chat), patch.object(ai_providers, 'resolve', return_value=('glm', 'glm-4.6v')):
            self.assertTrue(s._supervise('stuck', '卡住', None, '7'))
        sup = [m for m, kw in msgs_seen if kw.get('model') == 'kimi-k3'][0]
        self.assertIsInstance(sup[-1]['content'], str)                 # 没有带图片
        self.assertIn('截图里学校弹窗打开着', sup[-1]['content'])

    def test_multimodal_refused_falls_back(self):
        s = self.make(screenshots='auto', sup_vision='auto')
        s._shoot = lambda snap: 'data:image/jpeg;base64,AAAA'
        n = {'img': 0}

        def chat(msgs, **kw):
            if kw.get('model') == 'kimi-k3' and isinstance(msgs[-1]['content'], list):
                n['img'] += 1
                e = ai_providers.AIError('bad')
                e.http_code = 400
                raise e
            if kw.get('json_mode') is False:
                return '描述', {}
            return json.dumps({'diagnosis': 'd', 'decision': 'advise', 'advice': 'a'}), {}
        with patch.object(ai_providers, 'chat', chat), patch.object(ai_providers, 'model_vision', return_value=None), \
                patch.object(ai_providers, 'resolve', return_value=('glm', 'glm-4.6v')):
            self.assertTrue(s._supervise('stuck', '卡住', None, '7'))
        self.assertEqual(n['img'], 1)
        self.assertFalse(s._sup_vis)


# ------------------------------------------------------------------ 同时填几份（不开浏览器）
class Registry(unittest.TestCase):
    def setUp(self):
        self.saved = dict(af._SESSIONS)
        af._SESSIONS.clear()
        self.addCleanup(lambda: (af._SESSIONS.clear(), af._SESSIONS.update(self.saved)))

    def fake(self, state, target, job=None, started=0):
        s = af.Session(job=job, settings=af._norm_settings({}))
        s.state, s.target_id, s.started = state, target, started
        af._SESSIONS[s.sid] = s
        return s

    def test_busy_and_state(self):
        a = self.fake('running', 't1', {'id': 'J0001', 'unit': '甲'}, 1)
        b = self.fake('waiting', 't2', None, 2)
        c = self.fake('finished', 't3', None, 3)
        self.assertEqual(af.busy_targets(), {'t1', 't2'})
        self.assertEqual(af.busy_targets(a), {'t2'})
        st = af.state(a.sid)
        self.assertEqual(st['sid'], a.sid)
        self.assertEqual([x['sid'] for x in st['sessions']], [a.sid, b.sid, c.sid])
        self.assertEqual(af.current().sid, b.sid)          # 不指定：最近开始、还在进行的那份
        self.assertEqual(st['sessions'][0]['label'], '甲')

    def test_start_limits(self):
        self.fake('running', 't1', {'id': 'J0001'}, 1)
        with patch.object(af, 'load_settings', return_value=af._norm_settings({'max_parallel': 2})):
            with self.assertRaisesRegex(af.AutofillError, '已经有一份在填'):
                af.start(None, '', '', 't1')
            with self.assertRaisesRegex(af.AutofillError, '已经在填'):
                af.start(None, 'J0001', '', 't9')
            self.fake('running', 't2', None, 2)
            with self.assertRaisesRegex(af.AutofillError, '同时填写'):
                af.start(None, '', '', 't9')


# ------------------------------------------------------------------ 浏览器
PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>升级测试</title>
<style>body{font:14px sans-serif;padding:20px}.row{margin:12px 0;display:flex;gap:8px;align-items:center;position:relative}.lbl{width:110px}
.rs{position:relative;width:240px;border:1px solid #999;padding:3px 6px}.rs input{border:0;width:220px}
.rpop{position:absolute;left:118px;top:30px;background:#fff;border:1px solid #888;z-index:20;width:300px;max-height:200px;overflow:auto}.rpop div{padding:4px 8px;cursor:pointer}
.plain{border:1px solid #999;width:240px;padding:4px;cursor:pointer}.plist span{display:inline-block;padding:4px 10px;margin:2px;border:1px solid #ccc;cursor:pointer}</style></head>
<body>
<div class="row"><span class="lbl">毕业院校：</span><div class="rs" id="rs"><input id="rsi" placeholder="请输入学校名称搜索"></div>
  <div class="rpop" id="rpop" style="display:none"></div></div>
<div class="row" style="display:block"><span class="lbl">最高学历：</span><div class="plain" id="pl">请选择</div><div class="plist" id="plist" style="display:none"></div></div>
<div class="row" style="display:block"><span class="lbl">学位：</span><div class="plain" id="pl2">请选择</div><div class="plist" id="plist2" style="display:none"></div></div>
<div class="row"><label class="lbl" for="t1">入学时间：</label><input id="t1" placeholder="YYYY.MM"></div>
<script>
window.V={};var SCH=['样例大学（Sample University）','天津大学','天津师范大学','示例大学','中国示例大学'];
var rs=document.getElementById('rs'),rsi=document.getElementById('rsi'),rpop=document.getElementById('rpop'),timer=null;
rsi.addEventListener('focus',function(){rpop.style.display='block';rpop.innerHTML='<div class="tip">请输入关键词</div>';});
rsi.addEventListener('input',function(){var k=rsi.value;clearTimeout(timer);rpop.style.display='block';rpop.innerHTML='<div class="tip">加载中...</div>';
  timer=setTimeout(function(){var hits=SCH.filter(function(s){return k&&s.indexOf(k)>=0;});
    rpop.innerHTML=hits.length?hits.map(function(h){return '<div class="opt">'+h+'</div>';}).join(''):'<div class="tip">暂无数据</div>';
    rpop.querySelectorAll('.opt').forEach(function(o){o.onmousedown=function(e){e.preventDefault();rsi.value=o.textContent;V.school=o.textContent;rpop.style.display='none';};});},3500);});
rsi.addEventListener('blur',function(){setTimeout(function(){rpop.style.display='none';},150);});
function plain(btn,list,opts,key){btn.onclick=function(){list.style.display='block';list.innerHTML=opts.map(function(o){return '<span>'+o+'</span>';}).join('');
  list.querySelectorAll('span').forEach(function(s){s.onclick=function(){btn.textContent=s.textContent;V[key]=s.textContent;list.style.display='none';};});};}
plain(document.getElementById('pl'),document.getElementById('plist'),['大专','本科','硕士研究生','博士研究生'],'edu');
plain(document.getElementById('pl2'),document.getElementById('plist2'),['Bachelor','Master','Doctor'],'deg');
document.getElementById('t1').addEventListener('change',function(){V.t1=this.value;});
</script></body></html>'''


@unittest.skipUnless(HAVE_BROWSER, '没有找到 Chrome / Edge，跳过浏览器集成测试')
class BrowserUpgrade(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        for name, html in (('up.html', PAGE), ('a.html', FORM_A), ('b.html', FORM_B)):
            with open(os.path.join(cls.tmp, name), 'w', encoding='utf-8') as f:
                f.write(html)
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=cls.tmp, **k)
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        cls.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.port = free_port()
        cls.env = patch.dict(os.environ, {'TOUDI_AUTOFILL_PROFILE': os.path.join(cls.tmp, 'profile'), 'TOUDI_AUTOFILL_HEADLESS': '1'})
        cls.env.start()
        cls.base = 'http://127.0.0.1:%d/' % cls.httpd.server_address[1]
        cdp.launch(cls.base + 'up.html', port=cls.port, headless=True)
        cls.page = None
        deadline = time.time() + 15
        while time.time() < deadline and not cls.page:
            ps = [p for p in cdp.pages(cls.port) if p['url'].endswith('up.html')]
            if ps:
                time.sleep(1)
                cls.page = cdp.Page(cls.port, ps[0])
            time.sleep(0.3)
        with open(af.PAGE_JS_FILE, 'r', encoding='utf-8') as f:
            cls.js = f.read()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.page.close()
        except Exception:
            pass
        cdp.close_browser(cls.port)
        cls.env.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        d = os.path.join(self.tmp, 'data')
        for mod, name, val in [(sk, 'SKILL_DIR', os.path.join(d, 'skills')), (sk, 'MEMORY_FILE', os.path.join(d, 'memory.json'))]:
            p = patch.object(mod, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.page.evaluate('location.reload()')
        time.sleep(1.0)
        self.page.evaluate(self.js)
        self.ex = af.Executor(self.page, af.Masker(''), host='127.0.0.1', platform='北森', page_js=self.js,
                              settings=af._norm_settings({'search_wait': 8}))
        s = self.ex.js('snapshot', {})
        self.ex.set_view({e['id']: e for e in s['els']}, s.get('doc'))

    def el(self, label):
        return [e['id'] for e in self.ex.elmap.values() if e.get('lab') == label][0]

    def V(self):
        return json.loads(self.page.evaluate('JSON.stringify(V)'))

    def test_slow_remote_search_with_alt_name(self):
        # 网站去后台搜要 3.5 秒；“样例大学”搜得到带英文的全称 → 按相近的选上（多等几秒，不会一看“加载中”就放弃）
        t = time.time()
        r = self.ex.run({'op': 'select', 'el': self.el('毕业院校'), 'value': '样例大学'})
        self.assertTrue(r['ok'], r)
        self.assertEqual(self.V().get('school'), '样例大学（Sample University）')
        self.assertGreater(time.time() - t, 3.4)

    def test_unrecognized_list_local_visual(self):
        # 选项列表不是浮层（程序认不出“弹出来了”）：按屏幕上的文字块直接点，不用模型
        r = self.ex.run({'op': 'select', 'el': self.el('最高学历'), 'value': '硕士研究生'})
        self.assertTrue(r['ok'], r)
        self.assertEqual(r.get('method'), 'visual')
        self.assertEqual(self.V().get('edu'), '硕士研究生')

    def test_visual_model_picks(self):
        # 文字对不上（学位是英文的）：截图交给看图模型，模型说点哪个 V 编号
        seen = {}

        def pick(img, brief):
            b = json.loads(brief)
            seen['img'] = img[:30]
            v = [x for x in b['截图里蓝框 V 编号对应的文字'] if x.endswith('：Master')]
            return {'see': '学位选项是英文', 'action': 'click', 'target': v[0].split('：')[0]} if v else {'action': 'fail', 'reason': 'no'}
        self.ex.vision_pick = pick
        r = self.ex.run({'op': 'select', 'el': self.el('学位'), 'value': '硕士'})
        self.assertTrue(r['ok'], r)
        self.assertEqual(self.V().get('deg'), 'Master')
        self.assertTrue(seen['img'].startswith('data:image/jpeg'))

    def test_visual_fail_reported(self):
        self.ex.vision_pick = lambda img, brief: {'action': 'fail', 'reason': '没有意思相同的选项'}
        r = self.ex.run({'op': 'select', 'el': self.el('学位'), 'value': '博士后'})
        self.assertFalse(r['ok'])
        self.assertIn('视觉点选也没成功', r['msg'])
        self.assertNotIn('deg', self.V())

    def test_text_date_precision(self):
        r = self.ex.run({'op': 'fill', 'el': self.el('入学时间'), 'value': '2024-08-12'})
        self.assertTrue(r['ok'], r)
        self.assertEqual(self.page.evaluate("document.getElementById('t1').value"), '2024.08')


FORM_A = '''<!doctype html><html><head><meta charset="utf-8"><title>单位甲网申</title></head><body>
<label>姓名：<input id="n"></label><br><label>毕业院校：<input id="s"></label><button onclick="window.LOG=1">提交申请</button></body></html>'''
FORM_B = FORM_A.replace('单位甲', '单位乙')
RESUME = '北森\n姓名：张三\n毕业院校：中国示例大学\n' + '其他。' * 50


@unittest.skipUnless(HAVE_BROWSER, '没有找到 Chrome / Edge，跳过浏览器集成测试')
class Concurrent(unittest.TestCase):
    """两个窗口、两份填写同时跑（假模型），互不干扰，各自填完。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name, html in (('a.html', FORM_A), ('b.html', FORM_B)):
            with open(os.path.join(self.tmp, name), 'w', encoding='utf-8') as f:
                f.write(html)
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=self.tmp, **k)
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.port = free_port()
        env = patch.dict(os.environ, {'TOUDI_AUTOFILL_PROFILE': os.path.join(self.tmp, 'profile'), 'TOUDI_AUTOFILL_HEADLESS': '1'})
        env.start()
        self.addCleanup(env.stop)
        base = 'http://127.0.0.1:%d/' % self.httpd.server_address[1]
        cdp.launch(base + 'a.html', port=self.port, headless=True)
        self.addCleanup(cdp.close_browser, self.port)
        cdp.open_window(self.port, base + 'b.html')
        time.sleep(1.5)
        d = os.path.join(self.tmp, 'data')
        os.makedirs(os.path.join(d, 'resumes'))
        with open(os.path.join(d, 'resumes', '主简历.txt'), 'w', encoding='utf-8') as f:
            f.write(RESUME)
        for mod, name, val in [(sk, 'SKILL_DIR', os.path.join(d, 'skills')), (sk, 'MEMORY_FILE', os.path.join(d, 'memory.json')),
                               (resume, 'RESUME_DIR', os.path.join(d, 'resumes')), (af, 'LOG_DIR', os.path.join(d, 'logs')),
                               (af, 'SETTINGS_FILE', os.path.join(d, 'settings.json'))]:
            p = patch.object(mod, name, val)
            p.start()
            self.addCleanup(p.stop)
        af.save_settings({'browser_port': self.port, 'screenshots': 'never', 'max_parallel': 2, 'learn': False})
        saved = dict(af._SESSIONS)
        af._SESSIONS.clear()
        self.addCleanup(lambda: (af._SESSIONS.clear(), af._SESSIONS.update(saved)))

    def test_two_at_once(self):
        def chat(msgs, **kw):
            user = msgs[-1]['content']
            time.sleep(0.3)
            ids = {}
            for line in user.split('\n'):
                for lab in ('姓名', '毕业院校'):
                    if lab in line and '[' in line and not ids.get(lab):
                        ids[lab] = line.split('[', 1)[1].split(']', 1)[0]
            filled = '张三' in user and '中国示例大学' in user
            acts = [] if filled else [{'op': 'fill', 'el': ids['姓名'], 'value': '张三'}, {'op': 'fill', 'el': ids['毕业院校'], 'value': '中国示例大学'}]
            return json.dumps({'page': '基本信息', 'actions': acts, 'difficulty': 1, 'done': filled, 'summary': 'ok'}, ensure_ascii=False), {'input': 1, 'output': 1}
        fake_scope = {'vision_eff': {'configured': True, 'label': 'x'}, 'text_eff': {'configured': True, 'label': 'x'}, 'name': 'fake'}
        pages = [p for p in cdp.pages(self.port) if p['url'].startswith('http')]
        self.assertEqual(len(pages), 2)
        with patch.object(ai_providers, 'chat', chat), patch.object(ai_providers, 'scope_status', return_value=fake_scope):
            a = af.start(None, '', '', pages[0]['id'])
            b = af.start(None, '', '', pages[1]['id'])
            with self.assertRaises(af.AutofillError):
                af.start(None, '', '', '')                      # 已经两份了
            deadline = time.time() + 60
            while time.time() < deadline and any(af.current(x['sid']).state in af.ACTIVE for x in (a, b)):
                time.sleep(0.5)
        for x in (a, b):
            s = af.current(x['sid'])
            self.assertEqual(s.state, 'finished', s.log[-5:])
        vals = []
        for p in pages:
            pg = cdp.Page(self.port, p)
            vals.append(pg.evaluate("document.getElementById('n').value + '|' + document.getElementById('s').value + '|' + document.title"))
            pg.close()
        self.assertEqual(sorted(v.split('|')[2] for v in vals), ['单位乙网申', '单位甲网申'])
        self.assertTrue(all(v.startswith('张三|中国示例大学|') for v in vals), vals)
        self.assertNotEqual(af.current(a['sid']).target_id, af.current(b['sid']).target_id)


if __name__ == '__main__':
    unittest.main()
