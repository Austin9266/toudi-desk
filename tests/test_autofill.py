# -*- coding: utf-8 -*-
"""网申助手：隐私遮罩、平台识别、页面结构整理、日期与选项比较、技能库与经验、投递进度联动、
模型输出校验、执行器的安全拦截、WebSocket 帧、岗位库改网址接口。
不联网、不调真模型、不开浏览器（浏览器端的集成测试在 test_autofill_browser.py，没装 Chrome 时自动跳过）。"""
import json
import os
import shutil
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

import autofill as af
import autofill_skills as sk
import cdp
import db
import resume
import server

RESUME = '''林小满的个人信息材料（北森）
个人基本信息
姓名：林小满
证件类型：身份证
证件号码：110101200001011234
身份证住址：示例市示例区幸福路 1 号
手机号类型：中国大陆
手机号／手机号码：13800138000
邮箱：xiaoman@example.com
微信号：13800138000
紧急联系人：林大山
教育经历 1（硕士研究生 - 示例大学）
学校名称：示例大学
学号：2023000001
教育经历 2（硕士研究生 - 样例大学）
学校名称：样例大学
学号：900000002
留服认证编号：990000003
家庭情况 2：母亲
姓名：陈小雨
工作单位：示例市第一中学
联系电话：13900139000
是否受过处分：否
''' + '其他内容。' * 60


def rec(jid, **kw):
    r = db.blank_record()
    r.update({'岗位ID': jid, '单位名称': '单位' + jid, '可投递岗位': '产品岗', '更新日期': '2026-11-01', '投递截止时间': '尽快投递'})
    r.update(kw)
    return r


class TmpData(unittest.TestCase):
    """autofill_data 放到临时目录。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        data = os.path.join(self.tmp, 'autofill_data')
        for mod, name, val in [(af, 'DATA_DIR', data), (resume, 'RESUME_DIR', os.path.join(data, 'resumes')), (af, 'LOG_DIR', os.path.join(data, 'logs')),
                               (af, 'SETTINGS_FILE', os.path.join(data, 'settings.json')), (sk, 'SKILL_DIR', os.path.join(data, 'skills')),
                               (sk, 'MEMORY_FILE', os.path.join(data, 'memory.json'))]:
            p = patch.object(mod, name, val)
            p.start()
            self.addCleanup(p.stop)


class Masking(unittest.TestCase):
    def test_tokens_named_by_entry_and_nothing_leaks(self):
        m = af.Masker(RESUME)
        masked = m.mask(RESUME)
        for secret in ('110101200001011234', '13800138000', 'xiaoman@example.com', '2023000001', '900000002', '13900139000', '幸福路'):
            self.assertNotIn(secret, masked)
        self.assertIn('证件号码：{{证件号码}}', masked)
        self.assertIn('微信号：{{手机号码}}', masked)            # 同一个值只用一个占位符
        self.assertIn('{{示例大学学号}}', m.tokens)
        self.assertIn('{{样例大学学号}}', m.tokens)
        self.assertIn('{{母亲联系电话}}', m.tokens)              # 家庭成员不被“工作单位”带偏
        self.assertIn('手机号类型：中国大陆', masked)             # “类型”不是敏感值
        self.assertIn('紧急联系人：林大山', masked)               # 名字不遮
        self.assertIn('是否受过处分：否', masked)

    def test_unmask_and_unknown_token(self):
        m = af.Masker(RESUME)
        self.assertEqual(m.unmask('{{证件号码}}'), '110101200001011234')
        self.assertEqual(m.unmask('电话 {{手机号码}}'), '电话 13800138000')
        with self.assertRaises(af.AutofillError):
            m.unmask('{{身份证}}')
        self.assertIn('13800138000', m.values())

    def test_page_values_masked_in_snapshot_text(self):
        m = af.Masker(RESUME)
        snap = {'els': [{'id': '1', 'k': 'text', 'w': 'input', 'lab': '手机', 'val': '13800138000'}], 'popups': [], 'dialogs': [], 'tables': [], 'msgs': []}
        text, st = af.format_snapshot(snap, m)
        self.assertNotIn('13800138000', text)
        self.assertIn('{{手机号码}}', text)


class Platforms(TmpData):
    def test_detect_platform(self):
        self.assertEqual(af.detect_platform('https://demo.zhiye.com/job/1')[0], '北森')
        self.assertEqual(af.detect_platform('https://xiaoyuan.zhaopin.com/x')[0], '智联招聘')
        self.assertEqual(af.detect_platform('https://campus.51job.com/a')[0], '前程无忧')
        self.assertEqual(af.detect_platform('https://www.iguopin.com/resume')[0], '国聘')
        self.assertEqual(af.detect_platform('https://wecruit.hotjob.cn/SU1/pb')[0], 'Hotjob')
        self.assertEqual(af.detect_platform('https://career.abc.com/', {'hosts': ['static.italent.cn'], 'foot': ''})[0], '北森')
        self.assertEqual(af.detect_platform('https://app.mokahr.com/x', {'hosts': [], 'foot': ''})[0], '')

    def test_resume_save_detect_and_backup(self):
        info = resume.save_resume('', RESUME)
        self.assertEqual(info['platform'], '北森')
        self.assertTrue(info['exists'])
        self.assertGreater(info['masked'], 5)
        resume.save_resume('北森', RESUME + '新增')
        self.assertTrue(os.listdir(os.path.join(resume.RESUME_DIR, '_旧版')))
        with self.assertRaises(af.AutofillError):
            resume.save_resume('', '太短')
        self.assertEqual(resume.save_resume('', '没有平台名的简历\n' + '内容' * 200)['platform'], resume.MAIN)   # 看不出平台：当主简历
        self.assertEqual(resume.detect_resume_platform('林小满 个人简历（Hotjob（大易）平台版）'), 'Hotjob')
        self.assertEqual(resume.detect_resume_platform('林小满 个人简历（国聘平台版）'), '国聘')

    def test_settings_normalized(self):
        s = af.save_settings({'threshold': 99, 'max_steps': 1, 'screenshots': 'x', 'default_platform': '牛客', 'allow_edit': 'yes', 'nope': 1})
        self.assertEqual((s['threshold'], s['max_steps'], s['screenshots'], s['default_platform'], s['allow_edit']), (10, 5, 'auto', '主简历', False))
        self.assertNotIn('nope', s)


class Values(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(af.parse_date('2024-08-12'), (2024, 8, 12))
        self.assertEqual(af.parse_date('2024年8月'), (2024, 8, None))
        self.assertEqual(af.parse_date('2024/8/1'), (2024, 8, 1))
        self.assertIsNone(af.parse_date('2024-13-01'))
        self.assertEqual(af.format_date((2024, 8, 12), 'month', '/'), '2024/08')
        self.assertEqual(af.format_date((2024, 8, 12), 'date', '年'), '2024年08月12日')
        self.assertEqual(af.date_sep('yyyy/mm/dd'), '/')
        self.assertEqual(af.date_sep('', ['2025年09月']), '年')
        self.assertEqual(af.date_variant('el-date:month'), 'month')
        self.assertEqual(af.date_variant('ant-date:date', '请选择年月'), 'month')
        self.assertEqual(af.head_ym('2026 年 12 月'), (2026, 12))
        self.assertEqual(af.head_ym('Dec2026'), (2026, 12))
        self.assertTrue(af.month_match('九月', 9) and af.month_match('9月', 9) and af.month_match('Sep', 9))
        self.assertFalse(af.month_match('10月', 1))

    def test_same_value(self):
        self.assertTrue(af.same_value('date', '2024/08/12', '2024-08-12'))
        self.assertTrue(af.same_value('date', '2024-8-1', '2024-08-01'))
        self.assertFalse(af.same_value('date', '2024-08-13', '2024-08-12'))
        self.assertTrue(af.same_value('select', '硕士研究生', '硕士'))
        self.assertTrue(af.same_value('cascader', '浙江 / 杭州 / 西湖区', '浙江/杭州/西湖区'))
        self.assertTrue(af.same_value('text', ' 林小满 ', '林小满'))
        self.assertFalse(af.same_value('select', '', '男'))


class Format(unittest.TestCase):
    def test_snapshot_text(self):
        snap = {'url': 'https://x.zhiye.com/a', 'title': 't', 'captcha': 1, 'login': 0, 'cross': [],
                'msgs': [{'t': '保存成功', 'kind': 'ok', 'ago': 1}], 'dialogs': [{'title': '选择学校'}],
                'popups': [{'i': 1, 'kind': 'select', 'opts': [{'id': '40', 't': '本科'}, {'id': '41', 't': '硕士研究生', 'sel': 1}]}],
                'tables': [{'sec': '教育信息', 'heads': ['学校名称', '入学时间'], 'rows': [['示例大学', '2025-09-01']], 'total': 1, 'empty': ''}],
                'els': [{'id': '1', 'k': 'text', 'w': 'input', 'lab': '姓名', 'req': 1, 'val': '', 'sec': '基本信息'},
                        {'id': '2', 'k': 'select', 'w': 'el-select', 'lab': '学历', 'req': 1, 'val': '', 'sec': '教育信息', 'ph': '请选择'},
                        {'id': '3', 'k': 'picker', 'w': 'readonly-input', 'lab': '学校名称', 'ro': 1, 'val': '', 'sec': '教育信息', 'near': [{'id': '4', 't': '搜索'}]},
                        {'id': '5', 'k': 'text', 'w': 'input', 'lab': '雅思', 'val': '7.5', 'err': '只能输入整数', 'sec': '语言'},
                        {'id': '6', 'k': 'checkbox', 'w': 'el-checkbox', 'lab': '我已阅读并同意', 'val': '未勾选', 'consent': 1, 'sec': '语言'},
                        {'id': '9', 'k': 'button', 'w': 'button', 'lab': '提交简历', 'danger': 1, 'sec': '语言'},
                        {'id': '10', 'k': 'text', 'w': 'input', 'lab': '搜索学校', 'val': '', 'dlg': 1, 'sec': '选择学校'}]}
        text, st = af.format_snapshot(snap, None)
        self.assertIn('验证码', text)
        self.assertIn('[40]本科', text)
        self.assertIn('[41]硕士研究生(已选)', text)
        self.assertIn('示例大学|2025-09-01', text)
        self.assertIn('[1] 文本 姓名* ｜＝空', text)
        self.assertIn('只读（不能直接打字）', text)
        self.assertIn('旁边按钮 [4]搜索', text)
        self.assertIn('⚠报错“只能输入整数”', text)
        self.assertIn('同意协议类', text)
        self.assertIn('[9]提交简历(禁止点：最终提交)', text)
        self.assertLess(text.index('弹窗：选择学校'), text.index('■ 基本信息'))  # 弹窗里的放最前
        self.assertEqual(st['empty_req'], 2)
        self.assertEqual(st['errors'], 1)


class Skills(TmpData):
    def test_builtin_order_and_learned_priority(self):
        self.assertEqual([s['id'] for s in sk.match('ant-date:date')][:2], ['b-ant-date', 'b-date-panel'])
        self.assertEqual(sk.match('readonly-input', label='学校名称')[0]['id'], 'b-search-picker')
        self.assertEqual(sk.match('readonly-input', label='籍贯'), [])
        s = sk.save_learned({'name': '本站下拉', 'widget': 'readonly-select', 'host': 'x.zhiye.com', 'macro': [{'op': 'open'}, {'op': 'click_text', 'text': '$value', 'in': 'page'}],
                             'source': 'demo', 'verified': True})
        self.assertEqual(s['ok'], 1)
        self.assertEqual(sk.match('readonly-select', 'x.zhiye.com')[0]['id'], s['id'])
        self.assertEqual(sk.match('readonly-select', 'other.com')[0]['id'], 'b-generic-select')
        for _ in range(4):
            sk.record(s['id'], False)
        self.assertNotIn(s['id'], [x['id'] for x in sk.match('readonly-select', 'x.zhiye.com')])  # 失败多于成功、失败 ≥3：自动停用
        sk.set_enabled(s['id'], True)
        self.assertEqual(sk.match('readonly-select', 'x.zhiye.com')[0]['id'], s['id'])
        for _ in range(5):
            sk.record('b-el-select', False)
        self.assertEqual(sk.match('el-select')[0]['id'], 'b-el-select')  # 内置的不自动停用
        sk.delete_skill(s['id'])
        self.assertIsNone(sk.get_skill(s['id']))
        with self.assertRaises(ValueError):
            sk.delete_skill('b-el-select')

    def test_macro_validation(self):
        with self.assertRaises(ValueError):
            sk.clean_macro([{'op': 'eval', 'text': 'alert(1)'}])
        with self.assertRaises(ValueError):
            sk.clean_macro([{'op': 'key', 'key': 'Meta+Q'}])
        m = sk.clean_macro([{'op': 'wait', 'ms': 99999}, {'op': 'click_text', 'text': '查询', 'in': 'nowhere', 'junk': 1}])
        self.assertEqual(m, [{'op': 'wait', 'ms': 5000}, {'op': 'click_text', 'text': '查询', 'in': 'page'}])

    def test_notes(self):
        self.assertEqual(len(sk.list_notes()), len(sk.DEFAULT_NOTES))   # 首次使用带上几条通用经验
        n = sk.add_note('site', 'X.ZHIYE.com', '雅思成绩只能填整数', 'ai')
        n2 = sk.add_note('site', 'x.zhiye.com', '雅思成绩只能填整数。', 'error')
        self.assertEqual(n['id'], n2['id'])                              # 相同的经验只记一次
        self.assertIn('雅思成绩只能填整数', [x['text'] for x in sk.notes_for('x.zhiye.com', '北森')])
        self.assertNotIn('雅思成绩只能填整数', [x['text'] for x in sk.notes_for('y.com', '北森')])
        self.assertTrue(any('添加' in x['text'] for x in sk.notes_for('', '北森')))
        self.assertTrue(sk.delete_note(n['id']))
        with self.assertRaises(ValueError):
            sk.add_note('site', '', 'x')


class Progress(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = db.Store(self.tmp, dict(db.DEFAULT_CONFIG))
        db.write_xlsx(self.store.path, [rec('J0001'), rec('J0002', 投递状态='等待笔试'), rec('J0003', 投递状态='填写中')], [], self.store.cfg)
        self.store._records = None

    def test_filling_then_done_never_backwards(self):
        r = af.mark_filling(self.store, 'J0001')
        self.assertTrue(r['changed'])
        self.assertEqual(self.store.get('J0001')['投递状态'], '填写中')
        self.assertEqual(self.store.get('J0001')['更新人'], '网申助手')
        self.assertFalse(af.mark_filling(self.store, 'J0002')['changed'])  # 后面的阶段不倒退
        self.assertEqual(self.store.get('J0002')['投递状态'], '等待笔试')
        r = af.mark_done(self.store, 'J0001')
        self.assertTrue(r['changed'])
        self.assertEqual(self.store.get('J0001')['投递状态'], '已填完')
        self.assertTrue(self.store.get('J0001')['投递日期'])
        self.assertFalse(af.mark_done(self.store, 'J0002')['changed'])
        self.assertTrue(af.mark_done(self.store, 'J0003')['changed'])
        self.assertFalse(af.mark_filling(self.store, 'J9999')['ok'])

    def test_set_url_api(self):
        old = server.STORE
        server.STORE = self.store
        self.addCleanup(setattr, server, 'STORE', old)
        call = lambda body: server.Handler.__new__(server.Handler)._tool('/api/library/set-url', body)
        r = call({'id': 'J0001', 'url': ' https://hr.abc.com/apply/1 ', 'old': ''})
        self.assertTrue(r['changed'])
        self.assertEqual(self.store.get('J0001')['投递网址'], 'https://hr.abc.com/apply/1')
        self.assertEqual(self.store.get('J0001')['投递状态'], '')                      # 不碰投递进度
        self.assertTrue(any(e['who'].startswith('手动改网址') for e in self.store.history('J0001')))
        with self.assertRaises(ValueError):
            call({'id': 'J0001', 'url': 'https://new.com', 'old': '过时的旧值'})       # 别人刚改过
        with self.assertRaises(ValueError):
            call({'id': 'J0001', 'url': 'javascript:alert(1)'})
        self.assertTrue(call({'id': 'J0001', 'url': 'hr@example.com'})['changed'])        # 邮箱投递


class FakePage(object):
    """假的标签页：call_af 按函数名返回预设结果，记录点击和输入。"""

    def __init__(self, answers):
        self.answers = answers
        self.clicks, self.typed, self.keys = [], [], []
        self.alive = True

    def call_af(self, fn, *args, **kw):
        a = self.answers.get(fn)
        return a(*args) if callable(a) else a

    def evaluate(self, expr, timeout=20, await_promise=True):
        if 'location.href' in expr:
            return 'https://x.com/a'
        return None

    def mouse_click(self, x, y, count=1):
        self.clicks.append((x, y))

    def insert_text(self, t):
        self.typed.append(t)

    def key(self, name, modifiers=0):
        self.keys.append(name)


class ExecutorGuards(TmpData):
    def make(self, prep, val=''):
        page = FakePage({'prep': lambda el: dict({'ok': True, 'x': 10, 'y': 10, 'k': 'text', 'wid': 'input', 'val': val}, **prep),
                         'val': {'ok': True, 'v': val}, 'focusInput': {'ok': True}, 'commit': {'ok': True}, 'errOf': '', 'setNative': {'ok': True}})
        ex = af.Executor(page, af.Masker(RESUME), host='x.com', platform='北森', page_js='')
        ex.settle = lambda *a, **k: None
        return ex, page

    def test_submit_and_delete_blocked(self):
        ex, page = self.make({'text': '提交简历', 'danger': 1, 'k': ''})
        ex.elmap = {'9': {'id': '9', 'k': 'button', 'lab': '提交简历'}}
        r = ex.run({'op': 'click', 'el': '9'})
        self.assertFalse(r['ok'])
        self.assertTrue(r['blocked'])
        self.assertEqual(page.clicks, [])
        ex, page = self.make({'text': '删除', 'k': ''})
        ex.elmap = {'7': {'id': '7', 'k': 'button', 'lab': '删除'}}
        self.assertTrue(ex.run({'op': 'click', 'el': '7'})['blocked'])
        ex.approved.add('7')                                    # 使用者同意以后才点
        self.assertTrue(ex.run({'op': 'click', 'el': '7'})['ok'])
        self.assertEqual(len(page.clicks), 1)

    def test_captcha_consent_upload_go_to_human(self):
        ex, page = self.make({})
        ex.elmap = {'1': {'id': '1', 'k': 'text', 'lab': '验证码'}, '2': {'id': '2', 'k': 'checkbox', 'lab': '我已阅读并同意', 'consent': 1},
                    '3': {'id': '3', 'k': 'upload', 'lab': '简历附件'}}
        self.assertTrue(ex.run({'op': 'fill', 'el': '1', 'value': '1234'})['human'])
        self.assertTrue(ex.run({'op': 'check', 'el': '2', 'value': True})['human'])
        self.assertTrue(ex.run({'op': 'click', 'el': '3'})['human'])
        self.assertEqual(page.clicks, [])
        self.assertEqual(page.typed, [])

    def test_fill_types_real_value_and_reports_masked(self):
        ex, page = self.make({})
        ex.elmap = {'1': {'id': '1', 'k': 'text', 'lab': '证件号码'}}
        page.answers['val'] = {'ok': True, 'v': '110101200001011234'}
        r = ex.run({'op': 'fill', 'el': '1', 'value': '{{证件号码}}'})
        self.assertTrue(r['ok'])
        self.assertEqual(page.typed, ['110101200001011234'])    # 输入的是真实值
        self.assertEqual(r['value'], '{{证件号码}}')              # 给模型看的结果是占位符
        self.assertNotIn('110101', json.dumps(ex.trace, ensure_ascii=False))

    def test_existing_content_not_changed_unless_mine(self):
        ex, page = self.make({'val': '已有内容'}, val='已有内容')
        ex.elmap = {'1': {'id': '1', 'k': 'text', 'lab': '自我评价'}}
        r = ex.run({'op': 'fill', 'el': '1', 'value': '新内容'})
        self.assertFalse(r['ok'])
        self.assertTrue(r['kept'])
        self.assertEqual(page.typed, [])
        ex.mine.add('1')                                        # 这次会话自己填的：可以改
        page.answers['val'] = {'ok': True, 'v': '新内容'}
        self.assertTrue(ex.run({'op': 'fill', 'el': '1', 'value': '新内容'})['ok'])


class ModelOutput(TmpData):
    def test_clean(self):
        s = af.Session(settings=af.load_settings())
        s.ex = af.Executor(FakePage({}), af.Masker(''), page_js='')
        s.ex.elmap = {'1': {'id': '1', 'k': 'text'}, '2': {'id': '2', 'k': 'button'}}
        out = s._clean({'actions': [{'op': 'fill', 'el': '[1]', 'value': 'a'}, {'op': 'eval', 'el': '1'}, {'op': 'click', 'el': '99'},
                                    {'op': 'key', 'value': 'Enter'}, {'op': 'click', 'el': 'e2', 'for': '[1]'}],
                        'difficulty': '12', 'ask_human': {'kind': 'weird', 'question': '选哪个？', 'options': ['A', 'B']},
                        'plan': [{'item': '基本信息', 'status': 'doing'}, {'x': 1}], 'remember': [{'scope': 'site', 'text': '规律'}], 'done': 'yes'}, {})
        self.assertEqual([a['op'] for a in out['actions']], ['fill', 'key', 'click'])
        self.assertEqual(out['actions'][0]['el'], '1')
        self.assertEqual(out['actions'][2]['for'], '1')
        self.assertEqual(out['difficulty'], 10)
        self.assertEqual(out['ask_human']['kind'], 'stuck')
        self.assertFalse(out['done'])                            # 只有 true 才算
        self.assertEqual(len(out['plan']), 1)
        self.assertTrue(any('99' in r['msg'] for r in s.results))  # 不在页面上的编号会告诉模型

    def test_control_states(self):
        s = af.Session(settings=af.load_settings())
        s.state = 'running'
        s.control('pause')
        self.assertTrue(s.pause_req)
        with self.assertRaises(af.AutofillError):
            s.control('skip')                                    # 运行中不需要回复
        s.control('hint', {'text': '学校搜英文名'})               # 但可以随时补一句指导
        self.assertIn('学校搜英文名', s.hints)
        s.state = 'waiting'
        s.control('option', {'value': 'A'})
        self.assertEqual(s.answer['type'], 'option')
        s.control('stop')
        self.assertTrue(s.stop_req)


class WebSocketFrames(unittest.TestCase):
    def test_roundtrip_with_extended_lengths(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        ws = cdp.WebSocket.__new__(cdp.WebSocket)
        ws.sock, ws._buf, ws._send_lock, ws.closed = a, bytearray(), threading.Lock(), False
        peer = cdp.WebSocket.__new__(cdp.WebSocket)
        peer.sock, peer._buf, peer._send_lock, peer.closed = b, bytearray(), threading.Lock(), False
        for n in (5, 300, 70000):
            msg = '网' * n
            t = threading.Thread(target=ws.send, args=(msg,))
            t.start()
            self.assertEqual(peer.recv(), msg)                   # 客户端发的帧带掩码，对端能解开
            t.join()
        # 服务端发来的不带掩码的分片帧 + ping
        payload = 'hello'.encode()
        b.sendall(bytes([0x89, 0]) + bytes([0x01, 2]) + payload[:2] + bytes([0x80, 3]) + payload[2:])
        self.assertEqual(ws.recv(), 'hello')
        pong = peer._recv_exact(2)
        self.assertEqual(pong[0] & 0x0F, 0xA)                    # 回了 pong


class ServerRoutes(unittest.TestCase):
    def test_known_ops(self):
        h = server.Handler.__new__(server.Handler)
        with self.assertRaises(ValueError):
            h._autofill('nope', {})
        self.assertIn(h._autofill('state', {})['state'], ('idle', 'stopped', 'finished', 'error', 'running', 'paused', 'waiting', 'starting'))
        self.assertIn('/autofill', server.PAGES)


if __name__ == '__main__':
    unittest.main()
