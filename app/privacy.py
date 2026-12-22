# -*- coding: utf-8 -*-
"""隐私遮罩开关（只管“网申助手”发给 AI 的内容）。

默认打开：简历里的证件号、电话、邮箱、住址、学号等换成占位符再发给 AI，截图里涂黑，真实值只在本机填进网页。
有的人嫌占位符影响填写质量，所以允许关掉，但要让人清楚知道后果：

1. 关闭前：看警告，亲手输入一句确认的话。
2. 关闭期间：每次开始填写前全屏警告一次（确认后 30 分钟内不重复问，同时填几份时不用一份份点）。
3. 不想每次都看：再过一次更严格的全屏警告，换来 7 天不提醒；满 7 天，全屏警告自动恢复一次。
4. 所有页面顶部一直有红色横条和“恢复脱敏”按钮，点一下立刻恢复，不需要任何确认。

这些规则在服务端判断：页面上绕不过去，没确认就开始不了。
主简历整理、AI 找工作、岗位评估不受这个开关影响，它们永远先脱敏。
"""
import json
import os
import re
import threading
import time

import paths

FILE = paths.data('privacy.json')
OFF_PHRASE = '我知道风险并关闭脱敏'
SNOOZE_PHRASE = '我确认一周内不再提醒'
ACK_SECONDS = 30 * 60
SNOOZE_SECONDS = 7 * 24 * 3600
_lock = threading.RLock()
_ack_until = 0.0      # “这次知道了”只在内存里，重启程序就作废


class PrivacyBlocked(ValueError):
    """脱敏关着，而且这次还没有看过警告。"""


def _load():
    try:
        with open(FILE, 'r', encoding='utf-8') as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    try:
        until = float(d.get('snooze_until') or 0)
    except (TypeError, ValueError):
        until = 0.0
    until = min(until, time.time() + SNOOZE_SECONDS)   # 改系统时间或手改文件，也不会超过一周
    return {'mask': d.get('mask') is not False, 'snooze_until': until, 'off_at': str(d.get('off_at') or '')[:20]}


def _save(d):
    os.makedirs(paths.DATA, exist_ok=True)
    tmp = FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


def _same(text, phrase):
    return re.sub(r'[\s，,。.！!]', '', str(text or '')) == phrase


def mask_on():
    return _load()['mask']


def need():
    """现在开始填写前要不要先警告：'' 不用；'each' 每次的警告；'weekly' 一周到期、恢复的全屏警告。"""
    with _lock:
        d = _load()
        now = time.time()
        if d['mask'] or now < _ack_until or now < d['snooze_until']:
            return ''
        return 'weekly' if d['snooze_until'] else 'each'


def status():
    with _lock:
        d = _load()
        left = max(0, int(d['snooze_until'] - time.time())) if not d['mask'] else 0
        return {'mask': d['mask'], 'need': need(), 'off_at': '' if d['mask'] else d['off_at'], 'snooze_left': left,
                'off_phrase': OFF_PHRASE, 'snooze_phrase': SNOOZE_PHRASE}


def turn_on():
    global _ack_until
    with _lock:
        _ack_until = 0.0
        _save({'mask': True, 'snooze_until': 0, 'off_at': ''})
        return status()


def turn_off(phrase):
    global _ack_until
    if not _same(phrase, OFF_PHRASE):
        raise ValueError('没有关闭。要关闭脱敏，请完整输入“%s”。' % OFF_PHRASE)
    with _lock:
        _ack_until = 0.0
        _save({'mask': False, 'snooze_until': 0, 'off_at': time.strftime('%Y-%m-%d %H:%M')})
        return status()


def ack():
    """看过警告，仍然继续这一次。"""
    global _ack_until
    with _lock:
        if not mask_on():
            _ack_until = time.time() + ACK_SECONDS
        return status()


def snooze(phrase):
    """7 天内不再提醒；到期后全屏警告恢复。"""
    if not _same(phrase, SNOOZE_PHRASE):
        raise ValueError('没有设置。要一周内不再提醒，请完整输入“%s”。' % SNOOZE_PHRASE)
    with _lock:
        d = _load()
        if d['mask']:
            return status()
        d['snooze_until'] = time.time() + SNOOZE_SECONDS
        _save(d)
        return status()


def gate():
    """用户点“开始填写”时调用：该警告而没警告过就拦住。"""
    if need():
        raise PrivacyBlocked('隐私脱敏已关闭，请先看过警告再开始；或者点“恢复脱敏”。')
