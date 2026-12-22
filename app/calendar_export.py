# -*- coding: utf-8 -*-
"""把确认过的笔试 / 面试日程写入日历。

- macOS：通过系统日历接口（EventKit，见 native/cal.m）写进 **iCloud 账户**下的指定日历
  （默认“求职”，iCloud 里没有就在 iCloud 里新建），由系统自己同步到 iPhone / iPad。绝不写进“我的 Mac”本机日历；
  这台 Mac 没开 iCloud 日历时直接报错，不会退回本机。
  第一次使用时系统会问是否允许“终端”访问日历，需要选“允许完全访问”（要读已有日历才能找到 iCloud、替换改期的日程）。
  不需要任何账号密码，也不读取邮箱。
- 任何系统：都可以下载 .ics 文件，双击即可加入日历（手机上也能用）。
- 同一场（单位 + 岗位 + 类型 + 轮次）再次导入时，默认替换上一次写入的那条，用于改期。
"""
import datetime
import hashlib
import json
import os
import platform
import re
import subprocess
import tempfile
import threading

import exam_events
import paths

LOG_FILE = paths.data('calendar_log.json')
_lock = threading.Lock()
DEFAULT_MINUTES = {'笔试': 120, '测评': 60, 'AI面试': 45, '面试': 60, '宣讲会': 90, '材料提交': 60, '其他': 60}
DEFAULT_ALARMS = {'timed': [1440, 120, 30], 'allday': [240, -540], 'deadline': [1440, 360, 60]}

class CalendarError(ValueError):
    pass


def _alarms(raw, kind):
    if raw is None or raw == '':
        return list(DEFAULT_ALARMS[kind])
    if isinstance(raw, str):
        raw = [x for x in re.split(r'[,，\s]+', raw) if x]
    out = []
    for v in raw:
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise CalendarError('提醒要填“提前多少分钟”的数字，用逗号分隔。') from None
        if not -1440 <= n <= 43200:
            raise CalendarError('提醒时间超出范围（最多提前 30 天）。')
        if n not in out:
            out.append(n)
    return out[:5]


def build(e, alarms=None, today=None):
    """把一条已确认的日程变成可写入日历的结构。有阻断问题时抛 CalendarError。"""
    ev, issues, blocking = exam_events.check_event(e, today)
    if blocking:
        raise CalendarError('%s：%s' % (ev.get('单位') or '这条日程', '；'.join(blocking)))
    d = datetime.date.fromisoformat(ev['日期'])
    kind = 'timed'
    if ev['开始']:
        h, m = map(int, ev['开始'].split(':'))
        start = datetime.datetime(d.year, d.month, d.day, h, m)
        if ev['结束'] and ev['结束'] > ev['开始']:
            h2, m2 = map(int, ev['结束'].split(':'))
            end = datetime.datetime(d.year, d.month, d.day, h2, m2)
        else:
            end = start + datetime.timedelta(minutes=DEFAULT_MINUTES.get(ev['类型'], 60))
        allday = False
    elif ev['限时任务'] and ev['结束'] and not ev['全天']:
        h2, m2 = map(int, ev['结束'].split(':'))
        end = datetime.datetime(d.year, d.month, d.day, h2, m2)
        start = end - datetime.timedelta(hours=1)
        allday = False
        kind = 'deadline'
    else:
        start = datetime.datetime(d.year, d.month, d.day)
        end = start
        allday = True
        kind = 'allday'
    label = ev['类型'] if kind != 'deadline' else ev['类型'] + '截止'
    title = '【%s】%s' % (label, ev['单位'])
    if ev['岗位']:
        title += '·' + ev['岗位']
    if ev['轮次']:
        title += ' ' + ev['轮次']
    if ev['形式']:
        title += '（%s）' % ev['形式']
    loc = ev['地点或链接']
    link = ''
    m = re.search(r'https?://\S+', loc)
    if m:
        link = m.group(0).rstrip('，。；;,)）')
    notes = []
    for k, name in (('地点或链接', '地点/链接'), ('平台', '平台'), ('携带材料', '携带材料'), ('备注', '备注'), ('原文依据', '通知原文')):
        if ev[k]:
            notes.append('%s：%s' % (name, ev[k]))
    if issues:
        notes.append('待核对：' + '；'.join(issues))
    notes.append('由投递台于 %s 导入' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M'))
    key = hashlib.sha1('|'.join([ev['单位'], ev['岗位'], ev['类型'], ev['轮次']]).encode('utf-8')).hexdigest()[:20]
    return {'title': title[:200], 'start': start, 'end': end, 'allday': allday, 'location': '' if link and loc == link else loc[:300],
            'url': link[:1000], 'notes': '\n'.join(notes)[:3000], 'alarms': _alarms(alarms, kind), 'key': key, 'event': ev,
            'issues': issues}


# ------------------------------------------------------------ ICS
def _esc(s):
    return str(s).replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\r\n', '\\n').replace('\n', '\\n')


def _fold(line):
    raw = line.encode('utf-8')
    if len(raw) <= 75:
        return line
    out, cur = [], b''
    for ch in line:
        b = ch.encode('utf-8')
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode('utf-8'))
            cur = b
        else:
            cur += b
    out.append(cur.decode('utf-8'))
    return '\r\n '.join(out)


def make_ics(items):
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//toudi-desk//exam//CN', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH',
             'BEGIN:VTIMEZONE', 'TZID:Asia/Shanghai', 'BEGIN:STANDARD', 'DTSTART:19700101T000000', 'TZOFFSETFROM:+0800',
             'TZOFFSETTO:+0800', 'TZNAME:CST', 'END:STANDARD', 'END:VTIMEZONE']
    for it in items:
        lines += ['BEGIN:VEVENT', 'UID:%s@toudi-desk' % it['key'], 'DTSTAMP:' + now, 'SEQUENCE:%d' % (int(datetime.datetime.now().timestamp()) % 100000000)]
        if it['allday']:
            lines.append('DTSTART;VALUE=DATE:' + it['start'].strftime('%Y%m%d'))
            lines.append('DTEND;VALUE=DATE:' + (it['start'] + datetime.timedelta(days=1)).strftime('%Y%m%d'))
        else:
            lines.append('DTSTART;TZID=Asia/Shanghai:' + it['start'].strftime('%Y%m%dT%H%M%S'))
            lines.append('DTEND;TZID=Asia/Shanghai:' + it['end'].strftime('%Y%m%dT%H%M%S'))
        lines.append('SUMMARY:' + _esc(it['title']))
        if it['location']:
            lines.append('LOCATION:' + _esc(it['location']))
        if it['url']:
            lines.append('URL:' + it['url'])
        lines.append('DESCRIPTION:' + _esc(it['notes']))
        for a in it['alarms']:
            lines += ['BEGIN:VALARM', 'ACTION:DISPLAY', 'DESCRIPTION:' + _esc(it['title']),
                      'TRIGGER:%sPT%dM' % ('-' if a >= 0 else '', abs(a)), 'END:VALARM']
        lines.append('END:VEVENT')
    lines.append('END:VCALENDAR')
    return '\r\n'.join(_fold(x) for x in lines) + '\r\n'


# ------------------------------------------------------------ macOS 日历
def _load_log():
    try:
        with open(LOG_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_log(data):
    os.makedirs(paths.DATA, exist_ok=True)
    tmp = LOG_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, LOG_FILE)


def mac_available():
    return platform.system() == 'Darwin'


_DENIED = ('系统没有允许本程序访问日历。请到 系统设置 → 隐私与安全性 → 日历，把启动本程序的“终端”设为“完全访问”，'
           '然后重试。（只给“仅添加”不够：要读已有日历才能找到 iCloud 账户、替换改期的日程。）')


def _clean_name(calendar):
    return re.sub(r'[\r\n]+', ' ', str(calendar or '求职')).strip()[:60] or '求职'


def _run_helper(request, timeout=150):
    """调用 EventKit 组件，返回它的 JSON 结果。测试里会替换这个函数。"""
    import local_vision
    try:
        binary = local_vision._helper('cal.m')
    except local_vision.VisionUnavailable as e:
        raise CalendarError(str(e) + ' 也可以改用“下载 .ics”。') from None
    with tempfile.NamedTemporaryFile('w', suffix='.json', encoding='utf-8') as f:
        json.dump(request, f, ensure_ascii=False)
        f.flush()
        try:
            p = subprocess.run([binary, f.name], capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise CalendarError('日历没有响应（可能在等你点“允许”）。请查看是否有系统弹窗，然后重试。') from None
        except OSError:
            raise CalendarError('无法启动日历组件，请改用“下载 .ics”。') from None
    try:
        out = json.loads(p.stdout.decode('utf-8'))
        if not isinstance(out, dict):
            raise ValueError
    except ValueError:
        raise CalendarError('日历组件异常退出：' + (p.stderr.decode('utf-8', errors='replace').strip()[-300:] or '没有返回结果')) from None
    return out


def _explain(out):
    """把组件返回的失败代码变成给人看的话。"""
    code, detail = out.get('code'), str(out.get('detail') or '')
    if code == 'denied':
        return _DENIED
    if code == 'no_icloud':
        names = '、'.join(str(s.get('title')) for s in out.get('sources') or [] if isinstance(s, dict) and s.get('title'))
        return ('这台 Mac 的“日历”里没有 iCloud 账户，所以没有写入（不会退回本机日历）。请到 系统设置 → 你的 Apple 账户 → iCloud，'
                '打开“日历”（iCloud 日历），等“日历”App 里出现 iCloud 分组后重试。' + ('当前日历账户：%s。' % names if names else ''))
    if code == 'create_failed':
        return '没能在 iCloud 里新建日历：%s。可以先在“日历”App 的 iCloud 分组下手动建一个同名日历再重试。' % (detail or '原因未知')
    if code == 'save_failed':
        return '写入失败：' + (detail or '原因未知')
    if code == 'bad_item':
        return '这条日程的数据不完整，没有写入。'
    return '日历组件返回了无法识别的结果：%s %s' % (code, detail[:200])


def _old_ref(entry):
    """上一次写入留下的线索：各种标识 + 标题和开始时间（标识失效时按后者找）。"""
    ids = [str(entry.get(k)) for k in ('id', 'ext', 'uid') if entry.get(k)]
    start = None
    try:
        t = datetime.datetime.strptime(str(entry.get('start') or ''), '%Y-%m-%d %H:%M')
        start = [t.year, t.month, t.day, t.hour, t.minute]
    except ValueError:
        pass
    return {'ids': ids, 'title': str(entry.get('title') or ''), 'start': start}


def _parts(t):
    return [t.year, t.month, t.day, t.hour, t.minute]


def calendar_status(calendar='求职'):
    """只检查不写入：有没有 iCloud 账户、里面有没有这个日历。"""
    if not mac_available():
        raise CalendarError('直接写入日历需要 macOS。请改用“下载 .ics”。')
    calendar = _clean_name(calendar)
    with _lock:
        out = _run_helper({'op': 'status', 'calendar': calendar})
    if not out.get('ok'):
        raise CalendarError(_explain(out))
    elsewhere = [str(x) for x in out.get('elsewhere') or [] if x]
    msg = 'iCloud 账户可用。' + ('日历“%s”已在 iCloud 里。' % calendar if out.get('exists')
                              else 'iCloud 里还没有日历“%s”，第一次写入时会在 iCloud 里新建。' % calendar)
    if elsewhere:
        msg += '另外“%s”里也有一个同名日历，本程序不会往那里写。' % '、'.join(elsewhere)
    return {'ok': True, 'account': out.get('account') or 'iCloud', 'calendar': calendar, 'exists': bool(out.get('exists')),
            'elsewhere': elsewhere, 'message': msg}


def add_to_mac_calendar(items, calendar='求职', replace=True):
    """逐条写入 iCloud 账户下的日历。返回 [{title, ok, replaced, message}]；单条失败不影响其他条。

    整体性的问题（没授权、没有 iCloud 账户、组件编译不了）抛 CalendarError，一条都不写。
    """
    if not mac_available():
        raise CalendarError('直接写入日历需要 macOS。请改用“下载 .ics”。')
    calendar = _clean_name(calendar)
    with _lock:
        log = _load_log()
        req_items = []
        for it in items:
            old = log.get(it['key']) if replace else None
            req_items.append({'title': it['title'], 'start': _parts(it['start']), 'end': _parts(it['end']), 'allday': bool(it['allday']),
                              'location': it['location'], 'notes': it['notes'], 'url': it['url'], 'alarms': list(it['alarms']),
                              'old': _old_ref(old) if old else None})
        out = _run_helper({'op': 'add', 'calendar': calendar, 'items': req_items})
        if not out.get('ok'):
            raise CalendarError(_explain(out))
        raw = out.get('results') if isinstance(out.get('results'), list) else []
        where = 'iCloud·' + calendar
        now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
        results = []
        for i, it in enumerate(items):
            r = raw[i] if i < len(raw) and isinstance(raw[i], dict) else {'ok': False, 'code': 'bad_item'}
            if not r.get('ok'):
                results.append({'title': it['title'], 'ok': False, 'message': _explain(r)})
                continue
            replaced = bool(r.get('replaced'))
            log[it['key']] = {'id': r.get('id') or '', 'ext': r.get('ext') or '', 'calendar': calendar, 'account': 'iCloud',
                              'title': it['title'], 'start': it['start'].strftime('%Y-%m-%d %H:%M'), 'saved': now}
            when = it['start'].strftime('%m-%d') + ('' if it['allday'] else it['start'].strftime(' %H:%M'))
            text = '已替换上次导入的同一场日程' if replaced else '已写入'
            results.append({'title': it['title'], 'ok': True, 'replaced': replaced, 'message': '%s（%s，%s）' % (text, where, when)})
        notes = []
        if out.get('created'):
            notes.append('已在 iCloud 里新建日历“%s”。' % calendar)
        elsewhere = [str(x) for x in out.get('elsewhere') or [] if x]
        if elsewhere:
            notes.append('“%s”里还有一个同名日历“%s”，本程序不会往那里写。'
                         % ('、'.join(elsewhere), calendar))
        try:
            _save_log(log)
        except OSError:
            notes.append('写入成功，但没能保存记录文件 calendar_log.json，下次改期时可能不会自动替换。')
    if results and notes:
        results[0]['notes'] = notes
    return results


def previously_imported(items):
    log = _load_log()
    return {it['key']: log[it['key']] for it in items if it['key'] in log}
