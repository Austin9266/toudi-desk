# -*- coding: utf-8 -*-
"""实时反馈：AI 在想什么、写到哪了。只放内存，不落盘；10 分钟没动静自动清掉。

- 页面发起会调模型的请求时带上请求头 X-Live-Id，服务端用 attach() 把这个编号挂到当前线程，
  之后这个线程里所有 ai_providers.chat() 都会自动改用流式、把收到的内容记到这里。
- 页面每秒取一次 get()，在转圈旁边显示阶段、已用时间和 AI 正在写的文字。
- 耗时较长、分好几步的任务（找岗位、深读）自己建 Live 对象，作为 chat(on_delta=...) 传进去。
"""
import contextlib
import re
import threading
import time

THINK_TAIL = 1500
ANSWER_TAIL = 800
KEEP_MS = 10 * 60 * 1000
_LIVE = {}
_lock = threading.Lock()
_tls = threading.local()


def _now():
    return int(time.time() * 1000)


def _txt(v, limit):
    return re.sub(r'\s+', ' ', str(v or '')).strip()[:limit]


class Live(object):
    """一次任务的实时进度。lid 由页面给（同一个工作位处理下一条时会覆盖上一条）；没有合法的 lid 就什么都不记。"""

    def __init__(self, lid, label, kind='ai'):
        self.lid = lid if isinstance(lid, str) and re.match(r'^[A-Za-z0-9_-]{2,60}$', lid) else ''
        if not self.lid:
            return
        t = _now()
        with _lock:
            _LIVE[self.lid] = {'label': _txt(label, 120), 'kind': kind, 'model': '', 'phase': '连接中', 'think': '', 'think_n': 0,
                               'answer': '', 'answer_n': 0, 'start': t, 'last': t, 'state': 'running', 'result': '', 'error': '', 'note': ''}

    def __call__(self, kind, text):
        if not self.lid:
            return
        text = str(text or '')
        with _lock:
            e = _LIVE.get(self.lid)
            if e is None or e['state'] != 'running':
                return
            e['last'] = _now()
            if kind == 'model':
                e['model'], e['phase'] = text[:80], '已发出请求，等模型开始回应'
            elif kind == 'phase':
                e['phase'] = text[:60]
            elif kind == 'retry':
                e['note'] = text[:80]
            elif kind == 'beat' and e['phase'].startswith('已发出'):
                e['phase'] = '思考中'
            elif kind == 'reasoning' and text:
                e['think'] = (e['think'] + text)[-THINK_TAIL:]
                e['think_n'] += len(text)
                e['phase'] = '思考中'
            elif kind == 'content' and text:
                e['answer'] = (e['answer'] + text)[-ANSWER_TAIL:]
                e['answer_n'] += len(text)
                e['phase'] = '写回答'

    def done(self, result='', error=''):
        if not self.lid:
            return
        with _lock:
            e = _LIVE.get(self.lid)
            if e is None:
                return
            e.update(last=_now(), state='error' if error else 'done', phase='出错' if error else '完成',
                     result=_txt(result, 200), error=_txt(error, 300))


def get(ids):
    now = _now()
    with _lock:
        for k in [k for k, e in _LIVE.items() if now - e['last'] > KEEP_MS]:
            _LIVE.pop(k, None)
        out = {}
        for k in ids or []:
            e = _LIVE.get(k)
            if e:
                out[k] = dict(e, elapsed=(now - e['start']) // 1000, idle=(now - e['last']) // 1000)
    return {'live': out}


def current():
    return getattr(_tls, 'cb', None)


@contextlib.contextmanager
def attach(lid, label='AI 处理中'):
    """with attach(编号): 块内这个线程的模型调用都会自动上报进度。编号不合法时什么都不做。"""
    cb = Live(lid, label)
    if not cb.lid:
        yield None
        return
    prev, _tls.cb = current(), cb
    try:
        yield cb
    except Exception as e:
        cb.done(error=str(e) if isinstance(e, ValueError) else '处理失败')
        raise
    else:
        cb.done(result='完成')
    finally:
        _tls.cb = prev
