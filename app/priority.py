# -*- coding: utf-8 -*-
"""星标（想不想投）+ 闪电（紧不紧迫）+ 综合排序。岗位库和“机械化投递”窗口都用这里算出来的结果，页面不自己算。

- 星标存在“意向”列：三星 / 两星 / 一星。
- 闪电默认按截止时间自动判断，不写表：
    7 天内截止（含今天）→ 3 个实心；8–30 天 → 2 个；30 天以后 → 1 个；
    截止时间不明（“尽快投递”“未披露”……）→ 2 个空心（虚），表示还没核对；已过截止 → 没有闪电。
  用户核对出日期（/api/library/set-deadline）后自动变成实心的正式等级；也可以手动指定（“紧迫程度”列：三闪 / 两闪 / 一闪），手动的优先。
- 综合分 = 星数 + 闪电数，空心闪电按 1.5 算。同分时更紧迫的在前，再看截止远近，再看星数。
只做计算，不读写文件。
"""
import datetime

import classify

STARS = {'三星': 3, '两星': 2, '一星': 1}
MANUAL = {'三闪': 3, '两闪': 2, '一闪': 1}
SOON_DAYS, MID_DAYS = 7, 30
HOLLOW = 1.5


def star(rec):
    return STARS.get(rec.get('意向') or '', 0)


def urgency(rec, today=None):
    """返回 {n, solid, manual, days, why}。n=0 表示已过截止。"""
    today = today or datetime.date.today()
    kind, iso = classify.parse_deadline(rec.get('投递截止时间'), rec.get('更新日期') or '')
    days = (datetime.date.fromisoformat(iso) - today).days if kind == 'date' and iso else None
    m = MANUAL.get(rec.get('紧迫程度') or '')
    if m:
        return {'n': m, 'solid': True, 'manual': True, 'days': days, 'why': '手动指定'}
    if days is None:
        return {'n': 2, 'solid': False, 'manual': False, 'days': None, 'why': '截止时间不明，待核对'}
    if days < 0:
        return {'n': 0, 'solid': True, 'manual': False, 'days': days, 'why': '已过截止'}
    n = 3 if days <= SOON_DAYS else 2 if days <= MID_DAYS else 1
    return {'n': n, 'solid': True, 'manual': False, 'days': days, 'why': '今天截止' if days == 0 else '还剩 %d 天' % days}


def score(s, u):
    return s + (u['n'] if u['solid'] else HOLLOW)


def decorate(rec, today=None):
    u = urgency(rec, today)
    rec['_star'], rec['_urg'], rec['_score'] = star(rec), u, score(star(rec), u)
    return rec


def sort_key(rec):
    """用于 sorted()：越小越靠前。rec 要先 decorate。"""
    u = rec['_urg']
    return (-rec['_score'], -(u['n'] if u['solid'] else HOLLOW), u['days'] if u['days'] is not None else 9999, -rec['_star'], rec.get('岗位ID') or '')
