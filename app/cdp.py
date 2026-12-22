# -*- coding: utf-8 -*-
"""网申助手的浏览器控制层：启动“网申专用浏览器”，通过 Chrome DevTools 协议（CDP）读页面、点击、输入、截图。

- 只用 Python 标准库：自带一个最小的 WebSocket 客户端（RFC 6455，只连本机 127.0.0.1）。
- 专用浏览器 = 系统里已装的 Chrome / Edge / Chromium，用单独的用户资料目录启动，并打开本机调试端口。
  登录状态、Cookie 都保存在这个资料目录里，下次还在；和日常浏览分开。
  资料目录放在 ~/Library/Application Support（Windows 是 %LOCALAPPDATA%），不放进同步文件夹（又大又一直在变）。
  Chrome 136 起不允许对默认资料目录开调试端口，所以必须用单独目录。
- 调试端口只监听 127.0.0.1；任何本机程序都能连它，所以用完可以关掉专用浏览器（页面上有按钮）。
- 点击和输入用浏览器的原生输入事件（Input.dispatchMouseEvent / Input.insertText），页面看到的和人操作一样，
  Vue / React / Element / Ant Design 这类组件都认。
- 出错一律抛 BrowserError（ValueError 的子类），带能直接给用户看的中文原因。
"""
import base64
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

DEFAULT_PORT = 9333


class BrowserError(ValueError):
    """给用户看的浏览器错误。"""


class CDPError(BrowserError):
    """浏览器拒绝了某个协议命令（例如元素不存在、页面正在跳转）。"""


# ------------------------------------------------------------------ 找浏览器、资料目录、启动
def _candidates():
    home = os.path.expanduser('~')
    if sys.platform == 'darwin':
        out = []
        for base in ('/Applications', os.path.join(home, 'Applications')):
            out += [('Google Chrome', os.path.join(base, 'Google Chrome.app/Contents/MacOS/Google Chrome')),
                    ('Microsoft Edge', os.path.join(base, 'Microsoft Edge.app/Contents/MacOS/Microsoft Edge')),
                    ('Chromium', os.path.join(base, 'Chromium.app/Contents/MacOS/Chromium')),
                    ('Brave', os.path.join(base, 'Brave Browser.app/Contents/MacOS/Brave Browser'))]
        return out
    if os.name == 'nt':
        pf = [os.environ.get(k) for k in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA') if os.environ.get(k)]
        out = []
        for base in pf:
            out += [('Google Chrome', os.path.join(base, r'Google\Chrome\Application\chrome.exe')),
                    ('Microsoft Edge', os.path.join(base, r'Microsoft\Edge\Application\msedge.exe'))]
        return out
    out = []
    for name in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge'):
        p = shutil.which(name)
        if p:
            out.append((name, p))
    return out


def find_browser(prefer=''):
    """返回 (名称, 可执行文件路径)；prefer 可以是用户在设置里填的路径。找不到抛 BrowserError。"""
    if prefer:
        p = os.path.expanduser(str(prefer).strip())
        if p.endswith('.app') and sys.platform == 'darwin':
            exe = os.path.join(p, 'Contents/MacOS', os.path.basename(p)[:-4])
            p = exe if os.path.exists(exe) else p
        if os.path.isfile(p):
            return os.path.basename(p), p
        raise BrowserError('设置里填的浏览器路径找不到：%s' % prefer)
    for name, p in _candidates():
        if os.path.isfile(p):
            return name, p
    raise BrowserError('没有找到 Chrome / Edge / Chromium。网申助手需要用其中之一做“网申专用浏览器”，请先安装 Google Chrome。')


def profile_dir():
    if os.environ.get('TOUDI_AUTOFILL_PROFILE'):  # 测试用
        return os.environ['TOUDI_AUTOFILL_PROFILE']
    home = os.path.expanduser('~')
    if sys.platform == 'darwin':
        base = os.path.join(home, 'Library', 'Application Support', 'ToudiDesk')
    elif os.name == 'nt':
        base = os.path.join(os.environ.get('LOCALAPPDATA') or home, 'ToudiDesk')
    else:
        base = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.join(home, '.config'), 'toudi-desk')
    return os.path.join(base, 'browser-profile')


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(port, path, method='GET', timeout=3):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (int(port), path), method=method)
    with _opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read(4 * 1024 * 1024).decode('utf-8', errors='replace'))


def version(port, timeout=1.5):
    """调试端口上的浏览器信息；没开着返回 None。"""
    try:
        v = http_json(port, '/json/version', timeout=timeout)
        return v if isinstance(v, dict) and v.get('webSocketDebuggerUrl') else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def pages(port):
    """普通网页标签（不含扩展、DevTools、Service Worker）。"""
    try:
        items = http_json(port, '/json/list')
    except (OSError, ValueError, urllib.error.URLError):
        raise BrowserError('连不上网申专用浏览器（端口 %d）。它可能被关掉了，请在网申助手里重新打开。' % port) from None
    out = []
    for t in items if isinstance(items, list) else []:
        if t.get('type') != 'page':
            continue
        url = str(t.get('url') or '')
        if url.startswith(('devtools://', 'chrome-extension://', 'chrome://', 'edge://')) and not url.startswith('chrome://newtab'):
            continue
        out.append({'id': t.get('id'), 'url': url, 'title': str(t.get('title') or ''), 'ws': t.get('webSocketDebuggerUrl')})
    return out


_proc = {}


def launch(url='', port=DEFAULT_PORT, browser_path='', headless=False, extra_args=None, wait=20):
    """启动专用浏览器（已经开着就直接用）。返回 {'name', 'port', 'already'}。"""
    if url and not re.match(r'^https?://', url):
        raise BrowserError('投递网址要以 http:// 或 https:// 开头。')
    v = version(port)
    if v:
        if url:
            open_tab(port, url)
        return {'name': v.get('Browser', ''), 'port': port, 'already': True}
    name, exe = find_browser(browser_path)
    headless = headless or os.environ.get('TOUDI_AUTOFILL_HEADLESS') == '1'  # 测试用（没有显示器的环境）
    prof = profile_dir()
    os.makedirs(prof, exist_ok=True)
    args = [exe, '--remote-debugging-port=%d' % int(port), '--remote-debugging-address=127.0.0.1', '--user-data-dir=' + prof,
            '--no-first-run', '--no-default-browser-check', '--disable-features=Translate', '--lang=zh-CN',
            # 同时填好几份网申时，没在最前面的窗口 / 标签页也要照常运行（不然下拉动画、定时器会被浏览器降速甚至暂停）
            '--disable-background-timer-throttling', '--disable-backgrounding-occluded-windows', '--disable-renderer-backgrounding']
    if headless:
        args += ['--headless=new', '--window-size=1400,1000']
        if sys.platform.startswith('linux') and hasattr(os, 'geteuid') and os.geteuid() == 0:
            args.append('--no-sandbox')
    else:
        args.append('--window-size=1360,960')
    args += list(extra_args or [])
    args.append(url or 'about:blank')
    try:
        kw = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'stdin': subprocess.DEVNULL}
        if os.name == 'nt':
            kw['creationflags'] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kw['start_new_session'] = True
        p = subprocess.Popen(args, **kw)
    except OSError as e:
        raise BrowserError('没能启动 %s（%s）。' % (name, type(e).__name__)) from None
    _proc[port] = p
    deadline = time.time() + wait
    while time.time() < deadline:
        if version(port):
            return {'name': name, 'port': port, 'already': False}
        if p.poll() is not None:
            raise BrowserError('%s 启动后马上退出了。可能已经用同一个资料目录开着一个专用浏览器但没开调试端口，请把它关掉后再试。' % name)
        time.sleep(0.3)
    raise BrowserError('%s 启动超时（%d 秒内调试端口没有响应）。' % (name, wait))


def open_tab(port, url):
    """在专用浏览器里开一个新标签。"""
    from urllib.parse import quote
    try:
        return http_json(port, '/json/new?' + quote(url, safe=':/?&=%#@+,;~'), method='PUT', timeout=5)
    except (OSError, ValueError, urllib.error.URLError):
        raise BrowserError('没能在专用浏览器里打开新标签页。') from None


def open_window(port, url):
    """在专用浏览器里开一个新窗口（同时填几份网申时，每份放在自己的窗口里，互不遮挡）。返回 {'id'}。"""
    if not re.match(r'^https?://', url or ''):
        raise BrowserError('投递网址要以 http:// 或 https:// 开头。')
    v = version(port)
    if not v:
        raise BrowserError('网申专用浏览器没有开着。')
    s = Session(v['webSocketDebuggerUrl'])
    try:
        r = s.call('Target.createTarget', {'url': url, 'newWindow': True}, timeout=10)
    finally:
        s.close()
    return {'id': r.get('targetId', '')}


def browser_call(port, calls):
    """在浏览器级连接上依次执行 [(方法, 参数)]，返回结果列表；某一条被拒绝时那一项是 None。"""
    v = version(port)
    if not v:
        raise BrowserError('网申专用浏览器没有开着。')
    s = Session(v['webSocketDebuggerUrl'])
    out = []
    try:
        for m, p in calls:
            try:
                out.append(s.call(m, p, timeout=6))
            except CDPError:
                out.append(None)
    finally:
        s.close()
    return out


def tabs(port):
    """网页标签 + 它在哪个窗口、是从哪个标签页点出来的：[{id, url, title, ws, window, opener}]。
    同时填几份时用来判断“这个新标签页是哪一份的”，不会把别的窗口里的页面认成自己的。"""
    ps = pages(port)
    if not ps:
        return []
    v = version(port)
    if not v:
        raise BrowserError('网申专用浏览器没有开着。')
    s = Session(v['webSocketDebuggerUrl'])
    try:
        info = {t.get('targetId'): t for t in s.call('Target.getTargets', timeout=6).get('targetInfos') or []}
        for p in ps:
            p['opener'] = (info.get(p['id']) or {}).get('openerId') or ''
            try:
                p['window'] = s.call('Browser.getWindowForTarget', {'targetId': p['id']}, timeout=6).get('windowId')
            except CDPError:
                p['window'] = None
    finally:
        s.close()
    return ps


def is_visible(tab):
    """这个标签页是不是它所在窗口里正显示着的那个。"""
    try:
        s = Session(tab['ws'])
        try:
            r = s.call('Runtime.evaluate', {'expression': 'document.visibilityState', 'returnByValue': True}, timeout=4)
        finally:
            s.close()
        return (r.get('result') or {}).get('value') == 'visible'
    except BrowserError:
        return False


def close_browser(port):
    """关掉专用浏览器（Browser.close）。"""
    v = version(port)
    if not v:
        return False
    try:
        s = Session(v['webSocketDebuggerUrl'])
        try:
            s.call('Browser.close', timeout=5)
        except BrowserError:
            pass
        s.close()
    except BrowserError:
        return False
    p = _proc.pop(port, None)
    if p is not None:
        try:
            p.wait(timeout=5)
        except Exception:
            pass
    return True


# ------------------------------------------------------------------ 最小 WebSocket 客户端
class WebSocket(object):
    GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

    def __init__(self, url, timeout=10):
        m = re.match(r'^ws://(127\.0\.0\.1|localhost):(\d+)(/[^\s]*)$', str(url or ''))
        if not m:
            raise BrowserError('调试地址不对（只允许连本机）。')
        host, port, path = m.group(1), int(m.group(2)), m.group(3)
        try:
            self.sock = socket.create_connection(('127.0.0.1', port), timeout=timeout)
        except OSError:
            raise BrowserError('连不上网申专用浏览器的调试端口 %d。' % port) from None
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        req = ('GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
               'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n') % (path, host, port, key)
        self.sock.sendall(req.encode('ascii'))
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError('浏览器拒绝了调试连接。')
            buf += chunk
            if len(buf) > 65536:
                raise BrowserError('浏览器的握手回应不对。')
        head, rest = buf.split(b'\r\n\r\n', 1)
        lines = head.decode('latin-1').split('\r\n')
        if not re.match(r'^HTTP/1\.[01] 101', lines[0]):
            raise BrowserError('浏览器拒绝了调试连接（%s）。' % lines[0][:60])
        headers = {}
        for ln in lines[1:]:
            if ':' in ln:
                k, v = ln.split(':', 1)
                headers[k.strip().lower()] = v.strip()
        expect = base64.b64encode(hashlib.sha1((key + self.GUID).encode('ascii')).digest()).decode('ascii')
        if headers.get('sec-websocket-accept') != expect:
            raise BrowserError('浏览器的握手校验不对。')
        self._buf = bytearray(rest)
        self._send_lock = threading.Lock()
        self.sock.settimeout(None)
        self.closed = False

    def _recv_exact(self, n):
        buf = self._buf
        while len(buf) < n:
            chunk = self.sock.recv(max(65536, n - len(buf)))
            if not chunk:
                self.closed = True
                raise ConnectionError('closed')
            buf += chunk
        out = bytes(buf[:n])
        del buf[:n]
        return out

    def _frame(self, opcode, payload):
        n = len(payload)
        head = bytearray([0x80 | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack('>H', n)
        else:
            head.append(0x80 | 127)
            head += struct.pack('>Q', n)
        mask = os.urandom(4)
        head += mask
        if n:
            m = (mask * (n // 4 + 1))[:n]
            payload = (int.from_bytes(payload, 'big') ^ int.from_bytes(m, 'big')).to_bytes(n, 'big')
        with self._send_lock:
            self.sock.sendall(bytes(head) + payload)

    def send(self, text):
        if self.closed:
            raise ConnectionError('closed')
        self._frame(0x1, text.encode('utf-8'))

    def recv(self):
        parts = []
        while True:
            b0, b1 = self._recv_exact(2)
            fin, op = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack('>H', self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._recv_exact(8))[0]
            if n > 64 * 1024 * 1024:
                raise ConnectionError('frame too large')
            mask = self._recv_exact(4) if b1 & 0x80 else None
            data = self._recv_exact(n) if n else b''
            if mask:
                m = (mask * (n // 4 + 1))[:n]
                data = (int.from_bytes(data, 'big') ^ int.from_bytes(m, 'big')).to_bytes(n, 'big')
            if op == 0x9:      # ping → pong
                self._frame(0xA, data)
                continue
            if op == 0xA:
                continue
            if op == 0x8:
                self.closed = True
                raise ConnectionError('closed by browser')
            parts.append(data)
            if fin:
                return b''.join(parts).decode('utf-8', errors='replace')

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self._frame(0x8, b'')
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# ------------------------------------------------------------------ CDP 会话
class Session(object):
    """一个 CDP 连接（页面级或浏览器级）。后台线程收消息：带 id 的是回复，其余是事件，交给 listeners。"""

    def __init__(self, ws_url):
        self.ws = WebSocket(ws_url)
        self._id = 0
        self._pending = {}
        self._lock = threading.Lock()
        self.listeners = []
        self.alive = True
        self._reader = threading.Thread(target=self._loop, name='cdp-reader', daemon=True)
        self._reader.start()

    def _loop(self):
        try:
            while True:
                raw = self.ws.recv()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if 'id' in msg:
                    with self._lock:
                        slot = self._pending.pop(msg['id'], None)
                    if slot is not None:
                        slot['msg'] = msg
                        slot['ev'].set()
                else:
                    for cb in list(self.listeners):
                        try:
                            cb(msg.get('method'), msg.get('params') or {}, msg.get('sessionId'))
                        except Exception:
                            pass
        except Exception:
            pass
        finally:
            self.alive = False
            with self._lock:
                pend = list(self._pending.values())
                self._pending.clear()
            for slot in pend:
                slot['msg'] = {'error': {'message': '和浏览器的连接断了'}}
                slot['ev'].set()

    def call(self, method, params=None, timeout=20, session_id=None):
        if not self.alive:
            raise BrowserError('和网申专用浏览器的连接断了（页面或浏览器可能被关掉了）。')
        with self._lock:
            self._id += 1
            mid = self._id
            slot = {'ev': threading.Event()}
            self._pending[mid] = slot
        msg = {'id': mid, 'method': method, 'params': params or {}}
        if session_id:
            msg['sessionId'] = session_id
        try:
            self.ws.send(json.dumps(msg, ensure_ascii=False))
        except (OSError, ConnectionError):
            with self._lock:
                self._pending.pop(mid, None)
            self.alive = False
            raise BrowserError('和网申专用浏览器的连接断了。') from None
        if not slot['ev'].wait(timeout):
            with self._lock:
                self._pending.pop(mid, None)
            raise BrowserError('浏览器 %d 秒没有响应（%s）。页面可能卡住了。' % (timeout, method))
        m = slot['msg']
        if 'error' in m:
            err = m['error'] if isinstance(m['error'], dict) else {'message': str(m['error'])}
            raise CDPError(str(err.get('message') or '浏览器拒绝了命令')[:200])
        return m.get('result') or {}

    def close(self):
        self.alive = False
        self.ws.close()


KEYS = {  # 名称 → (key, code, keyCode, text)
    'Enter': ('Enter', 'Enter', 13, '\r'), 'Tab': ('Tab', 'Tab', 9, ''), 'Escape': ('Escape', 'Escape', 27, ''),
    'Backspace': ('Backspace', 'Backspace', 8, ''), 'Delete': ('Delete', 'Delete', 46, ''),
    'ArrowDown': ('ArrowDown', 'ArrowDown', 40, ''), 'ArrowUp': ('ArrowUp', 'ArrowUp', 38, ''),
    'ArrowLeft': ('ArrowLeft', 'ArrowLeft', 37, ''), 'ArrowRight': ('ArrowRight', 'ArrowRight', 39, ''),
    'Home': ('Home', 'Home', 36, ''), 'End': ('End', 'End', 35, ''), 'Space': (' ', 'Space', 32, ' '),
}


class Page(object):
    """一个标签页：执行脚本、原生点击和输入、截图、事件。"""

    def __init__(self, port, target):
        self.port = port
        self.target_id = target['id']
        self.session = Session(target['ws'])
        self.events = []
        self._ev_lock = threading.Lock()
        self.session.listeners.append(self._on_event)
        self.session.call('Page.enable')
        self.session.call('Runtime.enable')

    def _on_event(self, method, params, sid):
        with self._ev_lock:
            self.events.append((time.time(), method, params))
            if len(self.events) > 200:
                del self.events[:50]

    def take_events(self, prefix=''):
        with self._ev_lock:
            out = [e for e in self.events if e[1].startswith(prefix)] if prefix else list(self.events)
            if prefix:
                self.events = [e for e in self.events if not e[1].startswith(prefix)]
            else:
                self.events = []
        return out

    @property
    def alive(self):
        return self.session.alive

    def close(self):
        self.session.close()

    def evaluate(self, expr, timeout=20, await_promise=True):
        r = self.session.call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': await_promise,
                                                   'userGesture': True}, timeout=timeout)
        if r.get('exceptionDetails'):
            d = r['exceptionDetails']
            msg = (d.get('exception') or {}).get('description') or d.get('text') or '脚本出错'
            raise CDPError('页面脚本出错：%s' % str(msg).split('\n')[0][:160])
        return (r.get('result') or {}).get('value')

    def call_af(self, fn, *args, **kw):
        """调用注入脚本里的 window.__tdAF.<fn>(...)。"""
        expr = 'window.__tdAF ? window.__tdAF.%s(%s) : {"__missing": true}' % (fn, ','.join(json.dumps(a, ensure_ascii=False) for a in args))
        out = self.evaluate(expr, timeout=kw.get('timeout', 20))
        if isinstance(out, dict) and out.get('__missing'):
            raise CDPError('missing')
        return out

    def mouse_click(self, x, y, count=1):
        x, y = float(x), float(y)
        self.session.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y, 'button': 'none'})
        self.session.call('Input.dispatchMouseEvent', {'type': 'mousePressed', 'x': x, 'y': y, 'button': 'left', 'clickCount': count})
        self.session.call('Input.dispatchMouseEvent', {'type': 'mouseReleased', 'x': x, 'y': y, 'button': 'left', 'clickCount': count})

    def insert_text(self, text):
        self.session.call('Input.insertText', {'text': text})

    def key(self, name, modifiers=0):
        if name not in KEYS:
            raise BrowserError('不支持的按键：%s' % name)
        key, code, kc, txt = KEYS[name]
        down = {'type': 'keyDown' if txt else 'rawKeyDown', 'key': key, 'code': code, 'windowsVirtualKeyCode': kc,
                'nativeVirtualKeyCode': kc, 'modifiers': modifiers}
        if txt:
            down['text'] = txt
            down['unmodifiedText'] = txt
        self.session.call('Input.dispatchKeyEvent', down)
        self.session.call('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': key, 'code': code, 'windowsVirtualKeyCode': kc,
                                                     'nativeVirtualKeyCode': kc, 'modifiers': modifiers})

    def screenshot(self, quality=70, max_width=1280):
        """当前可见区域的截图，返回 data URL（JPEG）。宽度超过 max_width 时按比例缩小。"""
        m = self.session.call('Page.getLayoutMetrics')
        vp = m.get('cssVisualViewport') or m.get('visualViewport') or {}
        w = float(vp.get('clientWidth') or 1280)
        h = float(vp.get('clientHeight') or 800)
        try:
            dpr = float(self.evaluate('window.devicePixelRatio || 1') or 1)
        except BrowserError:
            dpr = 1.0
        # 截图按设备像素输出（Mac 的 Retina 屏 devicePixelRatio=2 会大一倍），这里把缩放算进去，让宽度不超过 max_width
        scale = min(1.0, float(max_width) / (w * dpr)) if w else 1.0
        params = {'format': 'jpeg', 'quality': int(quality), 'fromSurface': True}
        if scale < 0.999:
            params['clip'] = {'x': float(vp.get('pageX') or 0), 'y': float(vp.get('pageY') or 0), 'width': w, 'height': h, 'scale': scale}
        scale = scale * dpr
        r = self.session.call('Page.captureScreenshot', params, timeout=30)
        data = r.get('data') or ''
        if not data:
            raise BrowserError('截图失败。')
        return 'data:image/jpeg;base64,' + data, {'w': int(w * scale), 'h': int(h * scale), 'scale': scale}

    def navigate(self, url):
        if not re.match(r'^https?://', url or ''):
            raise BrowserError('只能打开 http(s) 网址。')
        return self.session.call('Page.navigate', {'url': url}, timeout=30)

    def keep_active(self):
        """让这个标签页一直以为自己“在前台、有焦点”：同时填几份时，没在最前面的那几份也能正常打字、弹出下拉。"""
        for m, p in (('Emulation.setFocusEmulationEnabled', {'enabled': True}), ('Page.setWebLifecycleState', {'state': 'active'})):
            try:
                self.session.call(m, p, timeout=5)
            except BrowserError:
                pass

    def bring_to_front(self):
        try:
            self.session.call('Page.bringToFront', timeout=5)
        except BrowserError:
            pass

    def add_binding(self, name):
        try:
            self.session.call('Runtime.addBinding', {'name': name})
        except BrowserError:
            pass

    def add_script_on_new_document(self, source):
        try:
            return self.session.call('Page.addScriptToEvaluateOnNewDocument', {'source': source}).get('identifier')
        except BrowserError:
            return None
