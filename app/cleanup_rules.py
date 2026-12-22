# -*- coding: utf-8 -*-
"""按规则找出可以清退的岗位。只给建议：用户在“岗位库 → 按规则整理”里勾选确认后，
才由 db.Store.set_archived 清退（移到“已清退”表，随时可恢复，不删数据）。

六条规则，默认只开“已截止”和“发布已久”。薪资门槛和“要留的方向”因人而异，没有默认值，用户填了才起作用：
1. old      发布较早：更新日期早于指定日期（默认：三个月前那个月的 1 号）。
            有投递记录的一律保留；只标了“不考虑”或“已放弃”的一并清退。
2. lowpay   薪资偏低：没有任何操作，且“薪资预估”里的数字折算成月薪后，中位数低于用户填的值。
            年薪按 ÷12 折算（含年终奖，所以只会高估月薪、偏向保留）；同一格里有几种口径时取最高的；
            没披露薪资的不清退；AI 给的“估算：……”只供参考，同样不作为清退依据。
3. expired  已截止：没有任何操作，且截止时间是写明的日期、并且已经过去。“尽快投递”和看不出日期的不算；
            没写年份、推出来的日期比更新日期还早一周以上的，按下一年算（跨年的截止时间）。
4. stale    发布已久：没有任何操作，截止时间不是写明的日期，且发布（更新日期）超过 stale_days 天（默认 60）。
            刚导入的不算：进表不到 fresh_days 天（默认 7）的照样保留，因为用户还没看过它。
5. offdir   方向不对口：没有任何操作，岗位方向（classify 自动算的）和用户勾选要留的方向一个都不沾，
            并且岗位名写得很具体（“详见公告”“管培生”这类看不出方向的不算，里面可能有对口岗位）。
6. lowmatch AI 匹配度低：没有任何操作，AI 标签里的“匹配NN”低于 min_match（默认 50）。没评估过的不算。

“没有任何操作”：意向、投递状态、投递岗位、投递日期、关键日期、人工备注全空，并且日志里没有这条的投递跟踪记录。
"""
import datetime
import re

import classify
import db

RULES = ('old', 'lowpay', 'expired', 'stale', 'offdir', 'lowmatch')
RULE_LABEL = {'old': '发布较早', 'lowpay': '薪资偏低', 'expired': '已截止', 'stale': '发布已久', 'offdir': '方向不对口', 'lowmatch': 'AI匹配度低'}
DEFAULT_RULES = ('expired', 'stale')
GENERIC_POS = re.compile(r'^\s*(详见|见)?(公告|附件|简章|原文|岗位表|官网)|^\s*(若干|多个|各类|全部)?岗位\s*$|^\s*$|管培|管理培训|培训生|储备|若干|综合')

_NUM = r'(\d+(?:\.\d+)?)'
_DASH = r'\s*(?:-|–|—|~|～|至|到)\s*'


def _f(s):
    return float(str(s).replace(',', ''))


def salary_figures(text):
    """从“薪资预估”里找出所有薪资口径，统一成月薪（元）的区间：[(低, 高, 原文片段)]。"""
    t = str(text or '').replace('，', ',')
    out, used = [], []

    def add(lo, hi, m):
        for a, b in used:
            if not (m.end() <= a or m.start() >= b):
                return
        used.append((m.start(), m.end()))
        out.append((lo, hi, m.group(0)))

    # 区间，单位“万”（默认年薪；紧跟“/月”的按月薪）：约18–25万/年、9W–11W、1.2–1.5万/月
    for m in re.finditer(_NUM + r'\s*[万Ww]?' + _DASH + _NUM + r'\s*[万Ww]\s*(?:元)?\s*(?:/|每)?\s*(?:年|总包|\+)?', t):
        per_month = t[m.end():m.end() + 1] == '月'
        k = 1e4 if per_month else 1e4 / 12
        add(_f(m.group(1)) * k, _f(m.group(2)) * k, m)
    # 区间，单位 K / 千（月薪）：13K–16K×12薪、8-10K/月
    for m in re.finditer(_NUM + r'\s*[Kk千]?' + _DASH + _NUM + r'\s*[Kk千](?!\s*薪)', t):
        add(_f(m.group(1)) * 1e3, _f(m.group(2)) * 1e3, m)
    # 区间，单位元/月：6000–12000元/月
    for m in re.finditer(r'(\d[\d,]{2,})' + _DASH + r'(\d[\d,]{2,})\s*元\s*/?\s*(?:每)?月', t):
        add(_f(m.group(1)), _f(m.group(2)), m)
    # 混合：8千-1.1万/月
    for m in re.finditer(_NUM + r'\s*千' + _DASH + _NUM + r'\s*万\s*/?\s*月', t):
        add(_f(m.group(1)) * 1e3, _f(m.group(2)) * 1e4, m)
    # 单值：年薪15万、20万/年、10K/月
    for m in re.finditer(r'年薪\s*' + _NUM + r'\s*万', t):
        add(_f(m.group(1)) * 1e4 / 12, _f(m.group(1)) * 1e4 / 12, m)
    for m in re.finditer(r'(?<![\d.\-–~])' + _NUM + r'\s*万\s*(?:元)?\s*/\s*年', t):
        add(_f(m.group(1)) * 1e4 / 12, _f(m.group(1)) * 1e4 / 12, m)
    for m in re.finditer(r'(?<![\d.\-–~])' + _NUM + r'\s*[Kk千]\s*/\s*月', t):
        add(_f(m.group(1)) * 1e3, _f(m.group(1)) * 1e3, m)
    return out


def is_estimate(text):
    """AI 在薪资没披露时给的估算（以“估算”开头，或带【估算】标记）。"""
    t = str(text or '').strip()
    return t.startswith('估算') or '【估算】' in t


def monthly_mid(text):
    """月薪中位数（元）。几种口径取最高的那个；找不到数字、或只是 AI 估算时返回 None（= 不知道，不清退）。"""
    if is_estimate(text):
        return None
    figs = salary_figures(text)
    if not figs:
        return None
    return max((lo + hi) / 2.0 for lo, hi, _ in figs)


def deadline(text, update_iso=''):
    """明确的截止日期 → (date, 'explicit'/'inferred'/'rolled')；不是明确日期 → (None, '')。"""
    kind, iso = classify.parse_deadline(text, update_iso)
    if kind != 'date' or not iso:
        return None, ''
    d = datetime.date.fromisoformat(iso)
    if re.search(r'\d{4}\s*[年./-]', str(text or '')):
        return d, 'explicit'
    if update_iso[:10] and re.match(r'^\d{4}-\d{2}-\d{2}$', update_iso[:10]):
        u = datetime.date.fromisoformat(update_iso[:10])
        if d < u - datetime.timedelta(days=7):
            try:
                return d.replace(year=d.year + 1), 'rolled'
            except ValueError:
                return d + datetime.timedelta(days=365), 'rolled'
    return d, 'inferred'


def default_before(today=None):
    today = today or datetime.date.today()
    y, m = today.year, today.month - 3
    if m <= 0:
        y, m = y - 1, m + 12
    return datetime.date(y, m, 1)


def has_ops(rec, track_ids=()):
    return any(str(rec.get(k) or '').strip() for k in db.TRACK_FIELDS) or rec.get(db.ID_FIELD) in track_ids


def _rejected_only(rec):
    """有操作，但只是表示不要了：意向“不考虑”且没投，或状态“已放弃”。"""
    st = str(rec.get('投递状态') or '').strip()
    return st == '已放弃' or (rec.get('意向') == '不考虑' and st in ('', '未投递'))


def ai_match(rec):
    """AI 标签里的匹配度（AI找工作 / AI 评估写的“匹配72”），没有就 None。"""
    m = re.search(r'匹配\s*(\d{1,3})', str(rec.get('AI标签') or ''))
    return int(m.group(1)) if m else None


def off_direction(rec, keep_dirs):
    dirs = [x for x in re.split(r'[、,，\s]+', str(rec.get('岗位方向') or '')) if x]
    if not keep_dirs or not dirs or dirs == ['其他'] or any(d in keep_dirs for d in dirs):
        return False
    pos = str(rec.get('可投递岗位') or '')
    return not GENERIC_POS.search(pos)


def plan(records, today=None, before=None, salary=None, rules=DEFAULT_RULES, track_ids=(), keep_dirs=(),
         stale_days=60, fresh_days=7, min_match=50):
    """records：Store.load() 的结果（已清退的会跳过）。返回 (items, summary)。"""
    today = today or datetime.date.today()
    before = before or default_before(today)
    rules = [r for r in (rules or DEFAULT_RULES) if r in RULES]
    track_ids = set(track_ids or ())
    keep_dirs = tuple(keep_dirs or ())
    stale_before = (today - datetime.timedelta(days=stale_days)).isoformat()
    fresh_since = (today - datetime.timedelta(days=fresh_days)).isoformat()
    items, counts = [], {r: 0 for r in RULES}
    last = ''
    active = 0
    for rec in records:  # load() 已按更新日期从新到旧排好；空的更新日期沿用上一行（和网页排序一致）
        upd = rec.get('更新日期') or ''
        ok_date = bool(re.match(r'^\d{4}-\d{2}-\d{2}$', upd))
        if ok_date:
            last = upd
        # 没写更新日期的：先用第一次进表的日期，再不行才沿用上一行
        eff = upd if ok_date else (rec.get('_imported') or last)
        if db.is_archived(rec):
            continue
        active += 1
        ops = has_ops(rec, track_ids)
        hit, why = [], []
        fresh = bool(rec.get('_imported')) and rec['_imported'] >= fresh_since and not ops
        if 'old' in rules and eff and eff < before.isoformat() and (not ops or _rejected_only(rec)) and not fresh:
            hit.append('old')
            mark = ''
            if ops:
                mark = '，已标“%s”' % ('不考虑' if rec.get('意向') == '不考虑' else rec.get('投递状态'))
            why.append('发布较早（%s%s%s）' % (eff, '' if ok_date else ('，按进表日期' if eff == rec.get('_imported') else '，按上一行推算'), mark))
        if 'lowpay' in rules and salary and not ops:
            mid = monthly_mid(rec.get('薪资预估'))
            if mid is not None and mid < salary:
                hit.append('lowpay')
                why.append('未操作·薪资预估折合约 %.1f 千/月' % (mid / 1000.0))
        if 'expired' in rules and not ops:
            d, how = deadline(rec.get('投递截止时间'), eff)
            if d is not None and d < today:
                hit.append('expired')
                why.append('未操作·%s 已截止' % d.isoformat())
        if 'stale' in rules and not ops and 'old' not in hit and eff and eff < stale_before:
            kind, _ = classify.parse_deadline(rec.get('投递截止时间'), eff)
            if kind != 'date' and not fresh:
                hit.append('stale')
                why.append('未操作·发布于 %s（%d 天前），截止时间%s' % (
                    eff, (today - datetime.date.fromisoformat(eff)).days, '只写了“尽快投递”' if kind == 'asap' else '没写'))
        if 'offdir' in rules and not ops and off_direction(rec, keep_dirs):
            hit.append('offdir')
            why.append('未操作·方向“%s”不对口' % rec.get('岗位方向'))
        if 'lowmatch' in rules and not ops:
            sc = ai_match(rec)
            if sc is not None and sc < min_match:
                hit.append('lowmatch')
                why.append('未操作·AI 匹配度 %d' % sc)
        if not hit:
            continue
        for h in hit:
            counts[h] += 1
        items.append({'id': rec.get(db.ID_FIELD), 'rules': hit, 'reason': '；'.join(why),
                      '单位名称': rec.get('单位名称', ''), '可投递岗位': rec.get('可投递岗位', ''), '工作地点': rec.get('工作地点', ''),
                      '更新日期': rec.get('更新日期', ''), '投递截止时间': rec.get('投递截止时间', ''), '薪资预估': rec.get('薪资预估', ''),
                      '意向': rec.get('意向', ''), '投递状态': rec.get('投递状态', ''), '导入': rec.get('_imported', '')})
    summary = {'total_active': active, 'count': len(items), 'by_rule': counts, 'before': before.isoformat(),
               'salary': salary, 'today': today.isoformat(), 'rules': rules,
               'stale_days': stale_days, 'fresh_days': fresh_days, 'min_match': min_match, 'keep_dirs': list(keep_dirs),
               'remaining_todo': sum(1 for r in records if not db.is_archived(r) and not has_ops(r, track_ids)) - sum(1 for it in items if not it['投递状态'] and not it['意向'])}
    return items, summary


def track_ids_of(store):
    return set(e['id'] for e in store.log.entries() if e.get('kind') == 'track')
