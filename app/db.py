# -*- coding: utf-8 -*-
"""投递台 · 数据层

设计要点（改代码前请先读）：
1. data/jobs.xlsx 是数据库本体，可以直接用 Excel / WPS 打开看。第一次启动时自动建一张空表。
2. data/change_log/ 下是改动日志（.jsonl，一行一次改动，记的是整行快照）。
3. 每次读表，都会把日志里“比表格更新”的改动重新合并进表格：
   - 投递跟踪字段按「更新戳」比较，
   - 原始信息 / AI 字段按「数据戳」比较，最新的一条说了算。
   所以表格被旧版本覆盖、或保存到一半断电，下次打开时会自动补回来。
4. 写表格先写临时文件再整体替换；表格被 Excel/WPS 占用而写失败时，改动已经进了日志，不会丢，
   关掉 Excel 后下次保存/刷新会自动写回。
5. “清退”不删行：被清退的岗位移到同一工作簿的“已清退”表，状态记在日志的 archive 条目里
   （按「清退戳」比较，最新的一条说了算）。load() 返回的记录里仍包含它们（带 _archived 标记），
   所以岗位ID 不会被重复分配、导入去重照常工作；只有网页列表和统计（snapshot）把它们分开。

只依赖 openpyxl（vendor/ 目录里自带一份）。兼容 Python 3.8+。
"""
import os
import sys
import re
import json
import time
import glob
import shutil
import random
import datetime
import threading

import paths

if os.path.isdir(paths.VENDOR) and paths.VENDOR not in sys.path:
    sys.path.insert(0, paths.VENDOR)

import openpyxl  # noqa: E402
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side  # noqa: E402
from openpyxl.worksheet.datavalidation import DataValidation  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

import classify  # noqa: E402
import priority  # noqa: E402

# ============================================================ 列定义
SHEET_TITLE = '岗位表'
HELP_SHEET_TITLE = '说明'

ID_FIELD = '岗位ID'
SRC_FIELDS = ['更新日期', '单位性质', '单位名称', '可投递岗位', '工作地点', '投递截止时间', '投递网址', '备注']
AUTO_FIELDS = ['岗位类别', '行业', '岗位方向']
TRACK_FIELDS = ['意向', '投递状态', '投递岗位', '投递日期', '关键日期', '人工备注', '紧迫程度']  # 意向 = 星标；紧迫程度 = 人工指定的闪电（空 = 按截止时间自动，见 priority.py）
TRACK_META = ['最后更新', '更新人']
AI_FIELDS = ['AI标签', 'AI岗位解读', '任职要求', '薪资预估', '链接状态', 'AI解读时间']
STAMP_TRACK = '更新戳'
STAMP_DATA = '数据戳'
SYS_FIELDS = [STAMP_TRACK, STAMP_DATA]

# 一行里“数据”部分（原表 + 自动分类 + AI），AI 刷新时整体写入
DATA_FIELDS = SRC_FIELDS + AUTO_FIELDS + AI_FIELDS

# 清退：只在“已清退”表里出现的几列
ARCHIVE_SHEET_TITLE = '已清退'
ARCHIVE_META = ['清退时间', '清退原因', '清退人']
STAMP_ARCHIVE = '清退戳'
_ARCHIVE_KEYS = {'清退时间': 'time', '清退原因': 'reason', '清退人': 'who'}
LOG_KINDS = ('track', 'data', 'archive')

COLUMNS = [ID_FIELD] + SRC_FIELDS + AUTO_FIELDS + TRACK_FIELDS + TRACK_META + AI_FIELDS + SYS_FIELDS
KNOWN = set(COLUMNS)

GROUPS = [  # (标题, 列, 表头底色)
    ('', [ID_FIELD], 'FFD9D9D9'),
    ('岗位信息（导入时写入）', SRC_FIELDS, 'FFF8CBAD'),
    ('自动分类', AUTO_FIELDS, 'FFBDD7EE'),
    ('投递跟踪（请在网页里填写，别直接改这里）', TRACK_FIELDS + TRACK_META, 'FFC6E0B4'),
    ('AI 岗位解读', AI_FIELDS, 'FFDDEBF7'),
    ('系统用，勿改', SYS_FIELDS, 'FFD9D9D9'),
]

WIDTHS = {
    ID_FIELD: 8, '更新日期': 11, '单位性质': 9, '单位名称': 18, '可投递岗位': 34, '工作地点': 14,
    '投递截止时间': 15, '投递网址': 30, '备注': 14, '岗位类别': 9, '行业': 13, '岗位方向': 14,
    '意向': 7, '投递状态': 10, '投递岗位': 16, '投递日期': 11, '关键日期': 11, '人工备注': 28, '紧迫程度': 9,
    '最后更新': 17, '更新人': 8, 'AI标签': 18, 'AI岗位解读': 42, '任职要求': 30, '薪资预估': 20,
    '链接状态': 10, 'AI解读时间': 17, STAMP_TRACK: 14, STAMP_DATA: 14,
}

DEFAULT_CONFIG = {
    'data_file': 'jobs.xlsx',
    'port': 8765,
    'statuses': ['未投递', '填写中', '已填完', '等待笔试', '笔试完', '等待面试', '面试完', '已拿Offer', '未通过', '已放弃'],
    'intents': ['三星', '两星', '一星', '不考虑'],
    # 进入这些状态时，如果“投递日期”还空着，就自动填今天
    'submitted_statuses': ['已填完', '等待笔试', '笔试完', '等待面试', '面试完', '已拿Offer', '未通过'],
    'backup_every_minutes': 10,
    'backup_keep': 30,
}

STATUS_FILL = {
    '填写中': 'FFFFF2CC', '已填完': 'FFDDEBF7', '等待笔试': 'FFDDEBF7', '笔试完': 'FFDDEBF7',
    '等待面试': 'FFDDEBF7', '面试完': 'FFDDEBF7', '已拿Offer': 'FFC6EFCE', '未通过': 'FFF2F2F2',
    '已放弃': 'FFF2F2F2',
}
INTENT_FILL = {'三星': 'FFFFD966', '两星': 'FFFFE699', '一星': 'FFFFF2CC', '不考虑': 'FFF2F2F2'}
URGENCY_VALUES = ['三闪', '两闪', '一闪']


class FileLocked(Exception):
    """表格被 Excel / WPS 占用（Windows 上常见），暂时写不进去。"""


class DataFileError(Exception):
    """表格打不开（可能正被别的软件占用、或文件损坏）。"""


# ============================================================ 工具函数
def now_ms():
    return int(time.time() * 1000)


def local_time_str(ms=None):
    t = (ms / 1000.0) if ms else time.time()
    return datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M:%S')


def load_config(app_dir=paths.ROOT):
    cfg = dict(DEFAULT_CONFIG)
    path = os.path.join(app_dir, 'config.json')
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8-sig') as f:
                user = json.load(f)
            if isinstance(user, dict):
                cfg.update({k: v for k, v in user.items() if not k.startswith('_')})
        except Exception as e:  # 配置写坏了也要能启动
            print('[警告] config.json 读取失败，使用默认配置：%s' % e)
    return cfg


def _to_str(v):
    if v is None:
        return ''
    if isinstance(v, bool):
        return '是' if v else ''
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.strftime('%Y-%m-%d')
    return str(v).strip()


def _to_date_iso(v):
    """更新日期/投递日期等：兼容 Excel 日期、Excel 序列号（46282）、文本。"""
    if v is None or v == '':
        return ''
    if isinstance(v, datetime.datetime):
        return v.date().isoformat()
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, (int, float)) and 20000 < v < 80000:
        return (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(v))).isoformat()
    s = str(v).strip()
    m = re.match(r'^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})', s)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return s
    return s


def _to_int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


DATE_FIELDS = {'更新日期', '投递日期', '关键日期'}


def _manual_id():
    n = now_ms()
    digits = '0123456789abcdefghijklmnopqrstuvwxyz'
    out = ''
    while n:
        n, r = divmod(n, 36)
        out = digits[r] + out
    return 'M' + out[-7:] + random.choice(digits) + random.choice(digits)


def blank_record():
    rec = {k: '' for k in COLUMNS}
    rec[STAMP_TRACK] = 0
    rec[STAMP_DATA] = 0
    rec['_extra'] = {}
    rec['_archived'] = False
    rec['_archive'] = {'ts': 0, 'time': '', 'reason': '', 'who': ''}
    return rec


def is_archived(rec):
    return bool(rec and rec.get('_archived'))


def auto_classify(rec, overwrite=False):
    """按规则补“自动分类”三列；已有内容（比如 AI 改过）时默认不覆盖。"""
    if overwrite or not rec.get('岗位类别'):
        rec['岗位类别'] = classify.job_category(rec.get('可投递岗位'), rec.get('备注'))
    if overwrite or not rec.get('行业'):
        rec['行业'] = classify.industry(rec.get('单位名称'), rec.get('单位性质'))
    if overwrite or not rec.get('岗位方向'):
        rec['岗位方向'] = '、'.join(classify.directions(rec.get('可投递岗位'), ''))
    return rec


# ============================================================ 读表格
def read_xlsx(path):
    """读取表格 → (records, extra_headers)。自己准备的表只要有“单位名称”这一列也能读：缺的列当空，多的列原样保留。
    有“已清退”表时，那里的行也一并返回（_archived=True）。"""
    try:
        wb = openpyxl.load_workbook(path)
    except FileNotFoundError:
        raise
    except PermissionError as e:
        raise FileLocked(str(e))
    except Exception as e:
        raise DataFileError('%s：%s' % (os.path.basename(path), e))
    ws = wb[SHEET_TITLE] if SHEET_TITLE in wb.sheetnames else wb.worksheets[0]
    records, headers = _read_sheet(ws)
    extra_headers = [h for h in headers if h and h not in KNOWN]
    if ARCHIVE_SHEET_TITLE in wb.sheetnames and wb[ARCHIVE_SHEET_TITLE] is not ws:
        archived, _ = _read_sheet(wb[ARCHIVE_SHEET_TITLE], archive=True)
        records = _merge_archived(records, archived)
    wb.close()
    return records, extra_headers


def _read_sheet(ws, archive=False):
    header_row = None
    for r in range(1, 7):
        vals = [_to_str(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)]
        if '单位名称' in vals:
            header_row = r
            break
    if header_row is None:
        if archive:  # “已清退”表被清空或改坏：当作没有，主表不受影响
            return [], []
        raise DataFileError('没找到表头（需要有“单位名称”这一列）')

    headers = []
    for c in range(1, ws.max_column + 1):
        headers.append(_to_str(ws.cell(header_row, c).value))

    # 合并单元格：把左上角的值填到整块
    fill = {}
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= header_row:
            continue
        v = ws.cell(rng.min_row, rng.min_col).value
        for rr in range(rng.min_row, rng.max_row + 1):
            for cc in range(rng.min_col, rng.max_col + 1):
                fill[(rr, cc)] = v

    records = []
    for r in range(header_row + 1, ws.max_row + 1):
        raw = {}
        empty = True
        for c, h in enumerate(headers, start=1):
            if not h:
                continue
            cell = ws.cell(r, c)
            v = fill.get((r, c), cell.value)
            if h == '投递网址':
                sv = _to_str(v)
                if cell.hyperlink is not None and cell.hyperlink.target and not sv.lower().startswith('http'):
                    # 显示文字不是网址、但单元格挂了超链接：用超链接
                    if not sv:
                        v = cell.hyperlink.target
            raw[h] = v
            if v not in (None, ''):
                empty = False
        if empty:
            continue
        rec = blank_record()
        for h, v in raw.items():
            if archive and h in _ARCHIVE_KEYS:
                rec['_archive'][_ARCHIVE_KEYS[h]] = _to_str(v)
            elif archive and h == STAMP_ARCHIVE:
                rec['_archive']['ts'] = _to_int(v)
            elif h in (STAMP_TRACK, STAMP_DATA):
                rec[h] = _to_int(v)
            elif h in DATE_FIELDS:
                rec[h] = _to_date_iso(v)
            elif h in KNOWN:
                rec[h] = _to_str(v)
            else:
                rec['_extra'][h] = _to_str(v)
        if not rec['单位名称'] and not rec['可投递岗位']:
            continue
        if archive:
            rec['_archived'] = True
        records.append(rec)
    return records, headers


def _merge_archived(records, archived):
    """把“已清退”表的行并进来。同一岗位ID 两张表里都有时合并成一条：
    数据字段、投递跟踪各按自己的戳取较新的一份，清退状态以“已清退”表为准（之后还会按日志再核对一次），
    并打上 _relocate 标记，让 load() 写回一次把表格整理干净。"""
    by_id = {}
    for r in records:
        if r.get(ID_FIELD):
            by_id[r[ID_FIELD]] = r
    out = list(records)
    for a in archived:
        jid = a.get(ID_FIELD)
        cur = by_id.get(jid) if jid else None
        if cur is None:
            out.append(a)
            if jid:
                by_id[jid] = a
            continue
        if _to_int(a.get(STAMP_DATA)) > _to_int(cur.get(STAMP_DATA)):
            for k in DATA_FIELDS:
                cur[k] = a.get(k, '')
            cur[STAMP_DATA] = a.get(STAMP_DATA)
        if _to_int(a.get(STAMP_TRACK)) > _to_int(cur.get(STAMP_TRACK)):
            for k in TRACK_FIELDS + TRACK_META:
                cur[k] = a.get(k, '')
            cur[STAMP_TRACK] = a.get(STAMP_TRACK)
        for k, v in (a.get('_extra') or {}).items():
            if v and not cur['_extra'].get(k):
                cur['_extra'][k] = v
        if _to_int(a['_archive'].get('ts')) >= _to_int((cur.get('_archive') or {}).get('ts')):
            cur['_archived'] = True
            cur['_archive'] = dict(a['_archive'])
        cur['_relocate'] = True
    return out


# ============================================================ 写表格
_thin = Side(style='thin', color='FFBFBFBF')
_BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
_FONT = Font(name='微软雅黑', size=10)
_FONT_B = Font(name='微软雅黑', size=10, bold=True)
_FONT_LINK = Font(name='微软雅黑', size=10, color='FF0563C1', underline='single')
_FONT_SYS = Font(name='微软雅黑', size=9, color='FF808080')
_WRAP = Alignment(wrap_text=True, vertical='center')
_CENTER = Alignment(wrap_text=True, vertical='center', horizontal='center')


def sort_records(records):
    """按更新日期从新到旧；同一天保持原来顺序。
    “更新日期”空着的行沿用上一行的日期参与排序，所以会留在原位置，不会被挤到表格最底下。"""
    keyed = []
    last = '9999-99-99'
    for i, r in enumerate(records):
        d = r.get('更新日期') or ''
        if d:
            last = d
        keyed.append((d or last, -i, r))
    keyed.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [t[2] for t in keyed]


def _build_sheet(ws, records, extra_headers, cfg):
    cols = COLUMNS[:-len(SYS_FIELDS)] + list(extra_headers) + SYS_FIELDS
    col_index = {h: i + 1 for i, h in enumerate(cols)}

    # 第 1 行：分组标题
    for title, fields, color in GROUPS:
        idx = [col_index[f] for f in fields if f in col_index]
        if not idx:
            continue
        c1, c2 = min(idx), max(idx)
        cell = ws.cell(1, c1, title)
        cell.font = _FONT_B
        cell.alignment = _CENTER
        for c in range(c1, c2 + 1):
            ws.cell(1, c).fill = PatternFill('solid', fgColor=color)
        if c2 > c1:
            ws.merge_cells(start_row=1, start_column=c1, end_row=1, end_column=c2)
    if extra_headers:
        c1 = col_index[extra_headers[0]]
        ws.cell(1, c1, '其他（手动加的列，会原样保留）').font = _FONT_B

    # 第 2 行：表头
    group_color = {}
    for _, fields, color in GROUPS:
        for f in fields:
            group_color[f] = color
    for h, c in col_index.items():
        cell = ws.cell(2, c, h)
        cell.font = _FONT_B
        cell.alignment = _CENTER
        cell.border = _BORDER
        cell.fill = PatternFill('solid', fgColor=group_color.get(h, 'FFEDEDED'))
        ws.column_dimensions[get_column_letter(c)].width = WIDTHS.get(h, 14)
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 22

    # 数据
    for i, rec in enumerate(records):
        r = i + 3
        for h, c in col_index.items():
            if h in KNOWN:
                v = rec.get(h, '')
            else:
                v = rec.get('_extra', {}).get(h, '')
            cell = ws.cell(r, c)
            if h == '更新日期' and v:
                try:
                    cell.value = datetime.date.fromisoformat(v)
                    cell.number_format = 'yyyy-mm-dd'
                except ValueError:
                    cell.value = v
            elif h in SYS_FIELDS:
                cell.value = _to_int(v) or None
                cell.number_format = '0'
            else:
                cell.value = v if v != '' else None
            cell.border = _BORDER
            cell.alignment = _WRAP
            cell.font = _FONT
            if h == '投递网址' and isinstance(v, str) and v.lower().startswith('http'):
                cell.hyperlink = v
                cell.font = _FONT_LINK
            elif h == '投递状态' and v in STATUS_FILL:
                cell.fill = PatternFill('solid', fgColor=STATUS_FILL[v])
            elif h == '意向' and v in INTENT_FILL:
                cell.fill = PatternFill('solid', fgColor=INTENT_FILL[v])
            elif h in SYS_FIELDS:
                cell.font = _FONT_SYS

    last_col = get_column_letter(len(cols))
    last_row = max(3, len(records) + 2)
    ws.freeze_panes = 'E3'
    ws.auto_filter.ref = 'A2:%s%d' % (last_col, last_row)

    # Excel 里的下拉框（万一有人直接在 Excel 里改）
    def _dv(field, options):
        if field not in col_index or not options:
            return
        formula = '"%s"' % ','.join(o.replace(',', '，') for o in options)
        if len(formula) > 250:
            return
        dv = DataValidation(type='list', formula1=formula, allow_blank=True, showErrorMessage=False)
        col = get_column_letter(col_index[field])
        dv.add('%s3:%s%d' % (col, col, max(last_row, 2000)))
        ws.add_data_validation(dv)
    _dv('投递状态', cfg.get('statuses'))
    _dv('意向', cfg.get('intents'))
    _dv('紧迫程度', URGENCY_VALUES)


HELP_ROWS = [
    ('这是什么', '投递台的数据库。网页（双击 start_mac.command 打开）读写的就是这张表。'),
    ('岗位信息', '导入岗位时写入的 8 列。以后更新这几列，不会动投递跟踪。'),
    ('自动分类', '岗位类别 / 行业 / 岗位方向：先按规则自动分，AI 读过链接后可能会改得更准。'),
    ('投递跟踪', '意向（星标：三星 / 两星 / 一星 / 不考虑）、投递状态、投递岗位、投递日期、关键日期、人工备注、紧迫程度（空 = 按截止时间自动）：请在网页里填写并点保存。'),
    ('AI 岗位解读', 'AI 打开投递链接后写的摘要、任职要求、薪资预估（估算，不是官方数字）。'),
    ('更新戳 / 数据戳', '系统用来判断哪边的改动更新，别手动改。'),
    ('change_log 文件夹', '改动日志。表格被旧版本覆盖、或保存时被占用，靠它自动补回，别删。'),
    ('backups 文件夹', '自动备份。表格坏了可以从这里拿最近的一份改名回 jobs.xlsx。'),
    ('注意', '在 Excel/WPS 里打开这张表时，网页保存会暂时写不进表格（改动已记在日志里，关掉 Excel 后自动写回）。'),
]


_ARCHIVE_HELP = ('清退的岗位移到“已清退”表，岗位库和统计里不再显示，但数据和修改记录都在。'
                 '要恢复请在网页“岗位库 → 已清退”里点恢复；别在这张表里删行或改“清退戳”。')


def _build_archive_sheet(ws, records, extra_headers):
    """“已清退”表：和主表同样的列，前面多“清退时间/原因/清退人”，最后多“清退戳”。读写规则与主表一致，保证原样读回。"""
    cols = [ID_FIELD] + ARCHIVE_META + SRC_FIELDS + AUTO_FIELDS + TRACK_FIELDS + TRACK_META + AI_FIELDS + \
        list(extra_headers) + SYS_FIELDS + [STAMP_ARCHIVE]
    title = ws.cell(1, 1, '已清退的岗位（网页“岗位库 → 已清退”里可以恢复；请不要在这里删行或改“清退戳”）')
    title.font = _FONT_B
    for c in range(1, len(cols) + 1):
        ws.cell(1, c).fill = PatternFill('solid', fgColor='FFEDEDED')
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=min(len(cols), 12))
    for c, h in enumerate(cols, start=1):
        cell = ws.cell(2, c, h)
        cell.font = _FONT_B
        cell.alignment = _CENTER
        cell.border = _BORDER
        cell.fill = PatternFill('solid', fgColor='FFD9D9D9' if h in ARCHIVE_META else 'FFEDEDED')
        ws.column_dimensions[get_column_letter(c)].width = {'清退时间': 17, '清退原因': 30, '清退人': 9}.get(h, WIDTHS.get(h, 14))
    for i, rec in enumerate(records):
        r = i + 3
        info = rec.get('_archive') or {}
        for c, h in enumerate(cols, start=1):
            cell = ws.cell(r, c)
            if h in _ARCHIVE_KEYS:
                v = _to_str(info.get(_ARCHIVE_KEYS[h]))
            elif h == STAMP_ARCHIVE:
                v = info.get('ts')
            elif h in KNOWN:
                v = rec.get(h, '')
            else:
                v = rec.get('_extra', {}).get(h, '')
            if h == '更新日期' and v:
                try:
                    cell.value = datetime.date.fromisoformat(v)
                    cell.number_format = 'yyyy-mm-dd'
                except ValueError:
                    cell.value = v
            elif h in SYS_FIELDS or h == STAMP_ARCHIVE:
                cell.value = _to_int(v) or None
                cell.number_format = '0'
                cell.font = _FONT_SYS
            else:
                cell.value = v if v != '' else None
                cell.font = _FONT
            cell.border = _BORDER
            cell.alignment = _WRAP
            if h == '投递网址' and isinstance(v, str) and v.lower().startswith('http'):
                cell.hyperlink = v
                cell.font = _FONT_LINK
    ws.freeze_panes = 'C3'
    ws.auto_filter.ref = 'A2:%s%d' % (get_column_letter(len(cols)), max(3, len(records) + 2))


def write_xlsx(path, records, extra_headers, cfg):
    """整张数据表重建后原子替换。其他工作表（比如“说明”或你自己加的）原样保留。"""
    wb = None
    if os.path.exists(path):
        try:
            wb = openpyxl.load_workbook(path)
        except PermissionError as e:
            raise FileLocked(str(e))
        except Exception:
            wb = None  # 原文件坏了：重建（坏文件会先进 backups）
    if wb is None:
        wb = openpyxl.Workbook()
        wb.active.title = SHEET_TITLE
    if SHEET_TITLE in wb.sheetnames:
        idx = wb.sheetnames.index(SHEET_TITLE)
        wb.remove(wb[SHEET_TITLE])
    else:
        idx = 0
        # 别的格式的数据表：换成新表
        first = wb.worksheets[0]
        header_vals = [_to_str(first.cell(2, c).value) for c in range(1, first.max_column + 1)]
        if '单位名称' in header_vals or first.max_row <= 1:
            wb.remove(first)
    active = [r for r in records if not is_archived(r)]
    archived = [r for r in records if is_archived(r)]
    ws = wb.create_sheet(SHEET_TITLE, idx)
    _build_sheet(ws, active, extra_headers, cfg)
    if ARCHIVE_SHEET_TITLE in wb.sheetnames:
        wb.remove(wb[ARCHIVE_SHEET_TITLE])
    if archived:
        aws = wb.create_sheet(ARCHIVE_SHEET_TITLE, wb.sheetnames.index(SHEET_TITLE) + 1)
        _build_archive_sheet(aws, archived, extra_headers)
    wb.active = wb.sheetnames.index(SHEET_TITLE)
    for other in wb.worksheets:  # 只选中数据表，避免 Excel 打开时出现“[组]”多表联动
        other.sheet_view.tabSelected = (other is ws)
    if HELP_SHEET_TITLE not in wb.sheetnames:
        hs = wb.create_sheet(HELP_SHEET_TITLE)
        hs.column_dimensions['A'].width = 16
        hs.column_dimensions['B'].width = 90
        for i, (a, b) in enumerate(HELP_ROWS, start=1):
            hs.cell(i, 1, a).font = _FONT_B
            c = hs.cell(i, 2, b)
            c.font = _FONT
            c.alignment = Alignment(wrap_text=True, vertical='top')
    elif archived:  # 老表格的“说明”里还没有“已清退”这一行：补上（只补一次，不动其他内容）
        hs = wb[HELP_SHEET_TITLE]
        if not any(_to_str(hs.cell(r, 1).value) == ARCHIVE_SHEET_TITLE for r in range(1, hs.max_row + 1)):
            r = hs.max_row + 1
            hs.cell(r, 1, ARCHIVE_SHEET_TITLE).font = _FONT_B
            c = hs.cell(r, 2, _ARCHIVE_HELP)
            c.font = _FONT
            c.alignment = Alignment(wrap_text=True, vertical='top')

    folder = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(folder, '~$tmp-%d-%d.xlsx' % (os.getpid(), threading.get_ident() % 100000))
    try:
        wb.save(tmp)
    except PermissionError as e:
        raise FileLocked(str(e))
    last_err = None
    for attempt in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as e:  # Windows：文件被 Excel/WPS 占用
            last_err = e
            time.sleep(0.4)
        except OSError as e:
            last_err = e
            time.sleep(0.4)
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise FileLocked(str(last_err))


# ============================================================ 改动日志
class SyncLog(object):
    def __init__(self, log_dir, writer_id):
        self.dir = log_dir
        self.writer_id = writer_id
        self._cache = {}  # path -> (sig, entries)

    def my_path(self):
        return os.path.join(self.dir, self.writer_id + '.jsonl')

    def append(self, entries):
        if not entries:
            return
        os.makedirs(self.dir, exist_ok=True)
        with open(self.my_path(), 'a', encoding='utf-8', newline='\n') as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False, separators=(',', ':')) + '\n')
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass

    def files(self):
        return sorted(glob.glob(os.path.join(self.dir, '*.jsonl')))

    def signature(self):
        sig = []
        for p in self.files():
            try:
                st = os.stat(p)
                sig.append('%s:%d:%d' % (os.path.basename(p), st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        return '|'.join(sig)

    def entries(self):
        out = []
        for p in self.files():
            try:
                st = os.stat(p)
            except OSError:
                continue
            sig = (st.st_mtime_ns, st.st_size)
            cached = self._cache.get(p)
            if cached and cached[0] == sig:
                out.extend(cached[1])
                continue
            items = []
            try:
                with open(p, 'r', encoding='utf-8', errors='replace') as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            e = json.loads(line)
                        except ValueError:
                            continue  # 没写完整的残行，跳过
                        if isinstance(e, dict) and e.get('id') and e.get('kind') in LOG_KINDS:
                            e['ts'] = _to_int(e.get('ts'))
                            items.append(e)
            except OSError:
                continue
            self._cache[p] = (sig, items)
            out.extend(items)
        return out


def apply_log(records, entries):
    """把日志里比表格新的整行快照合并进 records（就地修改）。返回有变化的岗位ID集合。
    先合并 data（可能新建行），再合并 track，新建的行也不会漏。"""
    by_id = {}
    for r in records:
        if r.get(ID_FIELD):
            by_id[r[ID_FIELD]] = r
    changed = set()
    for kind in ('data', 'track'):
        stamp = STAMP_DATA if kind == 'data' else STAMP_TRACK
        fields = DATA_FIELDS if kind == 'data' else TRACK_FIELDS
        latest = {}
        for e in entries:
            if e.get('kind') != kind:
                continue
            cur = latest.get(e['id'])
            if cur is None or e['ts'] > cur['ts']:
                latest[e['id']] = e
        for jid, e in latest.items():
            rec = by_id.get(jid)
            if rec is None:
                if kind != 'data':
                    continue
                rec = blank_record()
                rec[ID_FIELD] = jid
                records.append(rec)
                by_id[jid] = rec
            if e['ts'] <= _to_int(rec.get(stamp)):
                continue
            f = e.get('fields') or {}
            for k in fields:
                if k in f:
                    v = f[k]
                    rec[k] = _to_date_iso(v) if k in DATE_FIELDS else _to_str(v)
            if kind == 'track':
                rec['最后更新'] = e.get('time') or local_time_str(e['ts'])
                rec['更新人'] = _to_str(e.get('who'))
            rec[stamp] = e['ts']
            changed.add(jid)
    # 清退 / 恢复：最新的一条说了算。主表不存“清退戳”，所以恢复过的行每次读都会重放一遍恢复条目，
    # 这时状态没变，不算改动（否则每次读表都会触发写表）。
    latest = {}
    for e in entries:
        if e.get('kind') != 'archive':
            continue
        cur = latest.get(e['id'])
        if cur is None or e['ts'] > cur['ts']:
            latest[e['id']] = e
    for jid, e in latest.items():
        rec = by_id.get(jid)
        if rec is None:
            continue
        info = rec.get('_archive') or {}
        if e['ts'] <= _to_int(info.get('ts')):
            continue
        f = e.get('fields') or {}
        on = bool(f.get('archived'))
        new = {'ts': e['ts'], 'time': (e.get('time') or local_time_str(e['ts'])) if on else '',
               'reason': _to_str(f.get('reason'))[:200] if on else '', 'who': _to_str(e.get('who'))[:20] if on else ''}
        was = bool(rec.get('_archived'))
        if was != on or (on and any(_to_str(info.get(k)) != new[k] for k in ('time', 'reason', 'who'))):
            changed.add(jid)
        rec['_archived'] = on
        rec['_archive'] = new
    return changed


def mark_first_seen(records, entries):
    """给每条记录标上“哪天、经谁第一次进的表”（_imported / _imported_by，只在内存里，不写进表格）。
    取日志里这条最早的 data 条目；日志里没有的留空。
    网页按它区分“这次新导入的”和“早就在库里的”，cleanup_rules 的“发布已久”规则也靠它保护刚导入的岗位。"""
    first = {}
    for e in entries:
        if e.get('kind') != 'data':
            continue
        cur = first.get(e['id'])
        if cur is None or e['ts'] < cur['ts']:
            first[e['id']] = e
    for r in records:
        e = first.get(r.get(ID_FIELD))
        r['_imported'] = local_time_str(e['ts'])[:10] if e else ''
        r['_imported_by'] = _to_str(e.get('who'))[:20] if e else ''


# ============================================================ Store：网页接口都经它读写
class Store(object):
    def __init__(self, data_dir=None, cfg=None):
        self.dir = data_dir or paths.DATA
        self.cfg = cfg or load_config()
        self.path = os.path.join(self.dir, os.path.basename(self.cfg.get('data_file') or 'jobs.xlsx'))
        self.writer_id = 'local'
        self.who_default = '我'
        self.log = SyncLog(os.path.join(self.dir, 'change_log'), self.writer_id)
        self.backup_dir = os.path.join(self.dir, 'backups')
        self.lock = threading.RLock()
        self._sig = None
        self._records = None
        self._extra = []
        self._pending_write = False
        self._last_error = ''
        self._last_backup = 0.0
        self._last_good = None
        self._read_failed = False
        os.makedirs(self.dir, exist_ok=True)
        if not os.path.exists(self.path) and not self.log.files():   # 第一次启动：建一张空表
            write_xlsx(self.path, [], [], self.cfg)

    # ---------- 状态
    def file_sig(self):
        try:
            st = os.stat(self.path)
            return '%d:%d' % (st.st_mtime_ns, st.st_size)
        except OSError:
            return 'missing'

    def signature(self):
        return self.file_sig() + '#' + self.log.signature()

    # ---------- 读取（带合并与自动修复）
    def load(self, repair=True):
        """返回合并后的 records（深拷贝前请勿修改）。签名没变就用缓存。"""
        with self.lock:
            sig = self.signature()
            if self._records is not None and sig == self._sig and not self._pending_write:
                return self._records
            try:
                if not os.path.exists(self.path) and self.log.files():
                    write_xlsx(self.path, [], [], self.cfg)   # 表格丢了但日志还在：先建空表，下面按日志补回来
                if not os.path.exists(self.path):
                    raise DataFileError('找不到数据文件：%s' % self.path)
                records, extra = read_xlsx(self.path)
            except (DataFileError, FileLocked, OSError) as e:
                # 文件正在被替换 / 被占用：先用上一次成功读到的，下次再试；这期间不写表格，改动只进日志。
                if self._last_good is not None:
                    self._read_failed = True
                    self._last_error = 'read: %s' % e
                    self._records = self._last_good
                    self._sig = None
                    return self._records
                raise DataFileError(str(e))
            self._read_failed = False
            if self._last_error.startswith('read'):
                self._last_error = ''
            relocated = False
            for r in records:
                if r.pop('_relocate', False):
                    relocated = True
            entries = self.log.entries()
            changed = apply_log(records, entries)
            mark_first_seen(records, entries)
            missing_id = [r for r in records if not r.get(ID_FIELD)]
            if missing_id:
                # 有人在 Excel 里手工加了行：给它编号（M 开头，避免和导入时的 J 编号撞车）并记进日志
                entries = []
                for r in missing_id:
                    r[ID_FIELD] = _manual_id()
                    auto_classify(r)
                    ts = now_ms()
                    r[STAMP_DATA] = ts
                    entries.append({'v': 1, 'kind': 'data', 'id': r[ID_FIELD], 'ts': ts,
                                    'time': local_time_str(ts), 'who': '手工添加',
                                    'fields': {k: r.get(k, '') for k in DATA_FIELDS}})
                self.log.append(entries)
            records = sort_records(records)
            self._records, self._extra = records, extra
            self._last_good = records
            self._sig = sig
            if repair and (changed or missing_id or relocated or self._pending_write):
                self._try_write('自动合并日志里的改动')
            return self._records

    def _new_id(self, records):
        """导入岗位用的 J 编号。"""
        mx = 0
        for r in records:
            m = re.match(r'^J(\d+)$', r.get(ID_FIELD) or '')
            if m:
                mx = max(mx, int(m.group(1)))
        return 'J%04d' % (mx + 1)

    def _try_write(self, reason=''):
        if self._read_failed:  # 表格当前读不了：不写，等能读了再合并写回
            self._pending_write = True
            return False
        try:
            self._backup()
            write_xlsx(self.path, self._records, self._extra, self.cfg)
            self._sig = self.signature()
            self._pending_write = False
            self._last_error = ''
            return True
        except FileLocked as e:
            self._pending_write = True
            self._last_error = 'locked'
            return False
        except Exception as e:
            self._pending_write = True
            self._last_error = str(e)
            return False

    def _backup(self, force=False):
        if not os.path.exists(self.path):
            return
        every = float(self.cfg.get('backup_every_minutes') or 10) * 60
        now = time.time()
        if not force:
            if now - self._last_backup < every:
                return
            mine = sorted(glob.glob(os.path.join(self.backup_dir, '*_%s.xlsx' % self.writer_id)))
            if mine:
                try:
                    if now - os.path.getmtime(mine[-1]) < every:
                        self._last_backup = now
                        return
                except OSError:
                    pass
        os.makedirs(self.backup_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(self.path))[0]
        dst = os.path.join(self.backup_dir, '%s_%s_%s.xlsx' % (
            stem, datetime.datetime.now().strftime('%Y%m%d-%H%M%S'), self.writer_id))
        try:
            shutil.copy2(self.path, dst)
            self._last_backup = now
        except OSError:
            return
        keep = int(self.cfg.get('backup_keep') or 30)
        mine = sorted(glob.glob(os.path.join(self.backup_dir, '*_%s.xlsx' % self.writer_id)))
        for old in mine[:-keep]:
            try:
                os.remove(old)
            except OSError:
                pass

    def status(self):
        return {
            'pending_write': self._pending_write,
            'error': self._last_error,
            'data_file': os.path.basename(self.path),
        }

    def get(self, job_id):
        for r in self.load():
            if r.get(ID_FIELD) == job_id:
                return r
        return None

    # ---------- 网页保存投递跟踪
    def save_tracking(self, job_id, fields, base_ts=None, who=None, force=False):
        """返回 (http_status, payload)。"""
        with self.lock:
            self._records = None  # 强制重读，拿到最新内容
            records = self.load(repair=False)
            rec = None
            for r in records:
                if r.get(ID_FIELD) == job_id:
                    rec = r
                    break
            if rec is None:
                return 404, {'ok': False, 'error': 'not_found', 'message': '找不到这个岗位（%s）' % job_id}
            cur_ts = _to_int(rec.get(STAMP_TRACK))
            if base_ts is not None and not force and _to_int(base_ts) != cur_ts:
                return 409, {'ok': False, 'error': 'conflict', 'record': rec,
                             'message': '这条记录刚在 %s 被另一个页面改过' % (rec.get('最后更新') or '')}
            entry = self._track_entry(rec, fields, who)
            # 先写日志（它不会被 Excel 锁住），再写表格
            self.log.append([entry])
            apply_log(records, [entry])
            ok = self._try_write('保存投递跟踪')
            payload = {'ok': True, 'record': rec, 'written': ok}
            if not ok:
                payload['warning'] = self._last_error
            return 200, payload

    def _track_entry(self, rec, fields, who=None):
        """按网页保存的规则，把 fields（只看 TRACK_FIELDS，没给的沿用原值）整理成一条 track 日志。"""
        new = {}
        for k in TRACK_FIELDS:
            v = fields.get(k, rec.get(k, '')) if isinstance(fields, dict) else rec.get(k, '')
            v = _to_str(v)[:5000]
            if k in DATE_FIELDS:
                v = _to_date_iso(v)
            new[k] = v
        if new['投递状态'] in (self.cfg.get('submitted_statuses') or []) and not new['投递日期']:
            new['投递日期'] = datetime.date.today().isoformat()
        if new['投递状态'] == '未投递':
            new['投递状态'] = ''
        ts = max(now_ms(), _to_int(rec.get(STAMP_TRACK)) + 1)
        return {'v': 1, 'kind': 'track', 'id': rec.get(ID_FIELD), 'ts': ts, 'time': local_time_str(ts),
                'who': _to_str(who or self.who_default)[:20],
                'fields': new,
                'label': '%s｜%s' % (rec.get('单位名称', ''), rec.get('可投递岗位', ''))[:80]}

    # ---------- 岗位库批量操作：一次改多条的投递跟踪列（例如批量标意向）
    def save_tracking_many(self, items, who=None):
        """items: [{'id': 岗位ID, 'fields': {TRACK_FIELDS 的子集}}]。规则和 save_tracking 一样，
        只是所有改动记成一批日志、表格只写一次。内容没变的跳过，已清退的不改。
        返回 {done, skipped, missing, written}。"""
        with self.lock:
            self._records = None
            records = self.load(repair=False)
            if self._read_failed:
                raise DataFileError('表格暂时读不了（可能正被其他程序占用），这次没有改动，稍后再试：%s' % self._last_error)
            by_id = {r[ID_FIELD]: r for r in records if r.get(ID_FIELD)}
            entries, done, skipped, missing, seen = [], [], [], [], set()
            for it in items or []:
                jid = _to_str((it or {}).get('id'))
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                rec = by_id.get(jid)
                if rec is None or is_archived(rec):
                    missing.append(jid)
                    continue
                entry = self._track_entry(rec, it.get('fields') or {}, who)
                if all(entry['fields'][k] == _to_str(rec.get(k, '')) for k in TRACK_FIELDS):
                    skipped.append(jid)
                    continue
                entries.append(entry)
                done.append(jid)
            ok = True
            if entries:
                self._backup(force=True)
                self.log.append(entries)  # 先写日志（不会被 Excel 锁住），再写表格
                apply_log(records, entries)
                ok = self._try_write('批量修改')
            out = {'done': done, 'skipped': skipped, 'missing': missing, 'written': ok}
            if not ok:
                out['warning'] = self._last_error
            return out

    # ---------- 导入 / AI 写数据字段
    def upsert_data(self, items, who='AI'):
        """items: [{'岗位ID': 可选, 其余 DATA_FIELDS 中的任意字段}]。
        没有岗位ID → 新建。只写 DATA_FIELDS，不碰投递跟踪。返回 (created_ids, updated_ids)。"""
        with self.lock:
            self._records = None
            records = self.load(repair=False)
            by_id = {r[ID_FIELD]: r for r in records}
            entries, created, updated = [], [], []
            for it in items:
                jid = _to_str(it.get(ID_FIELD))
                rec = by_id.get(jid) if jid else None
                if rec is None:
                    if jid and not re.match(r'^J\d+$', jid):
                        raise ValueError('岗位ID 格式不对：%s' % jid)
                    rec = blank_record()
                    rec[ID_FIELD] = jid or self._new_id(records)
                    records.append(rec)
                    by_id[rec[ID_FIELD]] = rec
                    it[ID_FIELD] = rec[ID_FIELD]  # 回填给调用方
                    is_new = True
                else:
                    is_new = False
                snapshot = {k: rec.get(k, '') for k in DATA_FIELDS}
                for k, v in it.items():
                    if k in DATA_FIELDS:
                        snapshot[k] = _to_date_iso(v) if k in DATE_FIELDS else _to_str(v)
                tmp = dict(snapshot)
                auto_classify(tmp)  # 新行补自动分类；已有值不覆盖
                snapshot.update({k: tmp[k] for k in AUTO_FIELDS})
                if not is_new and all(snapshot[k] == rec.get(k, '') for k in DATA_FIELDS):
                    continue  # 没变化
                ts = max(now_ms(), _to_int(rec.get(STAMP_DATA)) + 1)
                entries.append({'v': 1, 'kind': 'data', 'id': rec[ID_FIELD], 'ts': ts,
                                'time': local_time_str(ts), 'who': who,
                                'fields': snapshot})
                (created if is_new else updated).append(rec[ID_FIELD])
            if entries and self._read_failed:
                raise DataFileError('表格暂时读不了（可能正被其他程序占用），这次没有写入，稍后再试：%s' % self._last_error)
            if entries:
                self._backup(force=True)
                self.log.append(entries)
                apply_log(records, entries)
                self._records = sort_records(records)
                if not self._try_write('AI 更新'):
                    raise FileLocked('表格被占用，改动已写入日志，关闭 Excel/WPS 后刷新岗位库就会写回')
            return created, updated

    def history(self, job_id):
        with self.lock:
            items = [e for e in self.log.entries() if e.get('id') == job_id]
        items.sort(key=lambda e: e['ts'])
        return items

    ARCHIVE_BRIEF = [ID_FIELD] + SRC_FIELDS + AUTO_FIELDS + TRACK_FIELDS + ['薪资预估', STAMP_TRACK]

    def snapshot(self):
        """给网页用：合并后的记录 + 计算好的截止日期 + 状态。
        records 只含岗位库里的（未清退）；已清退的放在 archived 里（只带列表需要的字段）。"""
        with self.lock:
            records = self.load()
            mark_first_seen(records, self.log.entries())  # 写入后不重新读表（upsert_data 直接改内存），这里补一次
            out, arch = [], []
            for r in records:
                kind, iso = classify.parse_deadline(r.get('投递截止时间'), r.get('更新日期'))
                if is_archived(r):
                    d = {k: r.get(k, '') for k in self.ARCHIVE_BRIEF}
                    info = r.get('_archive') or {}
                    d['_archive'] = {'time': info.get('time', ''), 'reason': info.get('reason', ''), 'who': info.get('who', '')}
                    d['_deadline_kind'] = kind
                    d['_deadline'] = iso
                    d['_imported'] = r.get('_imported', '')
                    arch.append(d)
                    continue
                d = {k: r.get(k, '') for k in COLUMNS}
                d['_extra'] = dict(r.get('_extra') or {})
                d['_deadline_kind'] = kind
                d['_deadline'] = iso
                d['_imported'] = r.get('_imported', '')
                d['_imported_by'] = r.get('_imported_by', '')
                priority.decorate(d)
                out.append(d)
            arch.sort(key=lambda d: d['_archive']['time'], reverse=True)
            return {'records': out, 'archived': arch, 'signature': self.signature(), 'status': self.status(),
                    'extra_headers': list(self._extra)}

    # ---------- 清退 / 恢复
    def set_archived(self, items, archived=True, who=None):
        """清退（archived=True）或恢复（False）。items：岗位ID 列表，或 [{'id':…, 'reason':…}]。
        只记一条 archive 日志并移动行所在的工作表，不改任何字段内容。返回 {done, skipped, missing, written}。"""
        with self.lock:
            self._records = None
            records = self.load(repair=False)
            if self._read_failed:
                raise DataFileError('表格暂时读不了（可能正被其他程序占用），这次没有改动，稍后再试：%s' % self._last_error)
            by_id = {r[ID_FIELD]: r for r in records if r.get(ID_FIELD)}
            entries, done, skipped, missing = [], [], [], []
            seen = set()
            for it in items or []:
                if not isinstance(it, dict):
                    it = {'id': it}
                jid = _to_str(it.get('id'))
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                rec = by_id.get(jid)
                if rec is None:
                    missing.append(jid)
                    continue
                if is_archived(rec) == bool(archived):
                    skipped.append(jid)
                    continue
                ts = max(now_ms(), _to_int((rec.get('_archive') or {}).get('ts')) + 1)
                entries.append({'v': 1, 'kind': 'archive', 'id': jid, 'ts': ts, 'time': local_time_str(ts),
                                'who': _to_str(who or self.who_default)[:20],
                                'fields': {'archived': bool(archived), 'reason': _to_str(it.get('reason'))[:200] if archived else ''},
                                'label': ('%s｜%s' % (rec.get('单位名称', ''), rec.get('可投递岗位', '')))[:80]})
                done.append(jid)
            ok = True
            if entries:
                self._backup(force=True)
                self.log.append(entries)  # 先写日志（不会被 Excel 锁住），再写表格
                apply_log(records, entries)
                self._records = sort_records(records)
                ok = self._try_write('清退' if archived else '恢复')
            out = {'done': done, 'skipped': skipped, 'missing': missing, 'written': ok}
            if not ok:
                out['warning'] = self._last_error
            return out

    def force_sync(self):
        with self.lock:
            self._records = None
            self.load(repair=False)
            return self._try_write('手动写回')
