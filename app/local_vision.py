# -*- coding: utf-8 -*-
"""本机视觉能力（仅 macOS）：苹果文字识别、二维码识别。都在本机完成，不联网。"""
import base64
import hashlib
import json
import os
import platform
import re
import subprocess
import tempfile
import threading

import paths

_BUILD_LOCK = threading.Lock()
_FRAMEWORKS = {
    'ocr.m': ['Foundation', 'Vision'],
    'qr.m': ['Foundation', 'Vision', 'CoreImage', 'ImageIO', 'CoreGraphics'],
    'cal.m': ['Foundation', 'EventKit'],
}
# 需要把说明文件嵌进可执行文件的组件（系统据此显示“为什么要访问日历”）
_EMBED_PLIST = {'cal.m': 'cal_info.plist'}


class VisionUnavailable(ValueError):
    pass


def available():
    return platform.system() == 'Darwin'


def decode_data_url(data, limit=15 * 1024 * 1024):
    try:
        raw = base64.b64decode(str(data).split(',', 1)[-1], validate=True)
    except Exception:
        raise ValueError('图片数据无效，请重新选择图片。') from None
    if len(raw) > limit:
        raise ValueError('图片过大，请裁小后重试。')
    return raw


def _helper(name):
    if not available():
        raise VisionUnavailable('本机识别需要 macOS。')
    source = os.path.join(paths.NATIVE, name)
    cache = os.path.join(tempfile.gettempdir(), 'toudi-native-' + str(os.getuid()))
    os.makedirs(cache, mode=0o700, exist_ok=True)
    with open(source, 'rb') as f:
        blob = f.read()
    plist = os.path.join(paths.NATIVE, _EMBED_PLIST[name]) if name in _EMBED_PLIST else ''
    if plist:
        with open(plist, 'rb') as f:
            blob += f.read()
    digest = hashlib.sha256(blob).hexdigest()[:16]
    binary = os.path.join(cache, os.path.splitext(name)[0] + '-' + digest)
    with _BUILD_LOCK:
        if not os.path.exists(binary):
            cmd = ['xcrun', 'clang', '-fobjc-arc', source]
            for fw in _FRAMEWORKS[name]:
                cmd += ['-framework', fw]
            if plist:
                cmd += ['-sectcreate', '__TEXT', '__info_plist', plist]
            cmd += ['-o', binary]
            try:
                p = subprocess.run(cmd, capture_output=True, timeout=180)
            except (OSError, subprocess.TimeoutExpired):
                raise VisionUnavailable('无法编译本机组件，请安装 Xcode Command Line Tools（终端里运行 xcode-select --install）后重试。') from None
            if p.returncode:
                raise VisionUnavailable('本机组件 %s 编译失败：' % name + p.stderr.decode(errors='replace')[-1200:])
    return binary


def _run(name, raw, timeout=120):
    binary = _helper(name)
    with tempfile.NamedTemporaryFile(suffix='.img') as f:
        f.write(raw)
        f.flush()
        try:
            p = subprocess.run([binary, f.name], capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError('本机识别超时，请裁小图片后重试。') from None
    if p.returncode:
        raise ValueError(p.stderr.decode(errors='replace')[:500] or '本机识别失败。')
    return json.loads(p.stdout or b'[]')


def ocr_boxes(raw):
    return _run('ocr.m', raw, timeout=90)


def ocr_text(raw):
    """把识别框按行拼成文字（从上到下、从左到右）。"""
    boxes = [b for b in ocr_boxes(raw) if isinstance(b, dict) and b.get('text')]
    boxes.sort(key=lambda b: (b['y'], b['x']))
    lines, cur, cur_y, cur_h = [], [], None, 0
    for b in boxes:
        if cur and abs(b['y'] - cur_y) > max(cur_h, b['h']) * 0.6:
            lines.append(cur)
            cur = []
        if not cur:
            cur_y, cur_h = b['y'], b['h']
        cur.append(b)
    if cur:
        lines.append(cur)
    return '\n'.join(' '.join(x['text'] for x in sorted(line, key=lambda b: b['x'])) for line in lines)


def qr_decode(raw):
    """返回 [{payload, x, y, w, h, engine}]，位置为占整图的比例。"""
    out = []
    for item in _run('qr.m', raw, timeout=150):
        if isinstance(item, dict) and isinstance(item.get('payload'), str) and item['payload'].strip():
            out.append(item)
    out.sort(key=lambda b: (b.get('y', 0), b.get('x', 0)))
    return out


def describe_qr(payload):
    """给二维码内容分类，帮助判断它是不是投递入口。"""
    p = payload.strip()
    low = p.lower()
    if not re.match(r'^https?://', low):
        if low.startswith('weixin://') or low.startswith('wxp://'):
            return '微信内部码（非网址）'
        return '非网址内容'
    host = re.sub(r'^https?://', '', low).split('/', 1)[0]
    if host in ('weixin.qq.com', 'u.wechat.com') or (host == 'mp.weixin.qq.com' and '/mp/qrcode' in low):
        return '公众号/个人微信关注码（通常不是投递入口）'
    if host == 'work.weixin.qq.com' or host.endswith('.work.weixin.qq.com'):
        return '企业微信码（加群/加人）'
    if host == 'mp.weixin.qq.com':
        return '公众号文章'
    if host.endswith('wjx.cn') or host.endswith('wjx.top') or 'docs.qq.com/form' in low or host.endswith('jinshuju.net') or host.endswith('feishu.cn'):
        return '表单/问卷（可能是报名或投递表）'
    if host in ('qr.alipay.com',) or host.endswith('.alipay.com'):
        return '支付宝码'
    return '网址'
