# -*- coding: utf-8 -*-
"""筛选：岗位库的“进表日期”、清退新规则（发布已久 / 方向不对口 / AI 匹配度低）、
AI找工作的批次、过期自动归档、截止待核对。不联网、不调模型，表格和日志都在临时目录。"""
import datetime
import os
import shutil
import tempfile
import unittest

import cleanup_rules
import db
import job_finder as jf

TODAY = datetime.date(2026, 12, 21)


def rec(jid, **kw):
    r = db.blank_record()
    r[db.ID_FIELD] = jid
    r.update(kw)
    return r


class FirstSeen(unittest.TestCase):
    def test_earliest_data_entry_wins(self):
        recs = [rec('J0001'), rec('J0002')]
        ts1 = int(datetime.datetime(2026, 12, 1, 10).timestamp() * 1000)
        ts2 = int(datetime.datetime(2026, 12, 20, 10).timestamp() * 1000)
        entries = [{'kind': 'data', 'id': 'J0001', 'ts': ts2, 'who': '截图导入'},
                   {'kind': 'data', 'id': 'J0001', 'ts': ts1, 'who': 'AI找工作'},
                   {'kind': 'track', 'id': 'J0002', 'ts': ts1, 'who': 'x'}]
        db.mark_first_seen(recs, entries)
        self.assertEqual(recs[0]['_imported'], '2026-12-01')
        self.assertEqual(recs[0]['_imported_by'], 'AI找工作')
        self.assertEqual(recs[1]['_imported'], '')          # 只有投递跟踪、没有 data 条目：不知道哪天进的表

    def test_store_snapshot_carries_imported(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        s = db.Store(tmp)
        db.write_xlsx(s.path, [], [], s.cfg)
        s.upsert_data([{'单位名称': '甲公司', '可投递岗位': '产品岗', '投递网址': 'https://a.example/1'}], who='测试')
        snap = s.snapshot()
        self.assertEqual(len(snap['records']), 1)
        self.assertEqual(snap['records'][0]['_imported'], datetime.date.today().isoformat())
        self.assertEqual(snap['records'][0]['_imported_by'], '测试')


class NewCleanupRules(unittest.TestCase):
    def plan(self, recs, **kw):
        return cleanup_rules.plan(recs, TODAY, rules=('stale', 'offdir', 'lowmatch'), keep_dirs=('法务',), **kw)

    def test_stale_skips_fresh_imports_and_explicit_dates(self):
        recs = [rec('J1', 更新日期='2026-10-01', 投递截止时间='尽快投递', 单位名称='旧', _imported='2026-10-02'),
                rec('J2', 更新日期='2026-10-01', 投递截止时间='尽快投递', 单位名称='今天才导入', _imported='2026-12-20'),
                rec('J3', 更新日期='2026-10-01', 投递截止时间='2027-01-10', 单位名称='写了日期', _imported='2026-10-02'),
                rec('J4', 更新日期='2026-12-01', 投递截止时间='', 单位名称='不到60天', _imported='2026-12-01'),
                rec('J5', 更新日期='2026-10-01', 投递截止时间='', 单位名称='投过了', 投递状态='已填完', _imported='2026-10-02')]
        items, summ = self.plan(recs)
        self.assertEqual([it['id'] for it in items], ['J1'])
        self.assertIn('尽快投递', items[0]['reason'])
        self.assertEqual(summ['by_rule']['stale'], 1)

    def test_offdir_keeps_chosen_and_generic_positions(self):
        recs = [rec('J1', 岗位方向='产品运营', 可投递岗位='产品经理'),
                rec('J2', 岗位方向='其他', 可投递岗位='产品类'),
                rec('J3', 岗位方向='其他', 可投递岗位='详见公告'),
                rec('J4', 岗位方向='金融业务、法务', 可投递岗位='投资助理'),
                rec('J5', 岗位方向='其他', 可投递岗位='综合管理岗')]
        items, _ = self.plan(recs)
        self.assertEqual([it['id'] for it in items], ['J1'])

    def test_lowmatch_needs_a_score(self):
        recs = [rec('J1', AI标签='央国企·北京；匹配35'), rec('J2', AI标签='央国企；匹配72'), rec('J3', AI标签=''),
                rec('J4', AI标签='匹配20', 意向='两星')]
        items, _ = self.plan(recs)
        self.assertEqual([it['id'] for it in items], ['J1'])

    def test_old_rule_spares_fresh_imports(self):
        recs = [rec('J1', 更新日期='2026-08-01', _imported='2026-12-19'), rec('J2', 更新日期='2026-08-01', _imported='2026-08-02')]
        items, _ = cleanup_rules.plan(recs, TODAY, rules=('old',))
        self.assertEqual([it['id'] for it in items], ['J2'])

    def test_missing_update_date_uses_import_date(self):
        recs = [rec('J1', 更新日期='2026-12-10'), rec('J2', 更新日期='', _imported='2026-12-18')]
        items, _ = cleanup_rules.plan(recs, TODAY, rules=('old',))
        self.assertEqual(items, [])  # 以前会沿用上一行的日期；现在用进表日期，不会被误判成“发布较早”


class FinderLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.db = jf.FinderDB(self.tmp)

    def add(self, iid, **kw):
        f = {'status': 'new', 'found': '2026-12-20', 'run': 'r1', 'company': iid, 'keys': ['u:' + iid], 'deadline': '', 'publish': '2026-12-15'}
        f.update(kw)
        self.db.append([{'k': 'item', 'id': iid, 'ts': self.db.ts(), 'f': f}])

    def test_deadline_state(self):
        ds = lambda **kw: jf.deadline_state(kw, TODAY)[0]
        self.assertEqual(ds(deadline='2026-12-20'), 'passed')
        self.assertEqual(ds(deadline='2026-12-25'), 'soon')
        self.assertEqual(ds(deadline='2027-01-30'), 'ok')
        self.assertEqual(ds(deadline='尽快投递', publish='2026-12-10'), 'asap')
        self.assertEqual(ds(deadline='尽快投递', publish='2026-10-01'), 'check')   # 发布早、只写尽快投递：不当成无期限
        self.assertEqual(ds(deadline='', publish='2026-12-19'), 'check')

    def test_auto_archive_and_restore_resets_clock(self):
        self.add('A', found='2026-12-01')                       # 放了 20 天
        self.add('B', found='2026-12-19')                       # 新的
        self.add('C', found='2026-12-19', deadline='2026-12-18')  # 已过截止
        self.add('D', found='2026-11-01', status='imported')    # 不是待筛选，不动
        n = jf.auto_archive(self.db, TODAY, 10)
        self.assertEqual(n, 2)
        items = self.db.state()['items']
        self.assertEqual(items['A']['status'], 'stale')
        self.assertIn('没处理', items['A']['drop'])
        self.assertEqual(items['C']['status'], 'stale')
        self.assertEqual(items['B']['status'], 'new')
        self.assertEqual(items['D']['status'], 'imported')
        jf.set_status(self.db, ['A'], 'new')
        self.assertEqual(self.db.state()['items']['A']['kept'], datetime.date.today().isoformat())
        self.assertEqual(jf.auto_archive(self.db, datetime.date.today(), 10), 0)   # 改回来之后重新计时

    def test_list_items_batches(self):
        self.add('A', found='2026-12-21', run='r3')
        self.add('B', found='2026-12-14', run='r1')
        self.add('C', found='2026-12-14', run='r2', status='dismissed')
        self.db.append([{'k': 'step', 'ts': 1000, 'run': 'r1', 'type': 'search'}, {'k': 'step', 'ts': 2000, 'run': 'r2', 'type': 'search'}])
        focus = jf.pick_focus(jf.load_settings(self.tmp))
        out = jf.list_items(self.db, focus, TODAY, {'review_days': 10})
        labels = [(b['key'], b['label'], b['new']) for b in out['batches']]
        self.assertEqual(labels, [('r3', '12/21（今天）', 1), ('r2', '12/14 第2批', 0), ('r1', '12/14 第1批', 1)])
        self.assertEqual(out['review_days'], 10)
        a = next(v for v in out['items'] if v['id'] == 'A')
        self.assertTrue(a['fresh'])
        self.assertEqual(a['archive_in'], 10)
        self.assertEqual(a['dl_state'], 'check')
        self.assertEqual(out['items'][0]['id'], 'A')   # 新找到的在前

    def test_draft_flags_unknown_deadline(self):
        self.add('A', publish='2026-10-01', deadline='尽快投递', company='甲', position='产品')
        rows = jf.draft_rows(self.db, ['A'], TODAY)['rows']
        self.assertTrue(any('截止时间没读到' in x for x in rows[0]['_issues']))

    def test_review_days_setting(self):
        out = jf.save_settings({'review_days': 200}, self.tmp)
        self.assertEqual(out['review_days'], 90)          # 超出范围按上限
        out = jf.save_settings({'review_days': 20}, self.tmp)
        self.assertEqual(out['review_days'], 20)


if __name__ == '__main__':
    unittest.main()
