# -*- coding: utf-8 -*-
"""网申助手的“同时填几份”：把排在前面的几个岗位各开一个专用浏览器窗口，每份一条“跑道”，独立开始 / 暂停 / 继续 / 停止。

这里只管“哪个岗位在哪个窗口、对应哪一份填写”；真正的填写、求助、规矩（绝不点提交等）都在 autofill.Session，没有第二套。

- 一条跑道 = 一个岗位 + 一个专用浏览器窗口 + 最多一份正在跑的 autofill.Session（自己的线程、自己的 CDP 连接）。
  跑道认的是**窗口**不是标签页：网站常在新标签页里打开申请表，开始 / 继续时取这个窗口里正显示的那个标签页。
- 跑道之间不共用状态；一条出错、停下或等人，不影响别的。以 strict 方式开始：自己的标签页关掉了就问人，绝不改去填别的页面。
- 打开窗口不调用模型、不改投递进度；点“开始”才会（autofill.start 把“未投递”改成“填写中”）。
- 跑道清单记在 data/autofill/batch.json（只有岗位ID 和窗口编号），刷新页面、重启程序后还在；
  重启后正在跑的填写本身不会恢复，要再点一次“开始”。
"""
import hashlib
import os
import re
import threading
import time
from urllib.parse import urlparse

import autofill as af
import cdp
import db

MAX_LANES = 5
LANE_FILE = os.path.join(af.DATA_DIR, 'batch.json')
_LANES = []
_lock = threading.RLock()        # 只护着清单本身，不在里面做慢操作
_open_lock = threading.Lock()    # 打开窗口一个一个来
_tabs_lock = threading.Lock()
_tabs = {'at': 0.0, 'list': [], 'running': False}
_loaded = False


class Lane(object):
    def __init__(self, job, target_id='', window=None, lid='', opened=0):
        self.id = lid or hashlib.sha1(os.urandom(16)).hexdigest()[:8]
        self.job, self.target_id, self.window = job, target_id, window
        self.pinned = False      # 用户手动指定过标签页
        self.sid = ''
        self.opened = opened or int(time.time())
        self.busy = threading.Lock()   # 同一条跑道的按钮一次只处理一个（连点两下“开始”不会开两份）

    def session(self):
        return af._SESSIONS.get(self.sid) if self.sid else None

    def active(self):
        s = self.session()
        return bool(s and s.state in af.ACTIVE)


# ------------------------------------------------------------------ 清单
def _save():
    af._write_json(LANE_FILE, {'lanes': [
        {'id': x.id, 'job': x.job['id'], 'target': x.target_id, 'window': x.window, 'opened': x.opened} for x in _LANES]})


def _load(store):
    global _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
        d = af._read_json(LANE_FILE, {})
        for e in (d.get('lanes') or [])[:MAX_LANES]:
            rec = store.get(str(e.get('job') or '')) if store and isinstance(e, dict) else None
            if rec is not None and not db.is_archived(rec) and re.match(r'^[0-9a-f]{8}$', str(e.get('id') or '')):
                _LANES.append(Lane(af.job_info(rec), str(e.get('target') or ''), e.get('window'), e['id'], e.get('opened') or 0))


def lane_targets():
    with _lock:
        return {x.target_id for x in _LANES if x.target_id}


def _lane(lid):
    with _lock:
        for x in _LANES:
            if x.id == lid:
                return x
    raise af.AutofillError('这一份已经移出了，请刷新页面。')


def _port():
    return af.load_settings()['browser_port']


def _tab_list(fresh=False):
    """专用浏览器里的标签页（带窗口编号）。页面每秒来问，缓存 2 秒；浏览器没开时返回空。"""
    with _tabs_lock:
        if not fresh and time.time() - _tabs['at'] < 2:
            return _tabs['list']
        try:
            _tabs['list'] = cdp.tabs(_port())
            _tabs['running'] = True
        except cdp.BrowserError:
            _tabs['running'] = bool(cdp.version(_port()))
            if not _tabs['running']:
                _tabs['list'] = []
        _tabs['at'] = time.time()
        return _tabs['list']


def _family(lane, tabs):
    """属于这条跑道的标签页：同一个窗口里的，或者从它的标签页点出来的（弹出的新窗口）。返回 [(点出来的层数, tab)]。"""
    by = {t['id']: t for t in tabs}
    with _lock:
        others = [x for x in _LANES if x is not lane]
    taken = {x.target_id for x in others if x.target_id} | {s.target_id for s in af.active_sessions() if s.sid != lane.sid}
    wins = {x.window for x in others if x.window is not None}
    out = []
    for t in tabs:
        if t['id'] in taken or not re.match(r'^https?://', t['url']):
            continue
        depth, cur, seen = 0, t, set()
        while cur and cur['id'] != lane.target_id and cur.get('opener') and cur['id'] not in seen:
            seen.add(cur['id'])
            depth, cur = depth + 1, by.get(cur['opener'])
        from_me = bool(cur and cur['id'] == lane.target_id)
        same_win = lane.window is not None and t.get('window') == lane.window
        if from_me or (same_win and t.get('window') not in wins):
            out.append((depth if from_me else 0, t))
    return out


def _resolve(lane):
    """这条跑道现在该填哪个标签页。找不到返回 None（窗口被关掉了）。"""
    fam = _family(lane, _tab_list(True))
    if not fam:
        return None
    mine = [t for _, t in fam if t['id'] == lane.target_id]
    if lane.pinned and mine:
        return mine[0]
    if len(fam) == 1:
        return fam[0][1]
    # 正在用的标签页开着“一直在前台”的模拟，总说自己可见；所以先看别的标签页里有没有正显示着的
    vis = [(d, i, t) for i, (d, t) in enumerate(fam) if t['id'] != lane.target_id and cdp.is_visible(t)]
    if vis:
        return max(vis, key=lambda x: (x[0], x[1]))[2]
    return mine[0] if mine else fam[-1][1]


def _use(lane, tab):
    with _lock:
        if lane.target_id != tab['id'] or lane.window != tab.get('window'):
            lane.target_id, lane.window = tab['id'], tab.get('window')
            _save()


# ------------------------------------------------------------------ 操作
def _new_window(url, slot):
    port = _port()
    tid = cdp.open_window(port, url)['id']
    tab = next((t for t in _tab_list(True) if t['id'] == tid), None)
    win = (tab or {}).get('window')
    if win is None:
        r = cdp.browser_call(port, [('Browser.getWindowForTarget', {'targetId': tid})])[0]
        win = (r or {}).get('windowId')
    if win is not None:  # 错开摆放，每个窗口都露出标题栏，方便认
        cdp.browser_call(port, [('Browser.setWindowBounds', {'windowId': win, 'bounds': {
            'left': 40 + slot * 46, 'top': 40 + slot * 34, 'width': 1280, 'height': 860}})])
    return tid, win


def open_jobs(store, ids):
    if not isinstance(ids, list) or not ids:
        raise af.AutofillError('先勾选要投的岗位。')
    ids = list(dict.fromkeys(str(x or '').strip() for x in ids))
    if not all(re.match(r'^[A-Za-z]\w{1,20}$', x) for x in ids):
        raise af.AutofillError('岗位ID 不对。')
    opened, failed = [], []
    with _open_lock:
        with _lock:  # 已经填完并确认过的跑道自动让位
            for x in [x for x in _LANES if (x.session() and x.session().state == 'finished' and not x.session().pending)]:
                _LANES.remove(x)
        blank = []
        if not cdp.version(_port()):
            cdp.launch('', port=_port(), browser_path=af.load_settings()['browser_path'])
            blank = [p['id'] for p in cdp.pages(_port()) if not re.match(r'^https?://', p['url'])]
        for jid in ids:
            rec = store.get(jid)
            unit = (rec or {}).get('单位名称') or jid
            url = str((rec or {}).get('投递网址') or '').strip()
            with _lock:
                n, dup = len(_LANES), any(x.job['id'] == jid for x in _LANES)
                used = {getattr(x, 'slot', 0) for x in _LANES}
            why = ''
            if rec is None or db.is_archived(rec):
                why = '找不到这个岗位，或已清退'
            elif dup:
                why = '已经在下面了'
            elif n >= MAX_LANES:
                why = '最多同时 %d 份，先移出一份' % MAX_LANES
            elif not re.match(r'^https?://[^\s]+$', url):
                why = '没有可以打开的投递网址（现在是：%s），请先改网址' % (url[:40] or '空')
            elif any((s.job or {}).get('id') == jid for s in af.active_sessions()):
                why = '已经在“单独填一份”里填了'
            if not why:
                slot = min(set(range(MAX_LANES)) - used)
                try:
                    tid, win = _new_window(url, slot)
                except cdp.BrowserError as e:
                    why = str(e)
            if why:
                failed.append({'id': jid, 'unit': unit, 'message': why})
                continue
            lane = Lane(af.job_info(rec), tid, win)
            lane.slot = slot
            with _lock:
                _LANES.append(lane)
                _save()
            opened.append(jid)
        if blank and opened:
            cdp.browser_call(_port(), [('Target.closeTarget', {'targetId': t}) for t in blank])
    return {'opened': opened, 'failed': failed}


def start(store, lane, platform=''):
    if lane.active():
        raise af.AutofillError('这一份已经在填了。')
    tab = _resolve(lane)
    if not tab:
        raise af.AutofillError('%s 的窗口已经关掉了，点“重新打开窗口”。' % lane.job['unit'])
    _use(lane, tab)
    prev = lane.session()
    st = af.start(store, lane.job['id'], platform, tab['id'], strict=True, resume_from=prev.sid if prev and prev.state in ('stopped', 'error') else '')
    lane.sid = st['sid']


def control(lane, cmd, data):
    s = lane.session()
    if not s or s.state not in af.ACTIVE:
        raise af.AutofillError('这一份现在没有在填。')
    if cmd in ('resume', 'retry', 'hint', 'option', 'approve') and s.state in ('waiting', 'paused'):
        # 你可能已经登录 / 点进了新的标签页：继续之前先换到这个窗口里正显示的那个
        tab = _resolve(lane)
        if not tab:
            raise af.AutofillError('%s 的窗口已经关掉了，先点“重新打开窗口”，登录并进到填写页再继续。' % lane.job['unit'])
        if tab['id'] != s.target_id or not (s.page and s.page.alive):
            af.attach(tab['id'], s.sid)
        _use(lane, tab)
    af.control(cmd, data, s.sid)


def reopen(store, lane):
    s = lane.session()
    if s and s.state in ('starting', 'running'):
        raise af.AutofillError('正在填写，先暂停再重新打开窗口。')
    rec = store.get(lane.job['id'])
    url = str((rec or {}).get('投递网址') or lane.job.get('url') or '')
    if not cdp.version(_port()):
        cdp.launch('', port=_port(), browser_path=af.load_settings()['browser_path'])
    with _open_lock:
        tid, win = _new_window(url, getattr(lane, 'slot', 0))
    with _lock:
        lane.target_id, lane.window, lane.pinned = tid, win, False
        _save()


def remove(lane, close_window=False):
    s = lane.session()
    if s and s.state in af.ACTIVE:
        s.control('stop')
        end = time.time() + 5
        while time.time() < end and s.state in af.ACTIVE:
            time.sleep(0.1)
        if s.state in af.ACTIVE:
            raise af.AutofillError('这一份还在停止中，等几秒再移出。')
    if close_window:
        fam = [t['id'] for _, t in _family(lane, _tab_list(True))]
        with _lock:
            last = len(_tabs['list']) <= len(fam)
        if fam and not last:   # 不关掉最后一个窗口，免得整个专用浏览器跟着退出
            cdp.browser_call(_port(), [('Target.closeTarget', {'targetId': t}) for t in fam])
    with _lock:
        if lane in _LANES:
            _LANES.remove(lane)
        _save()


# ------------------------------------------------------------------ 给页面看
KEEP = ('state', 'sid', 'pausing', 'stopping', 'error', 'platform', 'resume_platform', 'page', 'steps', 'max_steps', 'plan', 'human', 'review',
        'final_issues', 'pending', 'summary', 'status_change', 'done_result', 'elapsed')


def _host(u):
    return (urlparse(str(u or '')).hostname or '').lower()


def view(lane, tabs):
    s = lane.session()
    fam = [t for _, t in _family(lane, tabs)]
    out = {'id': lane.id, 'job': lane.job, 'window': bool(fam), 'run': None}
    if s:
        lane_target = s.target_id if s.state in af.ACTIVE else lane.target_id
        if lane_target and lane_target != lane.target_id:   # 填写途中点出了新标签页
            t = next((t for t in tabs if t['id'] == lane_target), None)
            if t:
                _use(lane, t)
        snap = s.snapshot()
        out['run'] = {k: snap[k] for k in KEEP}
        lv = snap['live']
        out['run']['live'] = dict({k: lv[k] for k in ('label', 'phase', 'elapsed', 'idle', 'state')}, tail=str(lv['answer'] or lv['think'] or '')[-160:]) if lv else None
        out['run']['log'] = snap['log'][-40:]
    out['state'] = s.state if s else ('ready' if fam else 'closed')
    out['target'] = lane.target_id
    out['tabs'] = [{'id': t['id'], 'title': af._txt(t['title'], 50) or af._txt(t['url'], 50)} for t in fam] if len(fam) > 1 else []
    return out


def state(store):
    _load(store)
    with _lock:
        lanes = list(_LANES)
    tabs = _tab_list() if lanes else []
    out = [view(x, tabs) for x in lanes]
    for a, x in zip(out, lanes):   # 同一个网站共用一个登录和在线简历，两份同时改会互相覆盖
        h = _host(a['run']['page']['url'] if a['run'] and a['run']['page']['url'] else x.job.get('url'))
        a['same_site'] = [y.job['unit'] for y in lanes if y is not x and h and _host(y.job.get('url')) == h]
    return {'lanes': out, 'max': MAX_LANES, 'signature': store.signature() if store else ''}


def handle(store, op, body):
    _load(store)
    extra = {}
    if op == 'state':
        return state(store)
    if op == 'open':
        extra = open_jobs(store, body.get('ids'))
    else:
        lane = _lane(str(body.get('lane') or ''))
        if not lane.busy.acquire(False):
            raise af.AutofillError('上一个操作还没完成，稍等一下。')
        try:
            if op == 'start':
                start(store, lane, str(body.get('platform') or ''))
            elif op == 'control':
                control(lane, str(body.get('cmd') or ''), {'text': body.get('text') or '', 'value': body.get('value') or ''})
            elif op == 'complete':
                s = lane.session()
                if not s:
                    raise af.AutofillError('这一份没有等待确认的结果。')
                af.complete(store, body.get('set_status') is True, s.sid)
            elif op == 'front':
                tab = _resolve(lane)
                if not tab:
                    raise af.AutofillError('这个窗口已经关掉了，点“重新打开窗口”。')
                p = cdp.Page(_port(), tab)
                try:
                    p.bring_to_front()
                finally:
                    p.close()
            elif op == 'reopen':
                reopen(store, lane)
            elif op == 'tab':
                tab = next((t for _, t in _family(lane, _tab_list(True)) if t['id'] == str(body.get('target') or '')), None)
                if not tab:
                    raise af.AutofillError('这个标签页已经关掉了。')
                s = lane.session()
                if s and s.state in af.ACTIVE:
                    af.attach(tab['id'], s.sid)
                _use(lane, tab)
                lane.pinned = True
            elif op == 'remove':
                remove(lane, body.get('close_window') is True)
            else:
                raise af.AutofillError('找不到这个操作。')
        finally:
            lane.busy.release()
    return dict(state(store), **extra)
