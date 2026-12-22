# -*- coding: utf-8 -*-
"""清退（已清退表）、按规则整理、笔面试 → 投递进度。全部用临时目录里的表格，不联网、不调真模型。"""
import datetime, json, os, shutil, tempfile, unittest
from unittest.mock import patch
import openpyxl
import db, cleanup_rules as cr, progress_match as pm, exam_events
from importer import Importer

TODAY = datetime.date(2026, 11, 28)
NO_AI = {'configured': False, 'label': 'x', 'model': 'm', 'id': 'deepseek', 'storage': 'keychain'}
AI_ON = {'configured': True, 'label': 'DeepSeek', 'model': 'm', 'id': 'deepseek', 'storage': 'keychain'}


def rec(jid, **kw):
    r = db.blank_record()
    r.update({'岗位ID': jid, '单位名称': '单位' + jid, '可投递岗位': '产品岗', '更新日期': '2026-11-01', '投递截止时间': '尽快投递'})
    r.update(kw)
    return r


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp)
        self.store = self.make()

    def make(self, _='test'):
        return db.Store(self.tmp, dict(db.DEFAULT_CONFIG))

    def seed(self, records):
        db.write_xlsx(self.store.path, records, [], self.store.cfg)
        # 用日志记一份数据快照，模拟真实情况（旧版程序靠它把删掉的行“补回来”）
        self.store.log.append([{'v': 1, 'kind': 'data', 'id': r['岗位ID'], 'ts': 1000 + i, 'time': 'x', 'who': 'AI',
                                'fields': {k: r.get(k, '') for k in db.DATA_FIELDS}} for i, r in enumerate(records)])
        self.store._records = None


class Archive(Base):
    def test_round_trip_and_snapshot(self):
        self.seed([rec('J0001', 薪资预估='约8–10万/年', AI岗位解读='解读', 投递网址='https://a.com/x'),
                   rec('J0002', 投递状态='已填完', 人工备注='备注'), rec('J0003')])
        before = {r['岗位ID']: {k: r[k] for k in db.COLUMNS} for r in self.store.load(repair=False)}
        out = self.store.set_archived([{'id': 'J0001', 'reason': '测试'}, 'J0001', 'J9999'], True, who='我')
        self.assertEqual((out['done'], out['missing'], out['written']), (['J0001'], ['J9999'], True))
        wb = openpyxl.load_workbook(self.store.path)
        self.assertEqual(wb.sheetnames[:2], ['岗位表', '已清退'])
        self.assertEqual(wb['岗位表'].max_row, 4)  # 两行表头 + 2 条
        rows, _ = db.read_xlsx(self.store.path)
        self.assertEqual(len(rows), 3)
        for r in rows:  # 所有字段原样读回（导入核验依赖这一点）
            self.assertEqual({k: r[k] for k in db.COLUMNS}, before[r['岗位ID']])
        a = [r for r in rows if r['_archived']][0]
        self.assertEqual((a['岗位ID'], a['_archive']['reason'], a['_archive']['who']), ('J0001', '测试', '我'))
        fresh = self.make('other')
        snap = fresh.snapshot()
        self.assertEqual([r['岗位ID'] for r in snap['records']], ['J0002', 'J0003'])
        self.assertEqual(snap['archived'][0]['岗位ID'], 'J0001'); self.assertEqual(snap['archived'][0]['_archive']['reason'], '测试')
        self.assertIsNotNone(fresh.get('J0001'))  # 关联、导入去重仍能找到它
        self.assertEqual(fresh.set_archived(['J0001'], True)['skipped'], ['J0001'])
        self.assertEqual(fresh.set_archived(['J0001'], False)['done'], ['J0001'])
        self.assertFalse(self.make('third').get('J0001')['_archived'])
        self.assertNotIn('已清退', openpyxl.load_workbook(self.store.path).sheetnames)
        # 恢复过的行每次读表都会重放恢复条目，但不能因此反复写表
        m = os.stat(self.store.path).st_mtime_ns
        s4 = self.make('fourth'); s4.load(); s4._records = None; s4.load()
        self.assertEqual(os.stat(self.store.path).st_mtime_ns, m)

    def test_old_version_brings_rows_back_then_new_version_relocates(self):
        self.seed([rec('J0001'), rec('J0002')])
        self.store.set_archived([{'id': 'J0001', 'reason': '旧'}], True)
        # 旧版程序不认识 archive 条目：按日志把 J0001 补回主表，同时保留“已清退”表
        wb = openpyxl.load_workbook(self.store.path); ws = wb['岗位表']
        self.assertEqual(ws.max_row, 3)
        rows = [rec('J0001'), rec('J0002')]
        rows[0][db.STAMP_DATA] = 1000; rows[1][db.STAMP_DATA] = 1001
        wb.remove(ws); ws = wb.create_sheet('岗位表', 0); db._build_sheet(ws, rows, [], self.store.cfg); wb.save(self.store.path)
        raw, _ = db.read_xlsx(self.store.path)
        self.assertEqual(sorted(r['岗位ID'] for r in raw), ['J0001', 'J0002'])  # 两张表里的同一条合并成一条
        s2 = self.make('new'); s2.load()
        self.assertTrue(s2.get('J0001')['_archived'])
        self.assertEqual(openpyxl.load_workbook(self.store.path)['岗位表'].max_row, 3)  # 已整理回去

    def test_new_ids_never_reuse_archived(self):
        self.seed([rec('J0001'), rec('J0005')])
        self.store.set_archived(['J0005'], True)
        created, _ = self.store.upsert_data([{'单位名称': '新单位', '可投递岗位': '产品'}])
        self.assertEqual(created, ['J0006'])

    def test_import_matching_archived_job(self):
        self.seed([rec('J0001', 单位名称='甲集团', 可投递岗位='产品岗', 投递截止时间='2026年12月1日'), rec('J0002', 单位名称='乙集团', 可投递岗位='运营岗')])
        self.store.set_archived(['J0001', 'J0002'], True)
        imp = Importer(self.store)
        p = imp.preview([{'单位名称': '甲集团', '可投递岗位': '产品岗', '投递截止时间': '2026年12月1日'},
                         {'单位名称': '乙集团', '可投递岗位': '运营岗', '投递截止时间': '2026年12月20日'}], who='测试')
        kinds = {it['row']['单位名称']: it for it in p['items']}
        self.assertEqual(kinds['甲集团']['kind'], '无变化'); self.assertIn('不会写入也不会恢复', kinds['甲集团']['note'])
        self.assertEqual(kinds['乙集团']['kind'], '更新'); self.assertIn('恢复到岗位库', kinds['乙集团']['note'])
        self.assertEqual(p['count'], 0)
        out = imp.apply(p['token'])  # 数量核验要把已清退的也算上，不能报错
        self.assertEqual((out['updated'], out['restored'], out['total']), (['J0002'], ['J0002'], 1))
        self.assertTrue(self.store.get('J0001')['_archived']); self.assertFalse(self.store.get('J0002')['_archived'])


class BatchIntent(Base):
    """岗位库批量操作：一次改多条的意向，只写一次表、每条一条 track 日志，其他投递跟踪列不动。"""
    def test_store_many(self):
        self.seed([rec('J0001'), rec('J0002', 意向='三星', 投递状态='已投递', 人工备注='留着'), rec('J0003'), rec('J0004')])
        self.store.set_archived(['J0004'], True)
        out = self.store.save_tracking_many([{'id': i, 'fields': {'意向': '三星'}} for i in ('J0001', 'J0002', 'J0003', 'J0004', 'J9999', 'J0001')], who='批量操作')
        self.assertEqual(out['done'], ['J0001', 'J0003'])
        self.assertEqual(out['skipped'], ['J0002'])
        self.assertEqual(sorted(out['missing']), ['J0004', 'J9999'])
        self.assertTrue(out['written'])
        fresh = self.make('other')
        self.assertEqual(fresh.get('J0001')['意向'], '三星'); self.assertEqual(fresh.get('J0001')['更新人'], '批量操作')
        self.assertEqual(fresh.get('J0002')['人工备注'], '留着'); self.assertEqual(fresh.get('J0002')['投递状态'], '已投递')
        out = fresh.save_tracking_many([{'id': 'J0002', 'fields': {'意向': ''}}])
        self.assertEqual(out['done'], ['J0002'])
        again = self.make('third').get('J0002')
        self.assertEqual(again['意向'], ''); self.assertEqual(again['投递状态'], '已投递'); self.assertEqual(again['人工备注'], '留着')

    def test_route(self):
        import server
        self.seed([rec('J0001'), rec('J0002')])
        old = server.STORE; server.STORE = self.store; self.addCleanup(setattr, server, 'STORE', old)
        call = lambda path, body: server.Handler.__new__(server.Handler)._tool(path, body)
        out = call('/api/library/batch-intent', {'ids': ['J0001', 'J0002'], 'intent': '两星', 'who': '我'})
        self.assertEqual(out['done'], ['J0001', 'J0002'])
        self.assertEqual(self.store.get('J0002')['更新人'], '批量操作')
        for body in ({'ids': []}, {'ids': ['J0001'], 'intent': '随便'}, {'ids': ['../x'], 'intent': '三星'}):
            with self.assertRaises(ValueError):
                call('/api/library/batch-intent', body)


class Rules(unittest.TestCase):
    def test_salary(self):
        cases = {'约8–12万/年': 8333, '官方：8–10K/月（约10–13万/年）': 9583, '官方：6–8K/月×14薪（约8.4–11.2万/年）': 8166,
                 '官方公布9W–11W，以招聘方最终口径为准': 8333, '官方：硕士6000–12000元/月（约7–14万/年）': 9000,
                 '约10–15万/年（估算）': 10416, '1.2–1.5万/月': 13500, '官方：青年人才硕士首年年薪15万元': 12500,
                 '职能岗8-11万/年；研发岗12-24万/年可对照': 15000}
        for text, want in cases.items():
            self.assertAlmostEqual(cr.monthly_mid(text), want, delta=1, msg=text)
        for text in ('未披露，不作无依据估算', '', '非真实招聘，不作薪资预估', 'GPA 3.2/4.0'):
            self.assertIsNone(cr.monthly_mid(text))

    def test_deadline(self):
        self.assertEqual(cr.deadline('2026年10月31日', '2026-08-01'), (datetime.date(2026, 10, 31), 'explicit'))
        self.assertEqual(cr.deadline('1月10日', '2026-11-20'), (datetime.date(2027, 1, 10), 'rolled'))
        self.assertEqual(cr.deadline('尽快投递', '2026-11-20'), (None, ''))
        self.assertEqual(cr.default_before(TODAY), datetime.date(2026, 8, 1))
        self.assertEqual(cr.default_before(datetime.date(2026, 2, 3)), datetime.date(2025, 11, 1))

    def test_plan(self):
        recs = [rec('J0010', 更新日期='2026-11-20', 薪资预估='约8–12万/年'),                       # 薪资偏低
                rec('J0011', 更新日期='2026-11-20', 投递截止时间='2026年11月25日'),                  # 已截止
                rec('J0012', 更新日期='2026-11-20', 投递截止时间='2026年11月25日', 意向='两星'),      # 有操作：保留
                rec('J0013', 更新日期='2026-11-20', 薪资预估='未披露，不作无依据估算'),                 # 没披露：保留
                rec('J0014', 更新日期='2026-11-20', 薪资预估='约18–25万/年', 投递截止时间='2026年12月25日'),
                rec('J0015', 更新日期='2026-07-01'),                                               # 发布较早
                rec('J0016', 更新日期='2026-07-01', 意向='不考虑'),                                  # 早 + 不考虑
                rec('J0017', 更新日期='2026-07-01', 投递状态='已填完'),                              # 早但投过：保留
                rec('J0018', 更新日期=''),                                                         # 沿用上一行的日期（07-01）
                rec('J0019', 更新日期='2026-11-20', 投递截止时间='2026年11月25日')]                  # 日志里有投递跟踪：保留
        recs.append(rec('J0020', 更新日期='2026-07-01')); recs[-1]['_archived'] = True             # 已清退的不再列出
        items, summ = cr.plan(recs, TODAY, rules=['old', 'lowpay', 'expired'], salary=10000, track_ids={'J0019'})
        got = {i['id']: i['rules'] for i in items}
        self.assertEqual(got, {'J0010': ['lowpay'], 'J0011': ['expired'], 'J0015': ['old'], 'J0016': ['old'], 'J0018': ['old']})
        self.assertEqual((summ['total_active'], summ['count'], summ['before']), (10, 5, '2026-08-01'))
        self.assertIn('不考虑', [i for i in items if i['id'] == 'J0016'][0]['reason'])
        items, _ = cr.plan(recs, TODAY, rules=['expired'], track_ids={'J0019'})
        self.assertEqual([i['id'] for i in items], ['J0011'])


class Progress(Base):
    def setUp(self):
        super().setUp()
        self.seed([rec('J0011', 单位名称='星河人寿', 可投递岗位='数据分析与规划岗、运营支持岗', 投递状态='已填完'),
                   rec('J0012', 单位名称='星河人寿', 可投递岗位='产品岗实习生'),
                   rec('J0013', 单位名称='云金公司', 可投递岗位='产品运营岗', 投递状态='填写中'),
                   rec('J0014', 单位名称='远山航空', 可投递岗位='管理咨询岗', 投递状态='已填完'),
                   rec('J0015', 单位名称='远航技', 可投递岗位='综合职能岗', 投递状态='填写中'),
                   rec('J0016', 单位名称='星河银行', 可投递岗位='管理培训生', 投递状态='已拿Offer'),
                   rec('J0017', 单位名称='河南金融控股', 可投递岗位='产品运营类岗', 投递状态='已填完')])
        self.store.set_archived(['J0012'], True)
        self.ev = {'单位': '星河人寿资产管理有限公司', '岗位': '数据分析与规划岗', '类型': '面试', '日期': '2026-12-05', '开始': '14:00', '形式': '线下', '地点或链接': '北京'}

    def test_names(self):
        v = pm.name_variants
        self.assertEqual(v('甲航集团（乙航股份）'), ['甲航', '乙航'])
        self.assertGreaterEqual(pm.name_score(v('河南省金融控股集团有限公司'), v('河南金融控股')), 0.8)
        self.assertGreaterEqual(pm.name_score(v('云帆国际金融股份有限公司'), v('云金公司')), 0.7)
        self.assertEqual(pm.name_score(v('示例国际信托有限公司'), v('清泉（示例）投资管理公司')), 0)
        self.assertEqual(pm.status_default('等待笔试', '等待面试')[0], '')
        self.assertEqual(pm.status_default('等待面试', '面试完')[0], '等待面试')
        self.assertEqual(pm.status_default('未通过', '已拿Offer')[0], '')
        self.assertEqual(pm.status_default('等待面试', '已放弃')[0], '等待面试')

    def test_rule_suggest_without_ai(self):
        with patch('ai_providers.active_info', return_value=NO_AI):
            out = pm.suggest(self.store, [self.ev], '面试通知', use_ai=True, today=TODAY)
        g = out['groups'][0]
        self.assertEqual((g['job'], g['source'], g['stage'], g['proposed_status']), ('J0011', 'rule', '面试邀请', '等待面试'))
        c = g['candidates'][0]
        self.assertEqual((c['id'], c['default_status'], c['fill_position']), ('J0011', '等待面试', True))
        self.assertIn('J0012', [x['id'] for x in g['candidates']]); self.assertTrue([x for x in g['candidates'] if x['id'] == 'J0012'][0]['archived'])
        self.assertEqual(g['key_date'], '2026-12-05'); self.assertIn('面试 2026-12-05 14:00', g['note'])
        self.assertTrue(any('没有配置大模型' in w for w in out['warnings']))
        past = dict(self.ev, 日期='2026-11-04')
        with patch('ai_providers.active_info', return_value=NO_AI):
            g = pm.suggest(self.store, [past], '', use_ai=False, today=TODAY)['groups'][0]
        self.assertEqual((g['proposed_status'], g['key_date']), ('面试完', ''))

    def test_ai_choice_is_validated(self):
        ev = {'单位': '云帆国际金融股份有限公司', '类型': '测评', '日期': '2026-12-02', '开始': '09:30'}
        seen = {}
        usage = {'label': 'DeepSeek', 'model': 'm', 'input': 1, 'output': 1}

        def fake_chat(messages, **kw):
            seen['prompt'] = messages[0]['content']
            return json.dumps({'groups': [{'分组': 'g0', '岗位ID': 'J0013', '把握': '高', '理由': '云金公司即云帆国际金融', '阶段': '笔试测评邀请',
                                           '建议状态': '等待笔试', '实际投递岗位': '产品运营岗', '备注': '12月2日测评'}]}, ensure_ascii=False), usage
        with patch('ai_providers.active_info', return_value=AI_ON), patch('ai_providers.chat', side_effect=fake_chat):
            out = pm.suggest(self.store, [ev], '测评通知', today=TODAY)
        g = out['groups'][0]
        self.assertEqual((g['job'], g['source'], g['confidence'], g['proposed_status']), ('J0013', 'ai', '高', '等待笔试'))
        self.assertNotIn('人工备注', seen['prompt']); self.assertIn('J0013', seen['prompt'])
        bad = lambda m, **kw: (json.dumps({'groups': [{'分组': 'g0', '岗位ID': 'J9999', '建议状态': '面试成功'}]}), usage)
        with patch('ai_providers.active_info', return_value=AI_ON), patch('ai_providers.chat', side_effect=bad):
            out = pm.suggest(self.store, [ev], '测评通知', today=TODAY)
        g = out['groups'][0]
        self.assertEqual(g['job'], ''); self.assertEqual(g['proposed_status'], '等待笔试')  # 不合法的状态不用，退回规则
        self.assertTrue(any('J9999' in w for w in out['warnings']))

        def boom(m, **kw):
            raise pm.ai_providers.AIError('连不上')
        with patch('ai_providers.active_info', return_value=AI_ON), patch('ai_providers.chat', side_effect=boom):
            out = pm.suggest(self.store, [self.ev], '', today=TODAY)
        self.assertTrue(any('AI 匹配没有成功' in w for w in out['warnings'])); self.assertEqual(out['groups'][0]['job'], 'J0011')

    def test_apply(self):
        base = self.store.get('J0011')[db.STAMP_TRACK]
        note = '2026-11-28 笔面试识别：面试 2026-12-05 14:00 线下'
        res = pm.apply(self.store, [{'id': 'J0011', 'base_ts': base, 'status': '等待面试', 'key_date': '2026-12-05',
                                     'note': note, 'position': '数据分析与规划岗'}], today=TODAY)['results'][0]
        self.assertTrue(res['ok']); r = self.store.get('J0011')
        self.assertEqual((r['投递状态'], r['关键日期'], r['投递岗位'], r['更新人']), ('等待面试', '2026-12-05', '数据分析与规划岗', '笔面试识别'))
        self.assertTrue(r['投递日期'])  # 进入投递后的状态会自动补投递日期
        again = pm.apply(self.store, [{'id': 'J0011', 'status': '等待面试', 'note': note}], today=TODAY)['results'][0]
        self.assertEqual(again['message'], '没有需要改的地方')  # 备注不重复追加
        stale = pm.apply(self.store, [{'id': 'J0011', 'base_ts': base, 'status': '面试完'}], today=TODAY)['results'][0]
        self.assertFalse(stale['ok']); self.assertTrue(stale['conflict'])  # 匹配之后别处改过：拦下
        res = pm.apply(self.store, [{'id': 'J0012', 'status': '等待面试'}], today=TODAY)['results'][0]
        self.assertTrue(res['ok']); self.assertIn('恢复', res['message']); self.assertFalse(self.store.get('J0012')['_archived'])
        res = pm.apply(self.store, [{'create': {'单位名称': '示例国际', '可投递岗位': '数据分析专员'}, 'status': '等待笔试'}], today=TODAY)['results'][0]
        new = self.store.get(res['id'])
        self.assertEqual((new['单位名称'], new['投递状态'], new['更新日期']), ('示例国际', '等待笔试', '2026-11-28'))
        with self.assertRaises(ValueError):
            pm.apply(self.store, [{'id': 'J0011', 'status': '面试成功'}])
        with self.assertRaises(ValueError):
            pm.apply(self.store, [{'id': 'J0011', 'key_date': '12月5日'}])


class Eml(unittest.TestCase):
    def test_eml_to_text(self):
        raw = ('From: =?UTF-8?B?56S65L6L5Zu96ZmF?= <hire@mail.example.com>\r\nTo: a@example.com\r\nSubject: =?UTF-8?B?56S65L6L5Zu96ZmF56yU6K+V6YCa55+l?=\r\n'
               'Date: Fri, 20 Nov 2026 09:39:59 +0800\r\nMIME-Version: 1.0\r\nContent-Type: multipart/alternative; boundary="b"\r\n\r\n'
               '--b\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n如果你邮件客户端不支持HTML格式，请切换\r\n'
               '--b\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<p>笔试链接有效时间：2026-11-20 18:00--2026-11-22 18:00</p><script>x</script>\r\n--b--\r\n').encode('utf-8')
        out = exam_events.eml_to_text(raw)
        self.assertEqual((out['subject'], out['date']), ('示例国际笔试通知', '2026-11-20 09:39'))
        self.assertIn('2026-11-22 18:00', out['text']); self.assertNotIn('<p>', out['text'])
        with self.assertRaises(ValueError):
            exam_events.eml_to_text(b'just some text')


class Server(Base):
    def test_routes(self):
        import server
        self.seed([rec('J0001', 更新日期='2026-07-01'), rec('J0002', 更新日期='2026-11-20', 投递状态='已填完')])
        old = server.STORE; server.STORE = self.store; self.addCleanup(setattr, server, 'STORE', old)
        call = lambda path, body: server.Handler.__new__(server.Handler)._tool(path, body)
        plan = call('/api/archive/plan', {'before': '2026-08-01', 'salary': 10000, 'rules': ['old']})
        self.assertEqual([i['id'] for i in plan['items']], ['J0001'])
        out = call('/api/archive/apply', {'items': [{'id': 'J0001', 'reason': plan['items'][0]['reason']}], 'who': '我'})
        self.assertEqual(out['done'], ['J0001'])
        self.assertEqual(call('/api/archive/restore', {'ids': ['J0001']})['done'], ['J0001'])
        for path, body in (('/api/archive/plan', {'before': '8月1日'}), ('/api/archive/plan', {'salary': 'abc'}), ('/api/archive/plan', {'rules': ['x']}),
                           ('/api/archive/apply', {'items': []}), ('/api/archive/apply', {'items': [{'id': '../x'}]})):
            with self.assertRaises(ValueError):
                call(path, body)
        with patch('ai_providers.active_info', return_value=NO_AI):
            sug = call('/api/exam/progress-suggest', {'events': [{'单位': '单位J0002', '类型': '笔试', '日期': '2026-12-05'}], 'text': '', 'use_ai': False})
        self.assertEqual(sug['groups'][0]['job'], 'J0002')
        res = call('/api/exam/progress-apply', {'items': [{'id': 'J0002', 'status': '等待笔试'}]})
        self.assertTrue(res['results'][0]['ok']); self.assertEqual(self.store.get('J0002')['更新人'], '笔面试识别')


if __name__ == '__main__':
    unittest.main()
