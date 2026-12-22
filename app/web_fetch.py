# -*- coding: utf-8 -*-
"""读取招聘网页（含微信公众号文章）的正文、链接和图片。只用标准库，不执行网页脚本。

读不到正文时不猜：返回明确的原因，由页面提示改用截图或粘贴全文。
"""
import datetime
import gzip
import html
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import zlib
from html.parser import HTMLParser

UA = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) '
      'Version/17.4 Safari/605.1.15')
MAX_HTML = 6 * 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024
BLOCK_TAGS = {'p', 'div', 'section', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'table', 'ul', 'ol',
              'blockquote', 'article', 'header', 'footer', 'td', 'th'}
SKIP_TAGS = {'script', 'style', 'noscript', 'svg', 'template', 'iframe'}

WEIXIN_BLOCKS = [
    ('环境异常', '微信要求完成验证（“环境异常”），程序读不到正文'),
    ('参数错误', '微信提示“参数错误”，链接可能不完整或已失效'),
    ('该内容已被发布者删除', '文章已被发布者删除'),
    ('此内容因违规无法查看', '文章因违规无法查看'),
    ('此内容被投诉且经审核涉嫌侵权', '文章因投诉无法查看'),
    ('链接已过期', '链接已过期'),
    ('轻触查看原文', '这是一条需要在微信内打开的跳转页'),
]


class FetchError(ValueError):
    pass


def clean_url(u):
    u = (u or '').strip().strip('<>()（）“”"\'，。；;')
    u = re.sub(r'[​‌‍﻿]', '', u)
    return u


def find_urls(text):
    """从文字里找出网址（按出现顺序去重）。"""
    out = []
    for m in re.finditer(r'https?://[A-Za-z0-9\-._~:/?#\[\]@!$&\'()*+,;=%]+', text or ''):
        u = m.group(0).rstrip('.,;:!?)]}\'"')
        if u not in out:
            out.append(u)
    return out


def _check_public(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ('http', 'https') or not p.hostname:
        raise FetchError('只支持 http/https 网址。')
    host = p.hostname
    if host == 'localhost' or host.endswith('.local') or host.endswith('.internal'):
        raise FetchError('不读取本机或内网地址。')
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise FetchError('域名无法解析（%s），网址可能有误。' % host) from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise FetchError('不读取本机或内网地址。')


class _Redirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 6

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, referer=None, timeout=20, limit=MAX_HTML, accept='text/html,application/xhtml+xml,*/*;q=0.8'):
    _check_public(url)
    headers = {'User-Agent': UA, 'Accept': accept, 'Accept-Language': 'zh-CN,zh;q=0.9', 'Accept-Encoding': 'gzip, deflate'}
    if referer:
        headers['Referer'] = referer
    opener = urllib.request.build_opener(_Redirect())
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(limit + 1)
            final = resp.geturl()
            ctype = resp.headers.get('Content-Type', '')
            enc = (resp.headers.get('Content-Encoding') or '').lower()
            code = resp.getcode()
    except urllib.error.HTTPError as e:
        raise FetchError('网页返回 HTTP %s。' % e.code) from None
    except FetchError:
        raise
    except (socket.timeout, TimeoutError):
        raise FetchError('网页响应超时。') from None
    except urllib.error.URLError as e:
        reason = getattr(e, 'reason', e)
        if isinstance(reason, FetchError):
            raise reason from None
        raise FetchError('打不开这个网页（%s）。' % type(reason).__name__) from None
    except (OSError, ValueError):
        raise FetchError('读取网页时连接中断。') from None
    if len(raw) > limit:
        raise FetchError('内容过大，已停止读取。')
    try:
        if enc == 'gzip':
            raw = gzip.decompress(raw)
        elif enc == 'deflate':
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
    except (OSError, zlib.error, EOFError):
        raise FetchError('网页内容解压失败。') from None
    return raw, final, ctype, code


def _decode(raw, ctype):
    m = re.search(r'charset=([\w\-]+)', ctype or '', re.I)
    cands = [m.group(1)] if m else []
    m = re.search(rb'<meta[^>]+charset=["\']?([\w\-]+)', raw[:4096], re.I)
    if m:
        cands.append(m.group(1).decode('ascii', 'ignore'))
    for enc in cands + ['utf-8', 'gb18030']:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode('utf-8', errors='replace')


class _Extract(HTMLParser):
    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.parts = []
        self.links = []
        self.images = []
        self.skip = 0
        self.href = None
        self.href_text = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in SKIP_TAGS:
            self.skip += 1
            return
        if self.skip:
            return
        if tag in BLOCK_TAGS:
            self.parts.append('\n')
        if tag == 'a' and a.get('href'):
            self.href = a['href']
            self.href_text = []
        if tag == 'img':
            src = a.get('data-src') or a.get('src') or ''
            if src and not src.startswith('data:'):
                u = urllib.parse.urljoin(self.base, html.unescape(src))
                if u.startswith('http') and u not in self.images:
                    self.images.append(u)

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag == 'a' and self.href:
            u = urllib.parse.urljoin(self.base, self.href)
            label = re.sub(r'\s+', ' ', ''.join(self.href_text)).strip()
            if u.startswith('http') and not any(x['url'] == u for x in self.links):
                self.links.append({'url': u, 'text': label[:60]})
            self.href = None
        if tag in BLOCK_TAGS:
            self.parts.append('\n')

    def handle_data(self, data):
        if self.skip:
            return
        self.parts.append(data)
        if self.href is not None:
            self.href_text.append(data)

    def text(self):
        t = ''.join(self.parts).replace('\xa0', ' ')
        t = re.sub(r'[ \t\r\f\v]+', ' ', t)
        t = re.sub(r' ?\n ?', '\n', t)
        return re.sub(r'\n{3,}', '\n\n', t).strip()


def _extract(fragment, base):
    p = _Extract(base)
    try:
        p.feed(fragment)
        p.close()
    except Exception:
        pass
    return p.text(), p.links, p.images


def _meta(doc, *names):
    for n in names:
        m = re.search(r'<meta[^>]+(?:property|name)=["\']%s["\'][^>]*content=["\']([^"\']*)["\']' % re.escape(n), doc, re.I) or \
            re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']%s["\']' % re.escape(n), doc, re.I)
        if m and m.group(1).strip():
            return html.unescape(m.group(1)).strip()
    return ''


def _weixin(doc, url):
    out = {'kind': 'weixin', 'account': '', 'published': ''}
    title = _meta(doc, 'og:title', 'twitter:title')
    if not title:
        m = re.search(r'var\s+msg_title\s*=\s*[\'"](.*?)[\'"]\s*(?:\.html\(|;)', doc, re.S)
        title = html.unescape(m.group(1)).strip() if m else ''
    out['title'] = title
    m = re.search(r'id=["\']js_name["\'][^>]*>\s*([^<]+?)\s*<', doc) or re.search(r'var\s+nickname\s*=\s*(?:htmlDecode\()?["\']([^"\']+)["\']', doc)
    if m:
        out['account'] = html.unescape(m.group(1)).strip()
    m = re.search(r'var\s+ct\s*=\s*["\'](\d{9,11})["\']', doc) or re.search(r'["\']?create_time["\']?\s*[:=]\s*["\']?(\d{9,11})', doc)
    if m:
        try:
            out['published'] = datetime.datetime.fromtimestamp(int(m.group(1))).strftime('%Y-%m-%d')
        except (ValueError, OverflowError, OSError):
            pass
    start = re.search(r'<div[^>]+id=["\']js_content["\'][^>]*>', doc)
    body = ''
    if start:
        rest = doc[start.end():]
        end = None
        for marker in ('id="js_pc_qr_code"', "id='js_pc_qr_code'", 'id="js_tags_preview_toast"', 'id="js_tags"',
                       'class="rich_media_tool', 'id="js_sponsor_ad_area"', '<script'):
            i = rest.find(marker)
            if i > 0 and (end is None or i < end):
                end = i
        body = rest[:end] if end else rest
    text, links, images = _extract(body, url)
    m = re.search(r'var\s+msg_source_url\s*=\s*[\'"]([^\'"]+)[\'"]', doc)   # 文末“阅读原文”：转载文章常常指向原始公告或网申系统
    if m:
        src = html.unescape(m.group(1)).strip().replace('\\x26', '&').replace('&amp;', '&')
        if re.match(r'^https?://', src) and not any(x['url'] == src for x in links):
            links.insert(0, {'url': src, 'text': '阅读原文'})
    out.update({'text': text, 'links': links, 'images': images})
    if len(text) < 30 and not images:
        probe = re.sub(r'<[^>]+>', ' ', doc)
        for needle, why in WEIXIN_BLOCKS:
            if needle in probe:
                out['blocked'] = why
                break
        else:
            out['blocked'] = '没有读到文章正文（可能需要在微信里打开，或页面由脚本加载）'
    return out


def fetch_page(url):
    """返回 {url, final_url, kind, title, account, published, text, links, images, note}。失败抛 FetchError。"""
    url = clean_url(url)
    if not re.match(r'^https?://', url):
        raise FetchError('不是完整的网址。')
    raw, final, ctype, _ = _open(url)
    if 'image/' in ctype:
        raise FetchError('这个链接是一张图片，请把图片保存后用“截图/图片”方式识别。')
    doc = _decode(raw, ctype)
    host = urllib.parse.urlsplit(final).hostname or ''
    if host.endswith('mp.weixin.qq.com'):
        out = _weixin(doc, final)
    else:
        title = _meta(doc, 'og:title') or (re.search(r'<title[^>]*>(.*?)</title>', doc, re.S | re.I) or [None, ''])[1]
        m = re.search(r'<body[^>]*>(.*)</body>', doc, re.S | re.I)
        text, links, images = _extract(m.group(1) if m else doc, final)
        out = {'kind': 'html', 'title': html.unescape(re.sub(r'\s+', ' ', title)).strip(), 'account': '', 'published': '',
               'text': text, 'links': links, 'images': images}
    out['url'] = url
    out['final_url'] = final
    note = ''
    if out.get('blocked'):
        note = out['blocked']
    elif len(out['text']) < 200 and out['images']:
        note = '正文文字很少，内容主要在图片里（%d 张）' % len(out['images'])
    elif len(out['text']) < 200:
        note = '只读到很少的文字，页面可能需要登录或由脚本加载'
    out['note'] = note
    out['text'] = out['text'][:60000]
    out['links'] = out['links'][:80]
    out['images'] = out['images'][:40]
    return out


def fetch_image(url, referer=None):
    """下载一张图片，返回 (bytes, mime)。"""
    raw, _, ctype, _ = _open(url, referer=referer, timeout=20, limit=MAX_IMAGE, accept='image/*,*/*;q=0.5')
    mime = sniff_image(raw)
    if not mime:
        raise FetchError('不是可识别的图片。')
    return raw, mime


def sniff_image(raw):
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if raw.startswith(b'\xff\xd8'):
        return 'image/jpeg'
    if raw.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'image/webp'
    return ''


def resolve_redirect(url, max_hops=5):
    """展开短链：只看跳转，不下载正文。返回最终网址；失败返回原网址。"""
    cur = clean_url(url)
    try:
        for _ in range(max_hops):
            _check_public(cur)

            class _Stop(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            opener = urllib.request.build_opener(_Stop())
            req = urllib.request.Request(cur, headers={'User-Agent': UA}, method='GET')
            try:
                with opener.open(req, timeout=10) as resp:
                    resp.read(0)
                    return cur
            except urllib.error.HTTPError as e:
                loc = e.headers.get('Location') if e.code in (301, 302, 303, 307, 308) else None
                if not loc:
                    return cur
                cur = urllib.parse.urljoin(cur, loc)
        return cur
    except Exception:
        return cur


def probe(url):
    """粗查一个网址能否打开：{'ok': bool, 'detail': str}。用于网址识别候选之间的佐证，不作为唯一依据。"""
    try:
        raw, final, ctype, code = _open(clean_url(url), timeout=12, limit=MAX_HTML)
    except FetchError as e:
        return {'ok': False, 'detail': str(e)}
    doc = _decode(raw[:200000], ctype)
    host = urllib.parse.urlsplit(final).hostname or ''
    if host.endswith('mp.weixin.qq.com'):
        plain = re.sub(r'<[^>]+>', ' ', doc)
        for needle, why in WEIXIN_BLOCKS[:5]:
            if needle in plain and 'js_content' not in doc:
                return {'ok': False, 'detail': why}
    title = (re.search(r'<title[^>]*>(.*?)</title>', doc, re.S | re.I) or [None, ''])[1]
    title = html.unescape(re.sub(r'\s+', ' ', title)).strip()[:60]
    if re.search(r'404|not found|页面不存在|无法找到', title, re.I):
        return {'ok': False, 'detail': '页面标题提示不存在：' + title}
    return {'ok': True, 'detail': title or ('HTTP %s' % code)}
