# -*- coding: utf-8 -*-
"""AI找工作 · 高校就业网深挖。

为什么要有这个模块
------------------
很多高校就业网的招聘列表是“空页面 + 页面脚本再向后端要 JSON”，
有的要等页面脚本跑完才有内容，普通抓取拿到的是空页面。
所以联网搜索引擎搜不到、`web_fetch` 读不到，只给域名时 AI 也找不到“招聘信息”在哪。

做法（不针对某一家系统写死，靠通用规则）
--------------------------------------
1. 用网申助手的“专用浏览器”（cdp.py，同一个端口和资料目录）开一个后台标签页，正常打开网站，
   只读公开的招聘列表；要登录才能看的不碰。
2. 发现列表页：给了首页时，读页面上所有链接（含隐藏的下拉菜单），按“招聘信息 / 职位 / 实习 / 招聘公告…”
   打分，挑分最高的几个（`score_link`）。直接给了列表页网址就从它开始。认出过的列表页记在
   `data/finder/campus_sites.json`，下次直接用（`refresh=True` 重新找）。
3. 读列表：打开列表页时记录页面自己发出的数据请求（CDP Network），在返回的 JSON 里找“由对象组成、
   有标题字段”的数组，并要求其中的标题确实显示在页面上（`pick_json_list`）——这样不管接口叫什么、
   字段叫 title / jobName / zwmc，都能认出来。字段映射见 `map_item`。数据里没给详情网址时，按标题
   在页面上找到对应链接，学出“网址里哪一段是这条的编号”，套到其余条目上（`learn_template`）。
   页面没有数据接口（老式的服务器直出页面）就从页面结构里找“重复出现、带日期的一组链接”（domList）。
4. 翻页：点页面自己的“下一页”/下一个页码（只点像翻页的按钮，危险词不点），记录新的数据请求再读一遍。
   到了页数上限、整页都超过时限、没有新条目、没有下一页就停。
5. 结果统一成和 `web_search` 一样的 `{title, url, snippet, summary, date, site}`，交给 AI找工作原有的
   规则过滤和去重（见过的不再交给模型，每条单独一次对话）。
6. 详情：`read_page(url)` 用同一个浏览器打开详情页，取正文（最大的文字块），给深读用。

不做的事：不登录、不填表、不提交、不点收藏 / 申请 / 登录；不调模型（发现和识别全靠规则，不花 token）；
不把任何密钥或个人信息带到网站上。只用 Python 标准库。
"""
import datetime as _dt
import json
import os
import re
import threading
import time
import urllib.parse

import cdp
import paths

PAGE_JS_PATH = os.path.join(paths.APP, 'campus_page.js')
RECIPES_PATH = paths.data('finder', 'campus_sites.json')

DEFAULTS = {
    'max_lists': 3,       # 从首页最多深挖几个列表页（招聘信息、实习信息、招聘公告……）
    'max_pages': 5,       # 每个列表最多翻几页
    'max_items': 200,     # 一个网站一次最多带回多少条
    'max_age_days': 60,   # 发布超过多少天的不要（AI找工作侧重点里的时限）
    'include_events': False,  # 宣讲会 / 双选会 / 招聘会列表也挖
    'page_timeout': 20,   # 打开一页最多等几秒
}


_ALLOW_LOCAL = False   # 只给测试用（测试用本机假网站）


class CampusError(ValueError):
    """给用户看的错误。"""


# ------------------------------------------------------------------ 发现列表页：给链接打分
STRONG = [('招聘信息', 10), ('职位信息', 10), ('岗位信息', 9), ('招聘公告', 9), ('就业信息', 7), ('校园招聘', 8),
          ('单位招聘', 8), ('招聘职位', 9), ('职位列表', 9), ('岗位列表', 9), ('实习信息', 7), ('实习岗位', 7),
          ('最新招聘', 8), ('在线招聘', 7), ('招聘', 5), ('职位', 5), ('岗位', 4), ('实习', 3), ('就业', 1),
          ('公务员', 5), ('选调', 5), ('事业单位', 4), ('国际组织', 4)]
EVENTS = [('宣讲会', 6), ('双选会', 6), ('招聘会', 6), ('专场', 4), ('空中宣讲', 6)]
NEGATIVE = re.compile(r'(登录|注册|登陆|退出|政策|法规|指导|咨询|下载|关于|校友|创业|统计|报告|手续|派遣|档案|签约|生源|'
                      r'通知公告|新闻|动态|服务指南|办事|流程|帮助|联系|地图|简介|领导|机构|English|首页|更多|'
                      r'单位用户|企业用户|单位登录|发布|收藏|我的|简历|测评|课程|讲座)', re.I)
URL_HINT = re.compile(r'(recruit|job|position|zhaopin|career|employ|zpxx|zwxx|jobs|campus|shixi|intern|xjh|teachin|jobfair)', re.I)
URL_EVENT = re.compile(r'(fair|teachin|xjh|sxh|meeting|preach|careertalk)', re.I)
PLATFORM_HOST = re.compile(r'(\.91job\.org\.cn|\.bysjy\.com\.cn|\.ncss\.cn|\.jysd\.com|\.yjxt\.cn|\.career\.|\.job\.|\.jy\.|^job\.|^career\.|^jy\.)$|'
                           r'(91job\.org\.cn|bysjy\.com\.cn|ncss\.cn|jysd\.com)$', re.I)


def _reg_domain(host):
    """粗略的“注册域名”：xxx.edu.cn / xxx.com.cn 取后三段，其余取后两段。"""
    parts = (host or '').lower().split('.')
    if len(parts) >= 3 and parts[-2] in ('edu', 'com', 'gov', 'org', 'net', 'ac') and len(parts[-1]) == 2:
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


def same_site(url, base):
    h1 = urllib.parse.urlsplit(url).hostname or ''
    h2 = urllib.parse.urlsplit(base).hostname or ''
    return bool(h1) and (_reg_domain(h1) == _reg_domain(h2) or bool(PLATFORM_HOST.search(h1)))


def score_link(link, base, include_events=False):
    """一个链接像不像“招聘信息列表页”。link: {text, title, href, menu}。返回分数（≤0 不要）。"""
    text = (link.get('text') or link.get('title') or '').strip()
    href = link.get('href') or ''
    if not text or len(text) > 16 or not re.match(r'^https?://', href):
        return 0
    if not same_site(href, base):
        return 0
    if re.search(r'\.(pdf|docx?|xlsx?|zip|rar|jpg|png)(\?|$)', href, re.I):
        return 0
    s = 0
    for w, v in STRONG:
        if w in text:
            s = max(s, v)
    ev = 0
    for w, v in EVENTS:
        if w in text:
            ev = max(ev, v)
    if ev:
        s = max(s, ev if include_events else 0)
        if not include_events:
            return 0
    if s and NEGATIVE.search(text):
        s -= 6
    path = urllib.parse.urlsplit(href).path + '?' + urllib.parse.urlsplit(href).query
    if URL_HINT.search(path):
        s += 2
    if not include_events and URL_EVENT.search(path):
        s -= 4
    menu = link.get('menu') or ''
    if re.search(r'(学生|毕业生|求职|就业信息|招聘)', menu):
        s += 1
    if re.search(r'(单位|企业|用人单位)', menu) and not re.search(r'学生|毕业生', menu):
        s -= 3
    if re.search(r'(detail|show|view|info\?id=|content|article)', path, re.I) and not URL_HINT.search(path):
        s -= 2   # 像某一条的详情页，不像列表
    return s


def pick_list_pages(links, base, limit=3, include_events=False):
    scored = {}
    for ln in links or []:
        s = score_link(ln, base, include_events)
        if s < 5:
            continue
        u = _strip_frag(ln['href'])
        if u not in scored or scored[u]['score'] < s:
            scored[u] = {'url': u, 'text': ln.get('text') or ln.get('title') or '', 'score': s}
    out = sorted(scored.values(), key=lambda x: (-x['score'], len(x['url'])))
    return out[:limit]


def _strip_frag(u):
    return u.split('#', 1)[0] if '#' in u and not re.search(r'#/', u) else u


# ------------------------------------------------------------------ 认出 JSON 里的列表
TITLE_KEYS = re.compile(r'^(title|name|jobname|job_name|jobtitle|positionname|position_name|zwmc|gwmc|recruittitle|'
                        r'zpbt|bt|subject|xjhmc|xjhzt|zphmc|recruitmentname|recruitname|topic|headline|jobs?_?title|zw)$', re.I)
TITLE_SOFT = re.compile(r'(title|name|mc|bt|subject)$', re.I)
COMPANY_KEYS = re.compile(r'^(corporationname|companyname|company|corpname|recname|dwmc|unitname|enterprisename|'
                          r'orgname|employer|company_name|corp_name|qymc|dw|danwei)$', re.I)
COMPANY_OBJ = re.compile(r'^(corporationinfo|company|corp|enterprise|unit|employer|org)(info)?$', re.I)
DATE_SUFFIX = re.compile(r'(time|date|sj|rq|at|day|str)$', re.I)
DATE_PRI = [re.compile(r'(publish|release|fbsj|fbrq|issue|pub)', re.I), re.compile(r'(create|cjsj|add(?!ress))', re.I),
            re.compile(r'(start|begin|hold|meeting|xjsj|zph)', re.I), re.compile(r'(update|modify|post|send)', re.I)]
DATE_KEYS = re.compile(r'^(date|time|pubdate|ctime|rq|sj|fbsj|fbrq)$|((publish|pub|release|create|update|start|begin|hold|post|issue|send|add(?!ress)).*(time|date|sj|rq|at|day|str)$)', re.I)
END_KEYS = re.compile(r'(end|deadline|expire|close|jzsj|jzrq|stop).*(time|date|sj|rq|day|str)$|^(jzsj|jzrq|deadline)$', re.I)
URL_KEYS = re.compile(r'^(url|detailsurl|detailurl|detail_url|link|href|linkurl|jumpurl|pageurl|weburl|shareurl)$', re.I)
ID_KEYS = re.compile(r'(^id$|id$|^uuid$|code$|^bh$|^key$)', re.I)
EXTRA_KEYS = [  # (显示名, 字段名正则)
    ('学历', re.compile(r'^(education|degree|degreename|xl|xlyq|educationname|edu)$', re.I)),
    ('专业', re.compile(r'^(majorname|major|zy|zyyq|professional|specialty)$', re.I)),
    ('地点', re.compile(r'^(city|cityname|areacodename|area|address|workplace|workcity|location|gzdd|place|areaname|addr)$', re.I)),
    ('人数', re.compile(r'^(positionnum|headcount|zprs|num|recruitnum|count)$', re.I)),
    ('单位性质', re.compile(r'^(corporationnaturevalue|recproperty|nature|dwxz|property|companytype)$', re.I)),
    ('薪资', re.compile(r'^(salary|pay|monthpay|xz|xc|wage)$', re.I)),
]
NOISE_KEY = re.compile(r'(logo|img|image|pic|photo|icon|flag|sort|top|status|state|type|ids?$|url|href|link|token|del|audit|'
                       r'priority|level|count|view|click|browse|hit)', re.I)


def _walk_arrays(obj, path='', depth=0, out=None):
    out = [] if out is None else out
    if depth > 5:
        return out
    if isinstance(obj, list):
        dicts = [x for x in obj if isinstance(x, dict)]
        if len(dicts) >= 2 and len(dicts) >= len(obj) * 0.8:
            out.append((path or '$', dicts))
        for i, x in enumerate(obj[:3]):
            _walk_arrays(x, '%s[%d]' % (path, i), depth + 1, out)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (list, dict)):
                _walk_arrays(v, (path + '.' if path else '') + str(k), depth + 1, out)
    return out


def _str(v):
    if v is None or isinstance(v, (dict, list, bool)):
        return ''
    return re.sub(r'\s+', ' ', str(v)).strip()


def _has_cjk(s):
    return bool(re.search(r'[一-鿿]', s or ''))


def title_key(rows):
    """在一组对象里挑“标题”字段：优先名字像标题的，其次中文多、长度 4–120 的字符串字段。"""
    best, best_score = None, 0
    keys = {}
    for r in rows[:30]:
        for k, v in r.items():
            s = _str(v)
            if not s:
                continue
            keys.setdefault(k, []).append(s)
    for k, vals in keys.items():
        if len(vals) < max(2, len(rows[:30]) * 0.6):
            continue
        if NOISE_KEY.search(k) and not TITLE_KEYS.match(k):
            continue
        cjk = sum(1 for s in vals if _has_cjk(s)) / float(len(vals))
        avg = sum(len(s) for s in vals) / float(len(vals))
        if avg < 3 or avg > 160 or re.match(r'^https?://', vals[0]):
            continue
        uniq = len(set(vals)) / float(len(vals))
        score = cjk * 3 + uniq * 2 + min(avg, 40) / 20.0
        if TITLE_KEYS.match(k):
            score += 4
        elif TITLE_SOFT.search(k):
            score += 1.5
        if COMPANY_KEYS.match(k):
            score -= 1.5   # 单位名也像标题，但更该当“单位”
        if score > best_score:
            best, best_score = k, score
    return best, best_score


def pick_json_list(responses, page_titles_fn=None):
    """responses: [{url, body(已解析的 JSON), ...}]。返回最像“这页招聘列表”的 {resp, path, rows, tkey, score}。

    page_titles_fn(titles) → 这些标题有几个出现在页面上（用来确认这组数据就是页面上的列表）。"""
    cands = []
    for resp in responses:
        for path, rows in _walk_arrays(resp.get('body')):
            tk, ts = title_key(rows)
            if not tk:
                continue
            score = ts + min(len(rows), 30) / 10.0
            sample = rows[0]
            if any(DATE_KEYS.search(k) for k in sample):
                score += 1.5
            if any(URL_KEYS.match(k) for k in sample) or any(ID_KEYS.search(k) for k in sample):
                score += 1
            if re.search(r'(menu|nav|dict|code|area|city|industry|category|link|banner|friend|cms|footer|header|column|channel|tree)',
                         urllib.parse.urlsplit(resp.get('url', '')).path + ' ' + path, re.I):
                score -= 3
            cands.append({'resp': resp, 'path': path, 'rows': rows, 'tkey': tk, 'score': score})
    if not cands:
        return None
    cands.sort(key=lambda c: -c['score'])
    if page_titles_fn:
        for c in cands[:6]:
            titles = [_str(r.get(c['tkey'])) for r in c['rows'][:15]]
            try:
                hit = int(page_titles_fn(titles) or 0)
            except Exception:
                hit = 0
            c['shown'] = hit
            c['score'] += min(hit, 10) * 1.2 if hit >= 2 else -2
        cands.sort(key=lambda c: -c['score'])
    best = cands[0]
    return best if best['score'] >= 4 else None


def parse_date(v):
    """各种日期写法 → 'YYYY-MM-DD'；认不出返回 ''。支持毫秒 / 秒时间戳。"""
    if v is None or isinstance(v, bool):
        return ''
    if isinstance(v, (int, float)) or re.match(r'^\d{10}(\d{3})?$', str(v).strip()):
        n = float(v)
        if n > 1e12:
            n /= 1000.0
        if 946684800 <= n <= 4102444800:   # 2000–2100
            return _dt.datetime.fromtimestamp(n).strftime('%Y-%m-%d')
        return ''
    if isinstance(v, dict):   # 有的接口给 {time: 毫秒} 或 {year, month, date}
        if 'time' in v:
            return parse_date(v['time'])
        return ''
    m = re.search(r'(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})', str(v))
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return '%04d-%02d-%02d' % (y, mo, d)
    return ''


def _first(row, rx, want=None):
    for k, v in row.items():
        if rx.search(k) if rx.pattern.startswith('(') else rx.match(k):
            if want == 'date':
                d = parse_date(v)
                if d:
                    return d
            else:
                s = _str(v)
                if s:
                    return s
    return ''


def map_item(row, tkey, base_url):
    """一条 JSON → {title, url, date, deadline, company, snippet, id}。"""
    title = _str(row.get(tkey))[:200]
    company = _first(row, COMPANY_KEYS)
    if not company:
        for k, v in row.items():
            if isinstance(v, dict) and COMPANY_OBJ.match(k):
                company = _str(v.get('name') or v.get('companyName') or v.get('corporationName'))
                if company:
                    break
    date = ''
    end = ''
    dates = []   # (优先级, 日期)：发布 > 创建 > 开始 > 更新
    for k, v in row.items():
        if END_KEYS.search(k):
            end = end or parse_date(v)
            continue
        if not DATE_KEYS.search(k):
            continue
        d = parse_date(v)
        if d:
            pri = next((i for i, rx in enumerate(DATE_PRI) if rx.search(k)), len(DATE_PRI))
            dates.append((pri, d))
    if dates:
        date = min(dates)[1]
    url = ''
    for k, v in row.items():
        if URL_KEYS.match(k) and isinstance(v, str) and v.strip() and not v.strip().lower().startswith('javascript'):
            url = urllib.parse.urljoin(base_url, v.strip())
            if re.match(r'^https?://', url):
                sp = urllib.parse.urlsplit(url)
                url = urllib.parse.urlunsplit((sp.scheme, sp.netloc, re.sub(r'/{2,}', '/', sp.path), sp.query, sp.fragment))
                break
            url = ''
    rid = ''
    for k, v in row.items():
        if ID_KEYS.search(k) and not COMPANY_OBJ.match(k) and isinstance(v, (str, int)) and len(str(v)) >= 3:
            if re.search(r'(corp|company|rec|unit|org|dw|user|area|city|type)', k, re.I) and k.lower() != 'id':
                continue
            rid = str(v)
            if k.lower() in ('id', 'jobid', 'positionid', 'recruitmentid', 'uuid'):
                break
    bits = []
    if company and company not in title:
        bits.append('单位：' + company)
    used = {tkey}
    for label, rx in EXTRA_KEYS:
        for k, v in row.items():
            if k in used or not rx.match(k):
                continue
            s = _str(v)
            if s and len(s) <= 60:
                bits.append('%s：%s' % (label, s))
                used.add(k)
                break
    if row.get('lowMonthPay') or row.get('highMonthPay'):   # 国家大学生就业服务平台的薪资是两个字段（千元 / 月）
        bits.append('薪资：%s-%sK/月' % (_str(row.get('lowMonthPay')), _str(row.get('highMonthPay'))))
    if date:
        bits.append('发布：' + date)
    if end:
        bits.append('截止：' + end)
    return {'title': title, 'url': url, 'date': date, 'deadline': end, 'company': company, 'snippet': '｜'.join(bits)[:400], 'id': rid}


def learn_template(items, hrefs):
    """items 里有的没网址：用页面上按标题找到的链接 hrefs（与 items 对齐），学出“编号在网址里的位置”。

    例：编号 Ab12Cd34Ef56Gh78Jk90Lm、链接 /student/jobs/Ab12Cd34Ef56Gh78Jk90Lm/detail.html
       → 模板 /student/jobs/{id}/detail.html。至少两条对上才采用。"""
    votes = {}
    for it, h in zip(items, hrefs):
        if not h or not it.get('id') or it['id'] not in h:
            continue
        tpl = h.replace(it['id'], '{id}', 1)
        votes[tpl] = votes.get(tpl, 0) + 1
    if not votes:
        return ''
    tpl, n = max(votes.items(), key=lambda kv: kv[1])
    return tpl if n >= 2 or (n == 1 and len(items) == 1) else ''


def fill_urls(items, hrefs, tpl):
    for it, h in zip(items, hrefs + [''] * (len(items) - len(hrefs))):
        if it.get('url'):
            continue
        if h:
            it['url'] = h
        elif tpl and it.get('id'):
            it['url'] = tpl.replace('{id}', urllib.parse.quote(it['id'], safe=''))
    return items


# ------------------------------------------------------------------ 浏览器标签页（带网络记录）
class Tab(object):
    """专用浏览器里的一个后台标签页，记录页面自己发出的数据请求和返回。用完 close()。"""

    def __init__(self, port):
        self.port = port
        t = cdp.open_tab(port, 'about:blank')
        if not isinstance(t, dict) or not t.get('webSocketDebuggerUrl'):
            raise CampusError('没能在专用浏览器里开新标签页。')
        self.target = {'id': t['id'], 'ws': t['webSocketDebuggerUrl']}
        self.page = cdp.Page(port, self.target)
        self._lock = threading.Lock()
        self.reqs = {}          # requestId → {url, method, post, type, status, mime, done}
        self.inflight = set()
        self.last_net = time.time()
        self.page.session.listeners.append(self._on)
        self.page.session.call('Network.enable', {'maxPostDataSize': 65536})
        self._js = None

    def _on(self, method, p, sid):
        if not method or not method.startswith('Network.'):
            return
        rid = p.get('requestId')
        with self._lock:
            if method == 'Network.requestWillBeSent':
                rq = p.get('request') or {}
                typ = p.get('type') or ''
                self.reqs[rid] = {'url': rq.get('url', ''), 'method': rq.get('method', 'GET'), 'post': rq.get('postData') or '',
                                  'type': typ, 'status': 0, 'mime': '', 'done': False, 'seq': len(self.reqs), 't': time.time()}
                if typ in ('XHR', 'Fetch', 'Document', 'Script'):
                    self.inflight.add(rid)
                self.last_net = time.time()
            elif method == 'Network.responseReceived':
                r = self.reqs.get(rid)
                if r is not None:
                    resp = p.get('response') or {}
                    r['status'] = resp.get('status', 0)
                    r['mime'] = resp.get('mimeType', '')
                    if p.get('type'):
                        r['type'] = p['type']
            elif method in ('Network.loadingFinished', 'Network.loadingFailed'):
                r = self.reqs.get(rid)
                if r is not None:
                    r['done'] = method == 'Network.loadingFinished'
                self.inflight.discard(rid)
                self.last_net = time.time()

    def mark(self):
        with self._lock:
            return len(self.reqs)

    def goto(self, url, timeout=20):
        if not re.match(r'^https?://', url or ''):
            raise CampusError('只能打开 http(s) 网址。')
        self._js = None
        self.page.navigate(url)
        time.sleep(0.4)
        self.settle(timeout)
        for _ in range(2):   # 有的页面先空着、脚本跑完再刷新：再等一下
            try:
                n = self.page.evaluate('(document.body && document.body.innerText || "").length', timeout=5) or 0
            except cdp.BrowserError:
                n = 0
            if n >= 40:
                break
            time.sleep(1.5)
            self._js = None
            self.settle(timeout)

    def settle(self, timeout=20, quiet=1.0):
        """等页面加载完、数据请求都回来、网络安静 quiet 秒。"""
        end = time.time() + timeout
        while time.time() < end:
            try:
                rs = self.page.evaluate('document.readyState', timeout=5)
            except cdp.BrowserError:
                rs = ''
            with self._lock:
                now = time.time()
                busy = any(now - self.reqs[r]['t'] < 8 for r in self.inflight if r in self.reqs)   # 长连接不算
                idle = now - self.last_net
            if rs == 'complete' and not busy and idle >= quiet:
                return True
            time.sleep(0.25)
        return False

    def js(self, fn, *args, **kw):
        if not self._js:
            with open(PAGE_JS_PATH, encoding='utf-8') as f:
                src = f.read()
            self.page.evaluate(src, timeout=10, await_promise=False)
            self._js = True
        expr = 'window.__tdCS ? window.__tdCS.%s(%s) : {"__missing": true}' % (fn, ','.join(json.dumps(a, ensure_ascii=False) for a in args))
        out = self.page.evaluate(expr, timeout=kw.get('timeout', 15))
        if isinstance(out, dict) and out.get('__missing'):
            self._js = None
            if kw.get('_retry'):
                return None
            kw['_retry'] = True
            return self.js(fn, *args, **kw)
        return out

    def json_since(self, mark=0):
        """mark 之后收到的 JSON 返回：[{url, method, post, body}]。"""
        with self._lock:
            items = [(rid, dict(r)) for rid, r in self.reqs.items() if r['seq'] >= mark and r['done']]
        out = []
        for rid, r in sorted(items, key=lambda x: x[1]['seq']):
            if r['type'] not in ('XHR', 'Fetch', 'Other', '') and 'json' not in r['mime']:
                continue
            if r['status'] and not (200 <= r['status'] < 300):
                continue
            if re.search(r'\.(js|css|png|jpe?g|gif|svg|woff2?|ico|html?)(\?|$)', urllib.parse.urlsplit(r['url']).path, re.I) and 'json' not in r['mime']:
                continue
            try:
                b = self.page.session.call('Network.getResponseBody', {'requestId': rid}, timeout=10)
            except cdp.BrowserError:
                continue
            text = b.get('body') or ''
            if b.get('base64Encoded'):
                continue
            text = text.strip()
            m = re.match(r'^[\w$.]+\((.*)\)\s*;?$', text, re.S)   # JSONP
            if m:
                text = m.group(1)
            if not text[:1] in '{[':
                continue
            try:
                body = json.loads(text)
            except ValueError:
                continue
            out.append({'url': r['url'], 'method': r['method'], 'post': r['post'], 'body': body})
        return out

    def close(self):
        try:
            self.page.close()
        except Exception:
            pass
        try:
            cdp.http_json(self.port, '/json/close/%s' % self.target['id'], timeout=3)
        except Exception:
            pass


# ------------------------------------------------------------------ 主流程
def _browser(port=None, browser_path=None):
    """确保专用浏览器开着（和网申助手同一个）。返回端口。"""
    if port is None or browser_path is None:
        try:
            import autofill
            st = autofill.load_settings()
            port = port or st.get('browser_port') or cdp.DEFAULT_PORT
            browser_path = st.get('browser_path', '') if browser_path is None else browser_path
        except Exception:
            port = port or cdp.DEFAULT_PORT
            browser_path = browser_path or ''
    if not cdp.version(port):
        cdp.launch('', port=port, browser_path=browser_path or '')
    return port


def normalize_start(s):
    s = (s or '').strip()
    if not s:
        raise CampusError('请填高校就业网的网址或域名，例如 job.example.edu.cn。')
    if not re.match(r'^https?://', s, re.I):
        s = 'https://' + s.lstrip('/')
    parts = urllib.parse.urlsplit(s)
    if not parts.hostname or '.' not in parts.hostname:
        raise CampusError('网址看不懂：%s' % s[:80])
    if re.match(r'^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)', parts.hostname) and not _ALLOW_LOCAL:
        raise CampusError('不能打开内网地址。')
    return s


def _is_home(url):
    p = urllib.parse.urlsplit(url)
    return p.path in ('', '/') or bool(re.search(r'/(index|default|main|home)(\.\w+)?$', p.path, re.I)) and not p.query


def load_recipes(path=None):
    try:
        with open(path or RECIPES_PATH, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_recipe(host, recipe, path=None):
    path = path or RECIPES_PATH
    d = load_recipes(path)
    d[host] = recipe
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _too_old(date, cutoff):
    return bool(date and cutoff and date < cutoff)


def read_list(tab, url, opts, cutoff, log, stop):
    """读一个列表页（含翻页）。返回 {items, how, pages, note}。"""
    mark = tab.mark()
    tab.goto(url, opts['page_timeout'])
    items, seen, pages, how, note = [], set(), 0, '', ''
    tpl = ''
    endpoint = ''
    while pages < opts['max_pages'] and len(items) < opts['max_items']:
        if stop and stop():
            note = '已停止'
            break
        pages += 1
        got = []
        resps = tab.json_since(mark)
        if endpoint:   # 翻页后只看同一个接口
            resps = [r for r in resps if urllib.parse.urlsplit(r['url']).path == endpoint] or resps
        best = pick_json_list(resps, lambda titles: tab.js('hasText', titles))
        if best:
            how = 'json'
            endpoint = urllib.parse.urlsplit(best['resp']['url']).path
            page_url = tab.page.evaluate('location.href') or url
            got = [map_item(r, best['tkey'], page_url) for r in best['rows']]
            got = [g for g in got if g['title']]
            need = [g for g in got if not g['url']]
            if need:
                hrefs = tab.js('hrefFor', [g['title'] for g in got]) or []
                tpl = tpl or learn_template(got, hrefs)
                fill_urls(got, hrefs, tpl)
        else:
            dl = tab.js('domList', 80) or {}
            if dl.get('items'):
                how = how or 'dom'
                for d in dl['items']:
                    got.append({'title': d['title'], 'url': d['href'], 'date': parse_date(d.get('date')), 'deadline': '',
                                'company': '', 'snippet': (d.get('extra') or '')[:200], 'id': ''})
        fresh = []
        for g in got:
            k = g['url'] or g['title']
            if k in seen:
                continue
            seen.add(k)
            fresh.append(g)
        if log:
            log('  第 %d 页：%d 条（%s）' % (pages, len(fresh), {'json': '数据接口', 'dom': '页面结构'}.get(how, '没认出列表')))
        if not fresh:
            if pages == 1 and not got:
                note = '没认出列表'
            break
        items += fresh
        dated = [g for g in fresh if g['date']]
        if cutoff and dated and all(_too_old(g['date'], cutoff) for g in dated):
            note = '后面的都超过时限'
            break
        mark = tab.mark()
        try:
            r = tab.js('next') or {}
        except cdp.BrowserError:
            r = {}
        if not r.get('clicked'):
            note = note or ('只有一页' if pages == 1 else '没有下一页了')
            break
        time.sleep(0.5)
        tab.settle(opts['page_timeout'])
    return {'items': items, 'how': how, 'pages': pages, 'note': note, 'template': tpl}


def crawl(start, opts=None, port=None, browser_path=None, recipes_path=None, refresh=False, log=None, stop=None, today=None):
    """深挖一个高校就业网。start：域名、首页或列表页网址。

    返回 {site, lists: [{url, text, how, pages, count, note}], items: [{title, url, snippet, summary, date, site, ...}], notes}。
    items 的格式同 web_search 的结果，可以直接交给 job_finder 的规则过滤。"""
    o = dict(DEFAULTS)
    o.update({k: v for k, v in (opts or {}).items() if k in DEFAULTS and v is not None})
    start = normalize_start(start)
    host = urllib.parse.urlsplit(start).hostname.lower()
    today = today or _dt.date.today()
    cutoff = (today - _dt.timedelta(days=int(o['max_age_days']))).isoformat() if o['max_age_days'] else ''
    port = _browser(port, browser_path)
    notes = []
    tab = Tab(port)
    try:
        recipe = None if refresh else load_recipes(recipes_path).get(host)
        targets = []
        if recipe and recipe.get('lists') and (_is_home(start) or start.rstrip('/') == ('https://' + host)):
            targets = [{'url': x['url'], 'text': x.get('text', '')} for x in recipe['lists']][:o['max_lists']]
            if log:
                log('用上次认出的列表页：%s' % '、'.join(t['text'] or t['url'] for t in targets))
        if not targets:
            if log:
                log('打开 %s' % start)
            tab.goto(start, o['page_timeout'])
            here = tab.page.evaluate('location.href') or start
            if not _is_home(start):
                targets.append({'url': here, 'text': '给定的页面'})
            links = tab.js('links') or []
            for c in pick_list_pages(links, here, o['max_lists'] + 2, o['include_events']):
                if all(_strip_frag(c['url']) != _strip_frag(t['url']) for t in targets):
                    targets.append(c)
            targets = targets[:o['max_lists']]
            if log:
                log('找到的列表页：%s' % ('、'.join('%s（%s）' % (t['text'], t['url']) for t in targets) or '没有'))
            if not targets:
                notes.append('首页上没找到像“招聘信息”的链接，可以直接把列表页网址填进来。')
        lists, items, seen = [], [], set()
        for t in targets:
            if stop and stop():
                break
            if log:
                log('读列表：%s' % (t['text'] or t['url']))
            try:
                r = read_list(tab, t['url'], o, cutoff, log, stop)
            except cdp.BrowserError as e:
                lists.append({'url': t['url'], 'text': t.get('text', ''), 'how': '', 'pages': 0, 'count': 0, 'note': str(e)[:120]})
                continue
            n = 0
            for it in r['items']:
                if not it['url'] or it['url'] in seen:
                    continue
                if _too_old(it['date'], cutoff):
                    continue
                seen.add(it['url'])
                n += 1
                summary = it['title'] + ('｜' + it['snippet'] if it['snippet'] else '')
                items.append({'title': it['title'], 'url': it['url'], 'snippet': it['snippet'], 'summary': summary[:600],
                              'date': it['date'], 'deadline': it['deadline'], 'company': it['company'],
                              'site': host, 'source': 'campus', 'list': t['url']})
            lists.append({'url': t['url'], 'text': t.get('text', ''), 'how': r['how'], 'pages': r['pages'], 'count': n,
                          'note': r['note'], 'template': r.get('template', '')})
            if len(items) >= o['max_items']:
                break
        good = [l for l in lists if l['how']]
        if good:
            save_recipe(host, {'lists': [{'url': l['url'], 'text': l['text'], 'how': l['how']} for l in good],
                               'updated': _dt.datetime.now().strftime('%Y-%m-%d %H:%M')}, recipes_path)
        elif lists:
            notes.append('打开了列表页但没认出招聘列表（可能要登录才能看，或页面结构太特殊）。')
        return {'site': host, 'lists': lists, 'items': items[:o['max_items']], 'notes': notes}
    finally:
        tab.close()


def read_page(url, port=None, browser_path=None, max_chars=8000, timeout=20):
    """用专用浏览器打开详情页，取正文和页面上的链接。返回 {title, url, text, links}。给深读和追源头用（web_fetch 读不到的网站）。"""
    url = normalize_start(url)
    port = _browser(port, browser_path)
    tab = Tab(port)
    try:
        tab.goto(url, timeout)
        r = tab.js('mainText', int(max_chars)) or {}
        links = [{'url': x['href'], 'text': x.get('text') or x.get('title') or ''} for x in (tab.js('links') or [])][:300]
        return {'title': r.get('title', ''), 'url': r.get('url', url), 'text': r.get('text', ''), 'links': links}
    finally:
        tab.close()


if __name__ == '__main__':   # 手动试：python3 -B campus_sites.py job.example.edu.cn
    import sys
    res = crawl(sys.argv[1] if len(sys.argv) > 1 else 'job.example.edu.cn', {'max_pages': 2}, log=print, refresh='--refresh' in sys.argv)
    for l in res['lists']:
        print('列表', l)
    for it in res['items'][:20]:
        print(it['date'], it['title'], it['url'])
    print('共', len(res['items']), '条；', res['notes'])


# ------------------------------------------------------------------ 帮用户判断：填的是不是学校官方的就业网
def advise(url):
    """只看网址本身，不联网。返回 {'level': ok|check|bad, 'message', 'home'}。"""
    s = str(url or '').strip()
    if not s:
        return {'level': 'bad', 'message': '先填网址。', 'home': False}
    if not re.match(r'^https?://', s, re.I):
        s = 'https://' + s
    host = (urllib.parse.urlsplit(s).hostname or '').lower()
    if '.' not in host:
        return {'level': 'bad', 'message': '这不像一个网址。请从学校就业网的地址栏里完整复制。', 'home': False}
    home = _is_home(s)
    tail = '填首页就行，程序会自己找“招聘信息”；如果找错了，再改填招聘列表那一页的网址。' if home else '你填的是具体页面，程序会直接从这一页读，请确认它是招聘列表，而不是某一条公告。'
    if host.endswith('.edu.cn') or host.endswith('.edu.hk') or host.endswith('.edu.mo') or host.endswith('.edu.tw') or host.endswith('.edu'):
        if re.match(r'^(www\.)?[^.]+\.edu(\.cn)?$', host):
            return {'level': 'check', 'message': '这是学校官网，不是就业网。请在官网里点“就业”“就业指导中心”，复制跳转后的网址（常见的是 job、career、jy 开头）。', 'home': home}
        return {'level': 'ok', 'message': '是学校官方域名。' + tail, 'home': home}
    if PLATFORM_HOST.search(host):
        return {'level': 'ok', 'message': '是高校常用的就业平台。请确认你是从学校官网点过去的，网址里带的是你要看的那所学校。' + tail, 'home': home}
    return {'level': 'check', 'message': '不是 .edu.cn，也不是常见的高校就业平台，可能是转载站或中介。请从学校官网的“就业”入口点进去，再复制地址栏里的网址。', 'home': home}
