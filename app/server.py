# -*- coding: utf-8 -*-
"""投递台 · 本地服务

双击 start_mac.command 启动，会自动打开浏览器。只监听本机 127.0.0.1，别的设备访问不到。
关掉终端窗口 = 退出。

安全：校验 Host（防 DNS 重绑定）；所有 POST 都要求自定义请求头，Origin 存在时必须是本机（防跨站请求）；
涉及密钥、花钱、改数据的接口都走 POST。
"""
import os
import sys
sys.dont_write_bytecode = True  # 不生成 __pycache__
import json
import re
import time
import socket
import threading
import webbrowser
import traceback

try:  # 老控制台遇到打印不了的字符时不要崩
    sys.stdout.reconfigure(errors='replace')
    sys.stderr.reconfigure(errors='replace')
except Exception:
    pass

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from urllib.parse import urlparse, parse_qs, unquote  # noqa: E402

import paths  # noqa: E402

try:
    import db  # noqa: E402
except ImportError as e:
    print('启动失败：缺少组件（%s）。请确认 vendor 文件夹完整。' % e)
    input('按回车键退出...')
    sys.exit(1)

APP_NAME = 'toudi-desk'
PAGES = {'/': 'library.html', '/hub': 'hub.html', '/tools': 'tools.html', '/finder': 'finder.html', '/autofill': 'autofill.html', '/batch': 'batch.html',
         '/resume': 'resume.html'}
STATIC = {'.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8'}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
STORE = None
PORT = None
IMPORTER = None


def _json_default(o):
    return str(o)


def _file_arg(body, what='文件'):
    import base64
    try:
        return base64.b64decode(str(body.get('data') or '').split(',', 1)[-1], validate=True)
    except Exception:
        raise ValueError('%s没有读完整，请重新选择。' % what)


class Handler(BaseHTTPRequestHandler):
    server_version = 'ToudiDesk/1.0'

    def log_message(self, fmt, *args):  # 安静一点
        pass

    # ---------------- 工具
    def _host_ok(self):
        host = (self.headers.get('Host') or '').strip().lower()
        return host in ('127.0.0.1:%s' % PORT, 'localhost:%s' % PORT)

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, default=_json_default).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if ctype.startswith('text/html'):
            self.send_header('Content-Security-Policy', CSP)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _read_json(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 24 * 1024 * 1024:
            raise ValueError('一次提交的内容太大了，请减少图片或文件。')
        if n <= 0:
            return {}
        try:
            v = json.loads(self.rfile.read(n).decode('utf-8'))
        except ValueError:
            return {}
        return v if isinstance(v, dict) else {}

    def _err(self, e):
        traceback.print_exc()
        if isinstance(e, db.DataFileError):
            return self._send(503, {'ok': False, 'error': 'data_file', 'message': str(e)})
        if isinstance(e, db.FileLocked):
            return self._send(423, {'ok': False, 'error': 'locked', 'message': '表格正被 Excel/WPS 占用'})
        return self._send(500, {'ok': False, 'error': 'server', 'message': '%s: %s' % (type(e).__name__, e)})

    def _file(self, name, ctype):
        with open(os.path.join(paths.WEB, name), 'rb') as f:
            return self._send(200, f.read(), ctype)

    # ---------------- GET（只读）
    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {'ok': False})
        u = urlparse(self.path)
        path = u.path
        try:
            if path in PAGES:
                return self._file(PAGES[path], 'text/html; charset=utf-8')
            m = re.match(r'^/([a-z_]{1,30})(\.js|\.css)$', path)   # 只有 web/ 里的脚本和样式，拼不出别的路径
            if m and os.path.isfile(os.path.join(paths.WEB, path[1:])):
                return self._file(path[1:], STATIC[m.group(2)])
            if path == '/api/ping':
                return self._send(200, {'app': APP_NAME, 'port': PORT})
            if path == '/api/version':
                with STORE.lock:
                    sig = STORE.signature()
                    st = STORE.status()
                return self._send(200, {'signature': sig, 'status': st})
            if path == '/api/jobs':
                snap = STORE.snapshot()
                snap['config'] = {k: STORE.cfg.get(k) for k in ('statuses', 'intents', 'submitted_statuses')}
                snap['today'] = time.strftime('%Y-%m-%d')
                return self._send(200, snap)
            if path == '/api/history':
                q = parse_qs(u.query)
                return self._send(200, {'items': STORE.history((q.get('id') or [''])[0])})
            return self._send(404, {'ok': False, 'error': 'not_found'})
        except Exception as e:
            return self._err(e)

    # ---------------- 各工具接口（返回可序列化对象；出错抛 ValueError）
    def _tool(self, path, body):
        for prefix, fn in (('/api/finder/', self._finder), ('/api/autofill/', self._autofill), ('/api/library/', self._library),
                           ('/api/ai/', self._ai), ('/api/resume/', self._resume), ('/api/privacy/', self._privacy), ('/api/exam/', self._exam),
                           ('/api/archive/', self._archive)):
            if path.startswith(prefix):
                return fn(path[len(prefix):], body)
        if path == '/api/setup/status':
            return self._setup()
        if path == '/api/import/preview':
            return IMPORTER.preview(body.get('rows'), who=body.get('source') or '导入')
        if path == '/api/import/apply':
            return IMPORTER.apply(body.get('token'))
        if path == '/api/intake/recruit':
            import intake
            return intake.recognize(body.get('text'), body.get('urls'), body.get('images'), body.get('client_qr'), use_ai=body.get('use_ai', True))
        if path == '/api/intake/qr':
            import intake
            return intake.qr_only(body.get('images'))
        raise ValueError('找不到这个操作。')

    def _setup(self):
        """首次使用要做的几步，做到哪了。"""
        import ai_providers
        import cdp
        import job_finder as jf
        import privacy
        import resume
        st = jf.load_settings()
        try:
            browser = cdp.find_browser('')[0]
        except cdp.BrowserError:
            browser = ''
        info = ai_providers.pipeline_info(True)
        return {'ai': {'ok': info['configured'], 'name': info['name'], 'missing': info['missing']},
                'resume': {'ok': bool(resume.load_resume(resume.MAIN)), 'rules': bool(resume.load_rules())},
                'target': {'ok': bool(st.get('target')), 'text': st.get('target') or '', 'paths': len(st['paths'])},
                'campus': {'n': len((st.get('campus') or {}).get('sites') or [])},
                'browser': {'ok': bool(browser), 'name': browser},
                'jobs': sum(1 for r in STORE.load() if not db.is_archived(r)), 'privacy': privacy.status()}

    # ---------------- 隐私脱敏开关
    def _privacy(self, op, body):
        import privacy
        if op == 'status':
            return privacy.status()
        if op == 'on':
            return privacy.turn_on()
        if op == 'off':
            return privacy.turn_off(body.get('phrase'))
        if op == 'ack':
            return privacy.ack()
        if op == 'snooze':
            return privacy.snooze(body.get('phrase'))
        raise ValueError('找不到这个操作。')

    # ---------------- 我的简历
    def _resume(self, op, body):
        import resume
        platform = str(body.get('platform') or resume.MAIN)
        if op == 'list':
            return {'resumes': resume.list_resumes(), 'main': resume.MAIN, 'template': resume.TEMPLATE, 'rules': resume.load_rules(),
                    'rules_example': resume.RULES_EXAMPLE, 'rules_limit': resume.RULES_LIMIT}
        if op == 'get':
            if platform not in resume.PLATFORMS:
                raise ValueError('不认识的平台。')
            return {'platform': platform, 'text': resume.load_resume(platform), 'info': resume.resume_info(platform)}
        if op == 'save':
            return resume.save_resume(platform, body.get('text'))
        if op == 'extract':
            return {'text': resume.extract(body.get('filename'), _file_arg(body))}
        if op == 'organize':
            return resume.organize(body.get('text'))
        if op == 'masked':   # 给用户看：发给 AI 的是什么样子
            m = resume.Masker(str(body.get('text') or '')[:120000])
            return {'text': m.mask(str(body.get('text') or '')[:120000]), 'count': len(m.tokens)}
        if op == 'rules':
            return resume.save_rules(body.get('text'))
        raise ValueError('找不到这个操作。')

    # ---------------- 岗位库
    def _library(self, op, body):
        if op == 'set-url':
            jid = str(body.get('id') or '').strip()
            url = re.sub(r'\s+', '', str(body.get('url') or ''))
            if not re.match(r'^[A-Za-z]\w{1,20}$', jid):
                raise ValueError('岗位ID 不对。')
            if len(url) > 2000:
                raise ValueError('网址太长了。')
            if url and not re.match(r'^https?://[^\s/$.?#][^\s]*$', url, re.I) and not re.match(r'^mailto:|^[^@\s]+@[^@\s]+\.[a-z]{2,}$', url, re.I):
                raise ValueError('网址要以 http:// 或 https:// 开头（邮箱投递可以直接填邮箱地址）。')
            with STORE.lock:
                STORE._records = None
                rec = STORE.get(jid)
                if rec is None:
                    raise ValueError('找不到这个岗位（%s）。' % jid)
                old = str(rec.get('投递网址') or '')
                if body.get('old') is not None and str(body.get('old')) != old:
                    raise ValueError('这条的投递网址刚被改过（现在是：%s），请刷新后再改。' % (old[:80] or '空'))
                if url == old:
                    return {'ok': True, 'changed': False, 'url': url}
                STORE.upsert_data([{'岗位ID': jid, '投递网址': url}], who='手动改网址')
            return {'ok': True, 'changed': True, 'url': url, 'old': old, 'record': STORE.get(jid)}
        # ---- 批量操作：勾选的岗位一起改“意向”（加关注 / 不考虑 / 清除）。清退走 /api/archive/
        if op == 'batch-intent':
            raw = body.get('ids')
            if not isinstance(raw, list) or not 1 <= len(raw) <= 3000:
                raise ValueError('请先勾选岗位。')
            intent = str(body.get('intent') or '').strip()
            if intent and intent not in (STORE.cfg.get('intents') or []):
                raise ValueError('星标只能是：%s，或者清除。' % '、'.join(STORE.cfg.get('intents') or []))
            ids = []
            for jid in raw:
                jid = str(jid or '').strip()
                if not re.match(r'^[A-Za-z]\w{1,20}$', jid):
                    raise ValueError('岗位ID 不对：%s' % jid[:30])
                ids.append(jid)
            return STORE.save_tracking_many([{'id': j, 'fields': {'意向': intent}} for j in ids],
                                            who='批量操作')
        # ---- 紧迫程度（闪电）：urgency 为空 = 恢复按截止时间自动判断
        if op == 'batch-urgency':
            raw = body.get('ids')
            if not isinstance(raw, list) or not 1 <= len(raw) <= 3000 or not all(re.match(r'^[A-Za-z]\w{1,20}$', str(j or '')) for j in raw):
                raise ValueError('请先勾选岗位。')
            urg = str(body.get('urgency') or '').strip()
            if urg and urg not in db.URGENCY_VALUES:
                raise ValueError('紧迫程度只能是：%s，或者恢复自动。' % '、'.join(db.URGENCY_VALUES))
            return STORE.save_tracking_many([{'id': str(j), 'fields': {'紧迫程度': urg}} for j in raw],
                                            who='标紧迫')
        # ---- 人工核对截止时间：写原表的“投递截止时间”，并清掉手动闪电，让它按新日期自动判断
        if op == 'set-deadline':
            import datetime
            jid = str(body.get('id') or '').strip()
            if not re.match(r'^[A-Za-z]\w{1,20}$', jid):
                raise ValueError('岗位ID 不对。')
            try:
                day = datetime.date.fromisoformat(str(body.get('date') or '').strip())
            except ValueError:
                raise ValueError('请选一个截止日期。')
            if not 2020 <= day.year <= 2035:
                raise ValueError('截止日期的年份不对。')
            with STORE.lock:
                STORE._records = None
                rec = STORE.get(jid)
                if rec is None:
                    raise ValueError('找不到这个岗位（%s）。' % jid)
                old = str(rec.get('投递截止时间') or '')
                if body.get('old') is not None and str(body.get('old')) != old:
                    raise ValueError('这条的截止时间刚被改过（现在是：%s），请刷新后再改。' % (old[:40] or '空'))
                text = '%d年%d月%d日' % (day.year, day.month, day.day)
                STORE.upsert_data([{'岗位ID': jid, '投递截止时间': text}], who='核对截止')
                if (STORE.get(jid) or {}).get('紧迫程度'):
                    STORE.save_tracking(jid, {'紧迫程度': ''})
            return {'ok': True, 'deadline': text, 'old': old}
        raise ValueError('找不到这个操作。')

    # ---------------- AI 设置、岗位评估
    def _ai(self, op, body):
        import ai_providers
        import job_eval
        import live
        if op == 'live':  # 页面每秒来取一次实时进度：只读内存，不碰文件
            v = body.get('ids')
            return live.get([str(x)[:60] for x in v][:50] if isinstance(v, list) else [])
        if op == 'open-in':   # 换个浏览器打开当前页面（只允许本程序自己的页面）
            choice = str(body.get('browser') or '').lower()
            page = str(body.get('page') or '/hub')
            if choice not in BROWSERS:
                raise ValueError('不支持这个浏览器。')
            if page.split('#', 1)[0] not in PAGES or len(page) > 60 or not re.match(r'^/[a-z]*(#[a-z]+)?$', page):
                raise ValueError('只能打开投递台自己的页面。')
            used = open_url('http://127.0.0.1:%d%s' % (PORT, page), choice)
            ok = used == BROWSERS[choice][0]
            return {'ok': ok, 'used': used, 'message': '已在 %s 里打开。' % used if ok else
                    '没能用 %s 打开（可能没有安装），已改用%s。' % (BROWSERS[choice][0], used)}
        if op == 'status':
            import calendar_export
            import local_vision
            st = ai_providers.status()
            st.update({'profile_ready': job_eval.profile_ready(), 'profile_source': job_eval.profile_source(), 'local_vision': local_vision.available(),
                       'mac_calendar': calendar_export.mac_available(), 'mac': sys.platform == 'darwin'})
            return st
        if op == 'settings':
            keys = ('active', 'model', 'provider', 'custom', 'proxy', 'text_separate', 'text_provider', 'text_model', 'follow')
            ai_providers.save_settings(scope=body.get('scope') or None, **{k: body.get(k) for k in keys})
            return ai_providers.status()
        if op == 'key/save':
            ai_providers.save_key(body.get('provider'), body.get('key'), body.get('storage'), key_id=body.get('key_id'), require_full=True)
            return ai_providers.status()
        if op == 'key/delete':
            ai_providers.delete_key(body.get('provider'))
            return ai_providers.status()
        pid = body.get('provider') if body.get('provider') in ai_providers.PROVIDERS else None
        if op == 'test':
            return ai_providers.test(pid, role='text' if body.get('role') == 'text' else 'vision', scope=body.get('scope') or None)
        if op == 'models':
            return ai_providers.list_models_detail(pid, refresh=body.get('refresh') is True)
        if op == 'profile':
            if 'text' in body:
                return job_eval.save_profile(body.get('text'))
            return {'text': job_eval.load_profile(), 'ready': job_eval.profile_ready(), 'source': job_eval.profile_source(), 'limit': job_eval.PROFILE_LIMIT}
        if op == 'eval':
            return job_eval.evaluate(STORE, body.get('id'))
        if op == 'eval/apply':
            return job_eval.apply(STORE, body.get('items'))
        raise ValueError('找不到这个操作。')

    # ---------------- 清退 / 恢复：只移动到“已清退”表，不删数据
    def _archive(self, op, body):
        if op == 'plan':
            import classify
            import cleanup_rules
            import datetime
            today = datetime.date.today()
            raw = str(body.get('before') or '').strip()
            try:
                before = datetime.date.fromisoformat(raw) if raw else cleanup_rules.default_before(today)
            except ValueError:
                raise ValueError('“发布早于”的日期格式不对，应为 YYYY-MM-DD。')
            salary = str(body.get('salary') or '').strip()
            if salary:
                try:
                    salary = int(float(salary))
                except ValueError:
                    raise ValueError('月薪门槛请填数字（单位：元）。')
                if not 1000 <= salary <= 200000:
                    raise ValueError('月薪门槛请填 1000–200000 之间的数字（单位：元）。')
            asked = body.get('rules')
            rules = [r for r in (cleanup_rules.DEFAULT_RULES if asked is None else asked) if r in cleanup_rules.RULES]
            if not rules:
                raise ValueError('请至少勾一条规则。')
            keep = [d for d in (body.get('keep_dirs') or []) if d in classify.DIRECTIONS]
            if 'lowpay' in rules and not salary:
                raise ValueError('勾了“薪资低于门槛”，请先填你的月薪门槛。')
            if 'offdir' in rules and not keep:
                raise ValueError('勾了“方向不对口”，请先选你要保留的岗位方向。')
            with STORE.lock:
                STORE._records = None
                records = STORE.load(repair=False)
                track = cleanup_rules.track_ids_of(STORE)
            items, summary = cleanup_rules.plan(records, today, before, salary or None, rules, track, keep_dirs=keep)
            return {'items': items, 'summary': summary, 'directions': list(classify.DIRECTIONS)}
        if op in ('apply', 'restore'):
            archive = op == 'apply'
            raw = body.get('items') if archive else body.get('ids')
            if not isinstance(raw, list) or not 1 <= len(raw) <= 3000:
                raise ValueError('请先勾选岗位。')
            items = []
            for it in raw:
                jid = str((it.get('id') if isinstance(it, dict) else it) or '').strip()
                if not re.match(r'^[A-Za-z]\w{1,20}$', jid):
                    raise ValueError('岗位ID 不对：%s' % jid[:30])
                reason = str(it.get('reason') or '').strip()[:200] if isinstance(it, dict) else ''
                items.append({'id': jid, 'reason': reason or '手动清退'})
            return STORE.set_archived(items, archive, who='网页')
        raise ValueError('找不到这个操作。')

    # ---------------- 笔面试 → 日历
    def _exam(self, op, body):
        if op == 'extract':
            import exam_events
            return exam_events.extract(body.get('text'), body.get('images'), use_ai=body.get('use_ai', True))
        if op == 'eml':
            import exam_events
            return exam_events.eml_to_text(_file_arg(body, '邮件文件'))
        if op == 'progress-suggest':
            import progress_match
            return progress_match.suggest(STORE, body.get('events'), body.get('text'), use_ai=bool(body.get('use_ai', True)))
        if op == 'progress-apply':
            import progress_match
            return progress_match.apply(STORE, body.get('items'), who='笔面试识别')
        if op == 'calendar-status':
            import calendar_export
            return calendar_export.calendar_status(body.get('calendar') or '求职')
        if op in ('check', 'ics', 'calendar'):
            import exam_events
            import calendar_export
            events = body.get('events')
            if not isinstance(events, list) or not 1 <= len(events) <= 20:
                raise ValueError('请至少保留一条日程（最多 20 条）。')
            if op == 'check':
                out = []
                for e in events:
                    ev, issues, blocking = exam_events.check_event(e if isinstance(e, dict) else {})
                    ev['_issues'], ev['_blocking'] = issues, blocking
                    out.append(ev)
                return {'events': out}
            items = [calendar_export.build(e, (e or {}).get('_alarms')) for e in events]
            if op == 'ics':
                return {'ics': calendar_export.make_ics(items), 'filename': '笔面试日程_%s.ics' % time.strftime('%Y%m%d-%H%M'),
                        'titles': [it['title'] for it in items]}
            results = calendar_export.add_to_mac_calendar(items, body.get('calendar') or '求职', replace=body.get('replace', True))
            notes = results[0].pop('notes', []) if results else []
            linked = []
            for e, it, r in zip(events, items, results):
                jid = str((e or {}).get('_job') or '').strip()
                if not r['ok'] or not jid:
                    continue
                rec = STORE.get(jid)
                if rec is None:
                    linked.append({'id': jid, 'ok': False, 'message': '岗位 %s 不存在，未回写' % jid})
                    continue
                ev = it['event']
                line = '%s 笔面试识别：%s%s %s%s %s' % (time.strftime('%Y-%m-%d'), ev['类型'], (' ' + ev['轮次']) if ev['轮次'] else '',
                                                 ev['日期'], (' ' + ev['开始']) if ev['开始'] else '', ev['形式'])
                fields = {'关键日期': ev['日期'], '人工备注': ((rec.get('人工备注') or '') + '\n' + line.strip()).strip()}
                status = str((e or {}).get('_status') or '').strip()
                if status and status in (STORE.cfg.get('statuses') or []):
                    fields['投递状态'] = status
                code, payload = STORE.save_tracking(jid, fields, who='笔面试识别')
                linked.append({'id': jid, 'ok': code == 200, 'message': '已回写关键日期' if code == 200 else payload.get('message', '回写失败')})
            return {'results': results, 'linked': linked, 'notes': notes}
        raise ValueError('找不到这个操作。')

    # ---------------- AI找工作（逻辑在 job_finder.py；页面逐步调用）
    def _finder(self, op, body):
        import datetime
        import ai_providers
        import live as live_mod
        import job_eval
        import job_finder as jf
        import local_vision
        import web_search

        def ids(v):
            return [str(x) for x in v if isinstance(x, str) and len(x) <= 60][:1000] if isinstance(v, list) else None
        if op == 'live':  # 页面每秒来取一次模型的实时进度：只读内存，不碰文件
            return live_mod.get(ids(body.get('ids')) or [])
        fdb = jf.get_db()
        settings = jf.load_settings()
        today = datetime.date.today()
        run = str(body.get('run') or '')
        if run and not re.match(r'^[A-Za-z0-9_-]{4,40}$', run):
            raise ValueError('运行编号不对，请刷新页面。')
        focus = jf.pick_focus(settings, body.get('focus'), body.get('extra'))
        live = str(body.get('live') or '')[:60]
        if op == 'state':
            return {'settings': settings, 'stats': jf.stats(fdb, today), 'ai': ai_providers.scope_status('finder'),
                    'engines': web_search.engines(), 'profile_ready': job_eval.profile_ready(), 'local_vision': local_vision.available(),
                    'today': today.isoformat(), 'status_label': jf.STATUS_LABEL, 'natures': jf.NATURES, 'kinds': list(jf.PATH_KINDS)}
        if op == 'items':
            return jf.list_items(fdb, focus, today)
        if op == 'settings':
            return {'settings': jf.save_settings(body.get('patch') or {})}
        if op == 'campus-advise':
            import campus_sites
            return campus_sites.advise(body.get('url'))
        if op == 'analyze':
            return jf.analyze_resume(settings, body.get('text'), body.get('images'), today, live_id=live)
        if op == 'adopt':
            return {'settings': jf.adopt_analysis(settings, body.get('portrait'), body.get('paths'), keep_user=body.get('keep_user') is not False)}
        if op == 'queries':
            return jf.suggest_queries(settings, body.get('path'), focus, today, live_id=live)
        if op == 'plan':
            return jf.plan(settings, fdb, path_ids=ids(body.get('paths')), channel_ids=ids(body.get('channels')), focus=focus,
                           today=today, force=body.get('force') is True, append=body.get('append') or '', campus_only=body.get('campus_only') is True)
        if op == 'search':
            return jf.run_search(fdb, settings, body.get('task'), focus, jf.library_index(STORE), run or 'manual', today, live_id=live)
        if op == 'triage-one':  # 一条结果一次对话；页面可同时开几个
            return jf.triage_one(fdb, settings, focus, jf.library_index(STORE), run or 'manual', live_id=live, today=today)
        if op == 'deep':
            return jf.deep_read(fdb, settings, focus, body.get('id'), run or 'manual', jf.library_index(STORE), today, live_id=live)
        if op == 'status':
            return jf.set_status(fdb, ids(body.get('ids')), body.get('status'), body.get('reason') or '')
        if op == 'clear-pending':
            return jf.clear_pending(fdb, run)
        if op == 'draft':
            return jf.draft_rows(fdb, ids(body.get('ids')), today)
        if op == 'imported':
            return jf.mark_imported(fdb, STORE, body.get('rows'), ids(body.get('created')), body.get('write_ai') is True, today)
        if op == 'runs':
            return {'runs': jf.runs(fdb)}
        raise ValueError('找不到这个操作。')

    # ---------------- 网申助手（逻辑在 autofill.py；页面每秒取一次状态）
    def _autofill(self, op, body):
        import ai_providers
        import autofill as af
        import privacy
        import resume
        import autofill_skills as sk
        sid = str(body.get('sid') or '')
        if sid and not re.match(r'^[0-9a-f]{8}$', sid):
            raise ValueError('填写编号不对。')
        if op == 'state':
            return af.state(sid or None)
        if op == 'init':
            return {'state': af.state(sid or None), 'settings': af.load_settings(), 'resumes': resume.list_resumes(), 'platforms': af.PLATFORMS,
                    'privacy': privacy.status(), 'rules': bool(resume.load_rules()), 'ai': ai_providers.scope_status('autofill'), 'browser': af.browser_status(),
                    'skills': len(sk.list_skills()), 'notes': len(sk.list_notes())}
        if op.startswith('batch-'):  # 网申助手的“同时填几份”（逻辑在 batch_fill.py；页面 batch.html / batch.js）
            import batch_fill
            return batch_fill.handle(STORE, op[len('batch-'):], body)
        if op == 'browser':
            return af.browser_status()
        if op == 'browser-open':
            return af.browser_open(body.get('url') or '', body.get('new_window') is True)
        if op == 'browser-close':
            return af.browser_close()
        if op == 'attach':
            return af.attach(str(body.get('target_id') or ''), sid or None)
        if op == 'start':
            jid = str(body.get('job_id') or '').strip()
            if jid and not re.match(r'^[A-Za-z]\w{1,20}$', jid):
                raise ValueError('岗位ID 不对。')
            return af.start(STORE, jid, str(body.get('platform') or ''), str(body.get('target_id') or ''))
        if op == 'control':
            return af.control(str(body.get('cmd') or ''), {'text': body.get('text') or '', 'value': body.get('value') or ''}, sid or None)
        if op == 'complete':
            return af.complete(STORE, body.get('set_status') is True, sid or None)
        if op == 'sup-test':
            return af.sup_test(str(body.get('provider') or ''), str(body.get('model') or ''))
        if op == 'settings':
            if isinstance(body.get('patch'), dict):
                return {'settings': af.save_settings(body['patch'])}
            return {'settings': af.load_settings()}
        if op == 'skills':
            return {'skills': sk.list_skills(), 'notes': sk.list_notes(), 'ops': sk.MACRO_OPS}
        if op == 'skill-toggle':
            sk.set_enabled(str(body.get('id') or ''), body.get('enabled') is True)
            return {'skills': sk.list_skills()}
        if op == 'skill-delete':
            sk.delete_skill(str(body.get('id') or ''))
            return {'skills': sk.list_skills()}
        if op == 'note-add':
            sk.add_note(str(body.get('scope') or ''), str(body.get('key') or ''), body.get('text'), 'human')
            return {'notes': sk.list_notes()}
        if op == 'note-delete':
            sk.delete_note(str(body.get('id') or ''))
            return {'notes': sk.list_notes()}
        raise ValueError('找不到这个操作。')

    # ---------------- POST
    def _allowed(self):
        host = (self.headers.get('Host') or '').strip().lower()
        origin = (self.headers.get('Origin') or '').lower()
        return self.headers.get('X-Toudi-Request') == '1' and (not origin or origin == 'http://' + host)

    def do_POST(self):
        import live
        path = urlparse(self.path).path
        if not self._host_ok() or not self._allowed():
            return self._send(403, {'ok': False, 'message': '请从投递台的页面里操作。'})
        try:
            body = self._read_json()
            if path.startswith('/api/jobs/'):
                jid = unquote(path[len('/api/jobs/'):]).strip()
                code, payload = STORE.save_tracking(jid, body.get('fields') or {}, base_ts=body.get('base_ts'), force=bool(body.get('force')))
                if isinstance(payload.get('record'), dict):  # 给页面的副本带上星标 / 闪电（不写回内存里的记录）
                    import priority
                    payload = dict(payload, record=priority.decorate(dict(payload['record'])))
                return self._send(code, payload)
            if path == '/api/sync':
                return self._send(200, {'ok': STORE.force_sync(), 'status': STORE.status()})
            with live.attach(self.headers.get('X-Live-Id'), 'AI 处理中'):   # 页面带了编号的，模型回来的文字边收边给页面看
                return self._send(200, self._tool(path, body))
        except db.FileLocked as e:
            return self._send(423, {'message': str(e)})
        except db.DataFileError as e:
            return self._send(503, {'message': str(e)})
        except ValueError as e:  # 含 AIError / FetchError / CalendarError / CredentialError / PrivacyBlocked
            import privacy
            if isinstance(e, privacy.PrivacyBlocked):
                return self._send(409, {'message': str(e), 'error': 'privacy', 'privacy': privacy.status()})
            return self._send(400, {'message': str(e)})
        except Exception as e:
            traceback.print_exc()
            return self._send(500, {'message': '处理失败（%s）。请重试；反复出现请看终端窗口里的报错。' % type(e).__name__})


def _already_running(port):
    """这个端口上是不是已经开着一个投递台（重复双击的情况）。"""
    try:
        s = socket.create_connection(('127.0.0.1', port), timeout=0.8)
        s.sendall(('GET /api/ping HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n' % port).encode())
        data = s.recv(4096)
        s.close()
        return APP_NAME.encode() in data
    except OSError:
        return False


BROWSERS = {'chrome': ('Google Chrome', 'chrome'), 'safari': ('Safari', ''), 'edge': ('Microsoft Edge', 'msedge'), 'firefox': ('Firefox', 'firefox')}


def _browser_choice(cfg=None):
    """用哪个浏览器打开：命令行 --browser chrome > 环境变量 TOUDI_BROWSER > config.json 的 browser > 系统默认。"""
    for i, a in enumerate(sys.argv):
        if a == '--browser' and i + 1 < len(sys.argv):
            return sys.argv[i + 1].strip().lower()
        if a.startswith('--browser='):
            return a.split('=', 1)[1].strip().lower()
    return str(os.environ.get('TOUDI_BROWSER') or (cfg or {}).get('browser') or 'default').strip().lower()


def open_url(url, choice='default'):
    """按选择的浏览器打开网址；指定的浏览器没装或打不开时退回系统默认浏览器。返回实际用的浏览器名。"""
    import subprocess
    app = BROWSERS.get(choice)
    if app:
        try:
            if sys.platform == 'darwin':
                if subprocess.run(['open', '-a', app[0], url], capture_output=True, timeout=20).returncode == 0:
                    return app[0]
            elif os.name == 'nt' and app[1]:
                if subprocess.run(['cmd', '/c', 'start', '', app[1], url], capture_output=True, timeout=20).returncode == 0:
                    return app[0]
        except Exception:
            pass
        print('  没能用 %s 打开（可能没有安装），改用系统默认浏览器。' % app[0])
    webbrowser.open(url)
    return '系统默认浏览器'


def _start_page():
    if '--library' in sys.argv:
        return ''
    return 'hub'


def main():
    global STORE, PORT, IMPORTER
    os.makedirs(paths.DATA, exist_ok=True)
    cfg = db.load_config()
    STORE = db.Store(cfg=cfg)
    from importer import Importer
    IMPORTER = Importer(STORE)
    print('=' * 56)
    print('  投递台')
    print('  你的数据都在：%s' % paths.DATA)
    print('=' * 56)
    try:
        recs = STORE.load()
        n = sum(1 for r in recs if not db.is_archived(r))
        print('  已读取 %d 条岗位' % n + ('（另有 %d 条已清退）' % (len(recs) - n) if len(recs) > n else ''))
    except Exception as e:
        print('  [注意] 读取表格失败：%s' % e)
        print('  网页仍会打开，请检查 %s。' % STORE.path)

    base = int(cfg.get('port') or 8765)
    ThreadingHTTPServer.allow_reuse_address = (os.name != 'nt')  # Windows 上允许复用会导致重复占用同一端口
    ThreadingHTTPServer.daemon_threads = True
    httpd = None
    for port in range(base, base + 15):
        if _already_running(port):
            url = 'http://127.0.0.1:%d/' % port + _start_page()
            print('  投递台已经在运行了，直接打开：%s' % url)
            open_url(url, _browser_choice(cfg))
            time.sleep(2)
            return
        try:
            httpd = ThreadingHTTPServer(('127.0.0.1', port), Handler)
            PORT = port
            break
        except OSError:
            continue
    if httpd is None:
        print('  没有可用端口（%d-%d 都被占用）。' % (base, base + 14))
        input('按回车键退出...')
        return
    url = 'http://127.0.0.1:%d/' % PORT + _start_page()
    print('  已启动：%s' % url)
    print('  用完直接关掉这个窗口即可退出。想换浏览器，把上面的地址粘贴过去就行。')
    print('-' * 56)
    if '--no-browser' not in sys.argv and not os.environ.get('TOUDI_NO_BROWSER'):
        threading.Timer(0.8, lambda: open_url(url, _browser_choice(cfg))).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        try:
            input('出错了，请把上面的报错复制下来（发给别人之前先看看里面有没有个人信息）。按回车键退出...')
        except Exception:
            pass
