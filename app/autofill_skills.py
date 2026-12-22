# -*- coding: utf-8 -*-
"""网申助手的“技能库”和“经验备忘”（都只存在本机 data/autofill/ 里）。

两种东西：
1. 技能（skill）：怎么操作某一类控件。比如“Element 的只读日期框：点开后在面板里先选年、再选月、再选日”。
   - 内置技能写在本文件的 BUILTIN 里（常见组件库的通用做法），统计数据存 skills/_builtin.json。
   - 学到的技能一条一个文件 skills/<id>.json：某一步先失败、后来靠模型自己摸索、用户的文字指导或人工演示才成功时，
     由模型把“这次确实管用的做法”总结成技能（autofill.Learner），下次遇到同类控件：
       ① 写进给模型看的提示词（“本站/同类控件的技能”）；
       ② 程序直接按技能里的步骤（macro）先试一遍，成功就不用再问模型。
   - 每次用完记成功 / 失败次数；失败多于成功且失败 ≥3 次的自动停用（页面上可以手动启用、停用、删除）。
2. 经验备忘（note）：和“怎么填”有关的事实，按 全局 / 平台（北森、国聘……）/ 网站（域名）分。
   比如“这个网站的雅思成绩只能填整数”“国聘的在线简历已经建好，每次只补单位要求的内容”。
   来源：模型的 remember、用户手写、表单报错。

技能的步骤（macro）只能用下面 MACRO_OPS 里的几种动作，程序会校验，不能执行任意脚本。
"""
import datetime
import hashlib
import json
import os
import re
import threading
import time

import paths

DATA_DIR = paths.data('autofill')
SKILL_DIR = os.path.join(DATA_DIR, 'skills')
MEMORY_FILE = os.path.join(DATA_DIR, 'memory.json')
_lock = threading.RLock()

# macro 里允许的动作（参数见 autofill.Executor._macro）
MACRO_OPS = {
    'open': '点开这个控件（点它本身）',
    'type': '在控件里输入文字（text，可用变量）',
    'clear': '清空控件',
    'key': '按键（key：Enter / Tab / Escape / ArrowDown / ArrowUp）',
    'wait': '等待（ms，最多 5000）',
    'wait_for': '等弹层出现（in：popup / dialog，timeout 毫秒）',
    'type_filter': '在控件或弹层自带的搜索框里输入文字筛选选项（text）',
    'pick': '在打开的下拉里点最接近的选项（text）',
    'click_near': '点控件旁边写着某字或某图标的小按钮（text：如“搜索”“选择”）',
    'type_in_dialog': '在最上面那个弹窗的输入框里输入（text）',
    'click_text': '点弹窗 / 下拉 / 页面里写着某字的元素（in：dialog / popup / page，text）',
    'pick_row': '在弹窗表格里找含某文字的那一行，点它（或这一行里写着 button 的按钮）（in：dialog，text，button）',
    'type_date': '把日期按格式（fmt）打进日期框后回车（日期框可直接输入时）',
    'date_panel': '在日期面板里按“年 → 月 → 日”逐级点选（日期框只读或输入无效时）',
    'cascader': '级联选择：按“省/市/区”逐级点选（text 用 / 分隔）',
}
VARS_RE = re.compile(r'\$(value|year|month|MM|day|DD|date|ym|alt)\b')

# 内置技能：常见组件库的通用做法。kind 写给模型看（how），程序按 macro 先试。
BUILTIN = [
    {'id': 'b-el-select', 'name': 'Element 下拉框', 'widget': 'el-select', 'when': '带下拉箭头的只读输入框（el-select）',
     'how': '点一下输入框，等下拉出现，点文字与目标最接近的选项；可搜索的（filterable）先输入关键字再点。',
     'macro': [{'op': 'open'}, {'op': 'wait_for', 'in': 'popup', 'timeout': 1500}, {'op': 'type_filter', 'text': '$value', 'if': 'filterable'}, {'op': 'pick', 'text': '$value'}]},
    {'id': 'b-ant-select', 'name': 'Ant Design 下拉框', 'widget': 'ant-select', 'when': 'ant-select 下拉框',
     'how': '点选择框，等下拉出现；有搜索功能的先输入关键字，再点最接近的选项。',
     'macro': [{'op': 'open'}, {'op': 'wait_for', 'in': 'popup', 'timeout': 1500}, {'op': 'type_filter', 'text': '$value', 'if': 'filterable'}, {'op': 'pick', 'text': '$value'}]},
    {'id': 'b-generic-select', 'name': '通用下拉框', 'widget': '*select', 'when': 'iView / layui / 其他组件库的下拉框，或带箭头的只读输入框',
     'how': '点开后在弹出的列表里点最接近的选项；列表很长时先在框里输入关键字筛选。',
     'macro': [{'op': 'open'}, {'op': 'wait_for', 'in': 'popup', 'timeout': 1500}, {'op': 'type_filter', 'text': '$value', 'if': 'filterable'}, {'op': 'pick', 'text': '$value'}]},
    {'id': 'b-el-date-type', 'name': 'Element 日期框：直接输入', 'widget': 'el-date:*', 'when': '能打字的 Element 日期框（不是只读）',
     'how': '点开日期框，全选原内容，按占位提示的格式（默认 年-月-日，月份选择器是 年-月）输入后按回车。',
     'macro': [{'op': 'type_date'}]},
    {'id': 'b-ant-date', 'name': 'Ant Design 日期框', 'widget': 'ant-date:*', 'when': 'ant-calendar-picker / ant-picker',
     'how': '点开后面板顶部通常有一个可输入的框：输入 年-月-日 回车即可；没有就在面板里逐级点选。',
     'macro': [{'op': 'type_date'}]},
    {'id': 'b-date-panel', 'name': '日期面板逐级点选', 'widget': '*date*', 'when': '只读的日期框，或直接输入没生效时',
     'how': '点开日期框，点面板顶上的“年份”进入年份视图（不在这一页就点 « » 翻十年），点年份 → 点月份 → 点日期（只点本月的格子，别点灰色的上/下月日期）。',
     'macro': [{'op': 'date_panel'}]},
    {'id': 'b-cascader', 'name': '级联选择（省/市/区）', 'widget': '*cascader', 'when': 'el-cascader / ant-cascader 这类逐级展开的选择框',
     'how': '点开后按“省 → 市 → 区”逐级点选，每点一级等下一列出现。',
     'macro': [{'op': 'cascader', 'text': '$value'}]},
    {'id': 'b-search-picker', 'name': '学校 / 专业：放大镜弹窗搜索', 'widget': 'readonly-input', 'label': '学校|院校|专业',
     'when': '只读的“学校名称 / 专业”框，旁边有放大镜或“选择”按钮',
     'how': '点旁边的放大镜（或“选择”），在弹窗的搜索框里输入关键字，点“查询/搜索”，在结果里点与目标最接近的那一行（或它的“选择”按钮），有“确定”再点确定。'
            '搜不到全称时试简称、其他译名或英文名（简历里写了“学校其他中文译名 / 英文名称”）。实在没有可选“其他”并在旁边的输入框写全称。',
     'macro': [{'op': 'click_near', 'text': '搜索'}, {'op': 'wait_for', 'in': 'dialog', 'timeout': 2000}, {'op': 'type_in_dialog', 'text': '$value'},
               {'op': 'click_text', 'in': 'dialog', 'text': '查询'}, {'op': 'wait', 'ms': 800}, {'op': 'pick_row', 'in': 'dialog', 'text': '$value', 'button': '选择'}]},
]

DEFAULT_NOTES = [  # 出厂自带的几条通用经验
    {'scope': 'global', 'key': '', 'text': '有的平台要先点“添加 / 新增”按钮才会出现填写框；教育、实习、项目等每填完一条要先点“保存”，才能开始下一条。', 'source': 'builtin'},
    {'scope': 'global', 'key': '', 'text': '有的网站会把上一次填过的在线简历带出来：先看清已有内容，只补缺的，不要重复添加已有条目。', 'source': 'builtin'},
]


def _now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M')


def _read(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _txt(v, n):
    return re.sub(r'\s+', ' ', str(v or '')).strip()[:n]


# ------------------------------------------------------------------ macro 校验
def clean_macro(macro):
    """只保留允许的动作和参数；不合法抛 ValueError。"""
    if not isinstance(macro, list) or not 1 <= len(macro) <= 16:
        raise ValueError('技能步骤要有 1–16 步。')
    out = []
    for st in macro:
        if not isinstance(st, dict) or st.get('op') not in MACRO_OPS:
            raise ValueError('技能里有不认识的步骤：%s' % _txt(st.get('op') if isinstance(st, dict) else st, 30))
        s = {'op': st['op']}
        for k in ('text', 'in', 'button', 'fmt', 'key', 'if'):
            if st.get(k) is not None:
                s[k] = _txt(st.get(k), 80)
        for k in ('ms', 'timeout'):
            if st.get(k) is not None:
                try:
                    s[k] = max(0, min(5000, int(st.get(k))))
                except (TypeError, ValueError):
                    pass
        if s['op'] == 'key' and s.get('key') not in ('Enter', 'Tab', 'Escape', 'ArrowDown', 'ArrowUp'):
            raise ValueError('技能里的按键只能是 Enter / Tab / Escape / ArrowDown / ArrowUp。')
        if s.get('in') and s['in'] not in ('dialog', 'popup', 'page'):
            s['in'] = 'page'
        out.append(s)
    return out


def bad_macro(macro, widget='', label=''):
    """明显靠碰运气的技能不收（会让填写更容易失败）。返回原因，没问题返回 ''。"""
    ops = [m['op'] for m in macro]
    for i, m in enumerate(macro):
        if m['op'] == 'click_text' and m.get('in', 'page') == 'page':
            if re.sub(r'\s', '', m.get('text') or '') in ('保存', '暂存', '下一步', '确定', '取消', '关闭', '添加'):
                return '会在整个页面上点“%s”按钮' % m.get('text')
            if i == 0:
                return '没有点开控件，直接在整个页面上找文字点，容易点错地方'
            if '$' not in (m.get('text') or ''):
                return '会点页面上固定的文字“%s”，和要填的值无关' % m.get('text')
    if widget in ('*', 'input', 'input:*', 'textarea') and (not label or re.match(r'^请(选择|输入)', label)) and not any(o in ops for o in ('click_near', 'type_in_dialog')):
        return '适用范围写成了所有输入框'
    return ''


# “让用户自己来”的经验不收也不给模型看：程序一时没做到，不等于网站的规律；留着会让 AI 以后直接放弃
GIVE_UP_RE = re.compile(r'(请|需|让|由)\s*用户.{0,8}(手动|自己|处理|选)|手动(选择|处理|选)|程序无法|无法脚本|控件异常|没有编号|\[\d+\]')


# ------------------------------------------------------------------ 技能
def _builtin_stats():
    return _read(os.path.join(SKILL_DIR, '_builtin.json'), {})


def list_skills():
    with _lock:
        stats = _builtin_stats()
        out = []
        for b in BUILTIN:
            s = dict(b, source='builtin', ok=0, fail=0, enabled=True, last='', host='', label=b.get('label', ''))
            s.update({k: v for k, v in (stats.get(b['id']) or {}).items() if k in ('ok', 'fail', 'enabled', 'last')})
            out.append(s)
        if os.path.isdir(SKILL_DIR):
            for name in sorted(os.listdir(SKILL_DIR)):
                if not name.endswith('.json') or name.startswith('_'):
                    continue
                s = _read(os.path.join(SKILL_DIR, name), {})
                if s.get('id') and s.get('name'):
                    out.append(s)
        return out


def get_skill(sid):
    for s in list_skills():
        if s['id'] == sid:
            return s
    return None


def _widget_match(pattern, widget):
    """pattern：'el-date:*'、'*select'、'*date*'、'readonly-input'、'*'。"""
    pattern, widget = pattern or '', widget or ''
    if not pattern or pattern == '*':
        return True
    rx = '^' + re.escape(pattern).replace(r'\*', '.*') + '$'
    return re.match(rx, widget) is not None


def _host_match(pattern, host):
    if not pattern:
        return True
    host = (host or '').lower()
    pattern = pattern.lower()
    if pattern.startswith('*.'):
        return host == pattern[2:] or host.endswith(pattern[1:])
    return host == pattern


def usable(s):
    if not s.get('enabled', True):
        return False
    if s.get('source') == 'builtin':  # 内置的通用做法不自动停用（某些网站失败不代表别处不行），只能手动停用
        return True
    if bad_macro(s.get('macro') or [], s.get('widget') or '', s.get('label') or ''):  # 以前学到的、靠碰运气的做法：不再自动用
        return False
    return not (s.get('fail', 0) >= 3 and s.get('fail', 0) > s.get('ok', 0))


def match(widget, host='', label='', platform=''):
    """适用于某个控件的技能，按“越具体越靠前”排序：本站学到的 > 本平台 > 通用学到的 > 内置。"""
    out = []
    for s in list_skills():
        if not usable(s) or not _widget_match(s.get('widget'), widget):
            continue
        if s.get('host') and not _host_match(s['host'], host):
            continue
        if s.get('platform') and platform and s['platform'] != platform:
            continue
        lab = s.get('label') or ''
        if lab:
            try:
                if not re.search(lab, label or ''):
                    continue
            except re.error:
                if lab not in (label or ''):
                    continue
        score = 0
        if s.get('host'):
            score += 40
        if s.get('platform'):
            score += 15
        if lab:
            score += 10
        if s.get('source') != 'builtin':
            score += 20
        score += min(6, len(re.sub(r'[*:]', '', s.get('widget') or '')) // 2)  # 控件类型写得越具体越优先
        if s.get('source') != 'builtin':  # 内置技能的成败是各网站混在一起的统计，不拿来排序
            score += min(10, s.get('ok', 0)) - min(10, s.get('fail', 0))
        out.append((score, s))
    out.sort(key=lambda t: -t[0])
    return [s for _, s in out]


def save_learned(skill):
    """保存一条学到的技能（同一控件 + 网站 + 标签只保留一条，新的覆盖旧的）。返回保存后的技能。"""
    name = _txt(skill.get('name'), 40)
    widget = _txt(skill.get('widget'), 40)
    if not name or not widget:
        raise ValueError('技能缺少名称或控件类型。')
    macro = clean_macro(skill.get('macro') or [])
    bad = bad_macro(macro, widget, skill.get('label') or '')
    if bad:
        raise ValueError('这条做法不可靠，没有保存：%s' % bad)
    host = _txt(skill.get('host'), 80).lower()
    label = _txt(skill.get('label'), 40)
    key = '%s|%s|%s' % (widget, host, label)
    sid = 'l-' + hashlib.sha1(key.encode('utf-8')).hexdigest()[:10]
    with _lock:
        path = os.path.join(SKILL_DIR, sid + '.json')
        old = _read(path, {})
        s = {'id': sid, 'name': name, 'widget': widget, 'host': host, 'label': label, 'platform': _txt(skill.get('platform'), 20),
             'when': _txt(skill.get('when'), 120), 'how': _txt(skill.get('how'), 400), 'macro': macro,
             'source': skill.get('source') if skill.get('source') in ('ai', 'human', 'demo') else 'ai',
             'evidence': _txt(skill.get('evidence'), 300), 'created': old.get('created') or _now(), 'updated': _now(),
             'ok': int(old.get('ok') or 0) + (1 if skill.get('verified') else 0), 'fail': int(old.get('fail') or 0),
             'enabled': True, 'last': _now()}
        _write(path, s)
        return s


def record(sid, ok):
    """记一次技能的使用结果。"""
    with _lock:
        if sid.startswith('b-'):
            stats = _builtin_stats()
            st = stats.setdefault(sid, {'ok': 0, 'fail': 0, 'enabled': True})
            st['ok' if ok else 'fail'] = int(st.get('ok' if ok else 'fail') or 0) + 1
            st['last'] = _now()
            _write(os.path.join(SKILL_DIR, '_builtin.json'), stats)
            return
        path = os.path.join(SKILL_DIR, sid + '.json')
        s = _read(path, {})
        if not s:
            return
        s['ok' if ok else 'fail'] = int(s.get('ok' if ok else 'fail') or 0) + 1
        s['last'] = _now()
        _write(path, s)


def set_enabled(sid, enabled):
    with _lock:
        if sid.startswith('b-'):
            stats = _builtin_stats()
            st = stats.setdefault(sid, {'ok': 0, 'fail': 0})
            st['enabled'] = bool(enabled)
            if enabled:
                st['fail'] = min(int(st.get('fail') or 0), int(st.get('ok') or 0))  # 重新启用：清掉导致自动停用的失败计数
            _write(os.path.join(SKILL_DIR, '_builtin.json'), stats)
            return True
        path = os.path.join(SKILL_DIR, sid + '.json')
        s = _read(path, {})
        if not s:
            raise ValueError('找不到这条技能。')
        s['enabled'] = bool(enabled)
        if enabled:
            s['fail'] = min(int(s.get('fail') or 0), int(s.get('ok') or 0))
        _write(path, s)
        return True


def delete_skill(sid):
    if sid.startswith('b-'):
        raise ValueError('内置技能不能删除，可以停用。')
    if not re.match(r'^l-[0-9a-f]{10}$', sid or ''):
        raise ValueError('技能编号不对。')
    with _lock:
        path = os.path.join(SKILL_DIR, sid + '.json')
        if os.path.exists(path):
            os.replace(path, path + '.deleted')  # 留一份，误删可以找回；不再被读取
            return True
    return False


def prompt_lines(widgets, host='', platform='', limit=14):
    """给模型看的技能清单：只列本页出现的控件用得上的。"""
    seen, lines = set(), []
    for w, lab in widgets:
        for s in match(w, host, lab, platform)[:2]:
            if s['id'] in seen:
                continue
            seen.add(s['id'])
            src = {'builtin': '内置', 'ai': 'AI 总结', 'human': '用户指导', 'demo': '用户演示'}.get(s.get('source'), '')
            stat = '，成功 %d 次' % s['ok'] if s.get('ok') else ''
            where = '（本站）' if s.get('host') else ''
            lines.append('- [%s] %s%s（适用：%s；%s%s）：%s' % (s['id'], s['name'], where, s.get('when') or s.get('widget'), src, stat, s.get('how') or ''))
            if len(lines) >= limit:
                return lines
    return lines


# ------------------------------------------------------------------ 经验备忘
def _memory():
    m = _read(MEMORY_FILE, {})
    if not isinstance(m.get('notes'), list):
        m = {'notes': [dict(n, id='n-%d' % i, created=_now(), hits=0) for i, n in enumerate(DEFAULT_NOTES, 1)], 'seeded': True}
    return m


def list_notes():
    with _lock:
        return _memory()['notes']


def notes_for(host='', platform=''):
    out = []
    for n in list_notes():
        if n.get('source') == 'ai' and GIVE_UP_RE.search(n.get('text') or ''):
            continue
        if n.get('scope') == 'global' or (n.get('scope') == 'platform' and n.get('key') == platform) or \
                (n.get('scope') == 'site' and _host_match(n.get('key'), host)):
            out.append(n)
    return out


def add_note(scope, key, text, source='ai'):
    text = _txt(text, 300)
    if scope not in ('global', 'platform', 'site') or not text:
        raise ValueError('备忘内容或范围不对。')
    if source == 'ai' and GIVE_UP_RE.search(text):
        raise ValueError('“请用户手动处理”不算网站的规律，没有记。')
    key = _txt(key, 80).lower() if scope == 'site' else _txt(key, 20)
    if scope != 'global' and not key:
        raise ValueError('请写明是哪个平台或网站。')
    with _lock:
        m = _memory()
        for n in m['notes']:
            if n.get('scope') == scope and n.get('key') == key and _similar(n.get('text'), text):
                n['hits'] = int(n.get('hits') or 0) + 1
                n['updated'] = _now()
                _write(MEMORY_FILE, m)
                return n
        n = {'id': 'n-%d%s' % (int(time.time()), hashlib.sha1(text.encode('utf-8')).hexdigest()[:4]), 'scope': scope, 'key': key, 'text': text,
             'source': source if source in ('ai', 'human', 'error') else 'ai', 'created': _now(), 'hits': 0}
        m['notes'].append(n)
        if len(m['notes']) > 400:
            m['notes'] = m['notes'][-400:]
        _write(MEMORY_FILE, m)
        return n


def delete_note(nid):
    with _lock:
        m = _memory()
        before = len(m['notes'])
        m['notes'] = [n for n in m['notes'] if n.get('id') != nid]
        if len(m['notes']) == before:
            return False
        _write(MEMORY_FILE, m)
        return True


def _similar(a, b):
    a = re.sub(r'[\s，。,.；;：:“”"\'（）()]', '', str(a or ''))
    b = re.sub(r'[\s，。,.；;：:“”"\'（）()]', '', str(b or ''))
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    sa, sb = set(a[i:i + 2] for i in range(len(a) - 1)), set(b[i:i + 2] for i in range(len(b) - 1))
    return len(sa & sb) / float(max(1, min(len(sa), len(sb)))) > 0.75
