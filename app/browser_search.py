# -*- coding: utf-8 -*-
"""浏览器搜索：不花搜索费的搜索引擎，给 AI找工作用。

各家大模型的联网搜索大多另外按次收费，模型本身又不能联网。所以这里用网申助手同一个专用浏览器
（cdp.py，同端口、同资料目录）在后台标签页打开必应中国（cn.bing.com）的搜索结果页，按规则读出标题 / 链接 /
摘要 / 日期，不调模型、不花钱；读出来的结果照常经 job_finder._ingest 去重过滤，再由“AI 设置”里的模型逐条初筛。

规矩：只读搜索结果页，不点任何按钮、不登录；遇到验证页就报错，让用户在专用浏览器里手动过一次。
所有搜索串行（一把锁），每次之间至少隔 BETWEEN 秒，不给网站添负担。
"""
import base64
import datetime
import re
import threading
import time
import urllib.parse

import cdp
from ai_providers import AIError

BING = 'https://cn.bing.com/search'   # 自然结果在 #b_results > li.b_algo，链接直接是原网址
BETWEEN = 2.5
_lock = threading.Lock()
_last = [0.0]

# 在结果页里执行：读必应的自然结果（li.b_algo）
_READ_JS = r'''(() => {
  const txt = el => (el && (el.innerText || el.textContent) || '').replace(/\s+/g, ' ').trim();
  const out = [];
  document.querySelectorAll('#b_results > li.b_algo').forEach(li => {
    const a = li.querySelector('h2 a[href]');
    if(!a) return;
    const cap = li.querySelector('.b_caption p, .b_lineclamp2, .b_lineclamp3, .b_lineclamp4, .b_algoSlug, p');
    const dt = li.querySelector('.news_dt, span.news_dt');
    const site = li.querySelector('.tptt, .b_attribution cite, cite');
    out.push({title: txt(a), href: a.href, snippet: txt(cap), date: txt(dt), site: txt(site)});
  });
  const body = (document.body && document.body.innerText || '');
  return {items: out, url: location.href, captcha: /验证|captcha|unusual traffic|异常流量/i.test(document.title + ' ' + body.slice(0, 400)) && !out.length,
          empty: !!document.querySelector('.b_no, #b_results .b_no')};
})()'''


def _clean(v, limit):
    return re.sub(r'\s+', ' ', str(v or '')).strip()[:limit]


def real_url(href):
    """必应的跳转链接 bing.com/ck/a?...&u=a1<base64url> → 原网址；不是跳转链接就原样返回。"""
    try:
        p = urllib.parse.urlsplit(href)
    except ValueError:
        return ''
    if (p.hostname or '').endswith('bing.com') and p.path.startswith('/ck/'):
        u = (urllib.parse.parse_qs(p.query).get('u') or [''])[0]
        if u.startswith('a1'):
            raw = u[2:]
            try:
                return base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)).decode('utf-8', 'replace')
            except (ValueError, UnicodeDecodeError):
                return ''
        return ''
    return href


def build_query(text, sites=None, exclude=None, words='', domain=''):
    """必应中国一用 site: 运算符就弹人机验证，所以不写运算符：
    渠道靠关键词（words）区分，站点限定 / 排除在读出结果后按网址过滤（host_ok）。"""
    head = _clean(text, 80)
    w = _clean(words, 30)
    return ('%s %s' % (head, w) if w else head)[:150]


def _host_match(host, site):
    site = site.lower().lstrip('.')
    return host == site or host.endswith('.' + site)


def host_ok(url, sites=None, exclude=None, domain=''):
    host = (urllib.parse.urlsplit(url).hostname or '').lower()
    want = [x for x in ([domain] if domain else []) + list(sites or []) if x]
    if want and not any(_host_match(host, x) for x in want):
        return False
    return not any(_host_match(host, x) for x in (exclude or []) if x)


def search_url(q, after=None, today=None, first=1):
    """after：只要这天之后的——必应的自定义时间范围 ex1:"ez5_<起>_<止>"（1970-01-01 起的天数）。"""
    params = {'q': q, 'ensearch': '0', 'FORM': 'QBRE'}
    if first > 1:
        params['first'] = str(first)
    if after:
        epoch = datetime.date(1970, 1, 1)
        today = today or datetime.date.today()
        params['filters'] = 'ex1:"ez5_%d_%d"' % ((after - epoch).days, (today - epoch).days)
    return BING + '?' + urllib.parse.urlencode(params)


_LEAD_DATE = re.compile(r'^\s*(\d{4}\s*[年/.-]\s*\d{1,2}\s*[月/.-]\s*\d{1,2}日?|\d+\s*(?:分钟|小时|天|周)(?:之)?前|昨天|前天|今天)')


def _date_of(item, parse_date, today):
    """日期：必应新闻类结果的 news_dt，或摘要开头的“2026年12月1日 · ”“3 天前 · ”。"""
    d = parse_date(item.get('date'), today)
    if not d:
        m = _LEAD_DATE.match(item.get('snippet') or '')
        d = parse_date(m.group(1).replace('之前', '前'), today) if m else ''
    return d


def normalize(items, parse_date, today):
    out, seen = [], set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        url = real_url(str(it.get('href') or ''))
        if not re.match(r'^https?://[^/\s]+', url) or url in seen:
            continue
        seen.add(url)
        snip = _clean(it.get('snippet'), 900)
        snip_body = re.sub(r'^\s*(\d{4}\s*[年/.-]\s*\d{1,2}\s*[月/.-]\s*\d{1,2}日?|\d+\s*(分钟|小时|天|周)(之)?前|昨天|前天|今天)\s*[·•]\s*', '', snip)
        host = (urllib.parse.urlsplit(url).hostname or '').lower()
        out.append({'title': _clean(it.get('title'), 200), 'url': url, 'snippet': snip_body[:300], 'summary': snip_body,
                    'date': _date_of(it, parse_date, today), 'site': _clean(it.get('site'), 40).split(' ')[0][:40] or host,
                    'score': None, 'authority': None})
    return out


def _port():
    try:
        import campus_sites
        return campus_sites._browser()
    except cdp.BrowserError as e:
        raise AIError('浏览器搜索要用网申助手的专用浏览器，但没能打开它：%s' % str(e)[:120]) from None


def search(text, sites=None, exclude=None, after=None, count=10, domain='', words='', today=None, timeout=25, parse_date=None):
    """返回 {'query', 'results'}。读不到（验证页、打不开）抛 AIError。"""
    import campus_sites
    today = today or datetime.date.today()
    q = build_query(text, sites, exclude, words, domain)
    count = max(1, min(int(count or 10), 30))
    with _lock:
        wait = BETWEEN - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        port = _port()
        tab = None
        try:
            tab = campus_sites.Tab(port)
            results, first = [], 1
            limited = bool(sites or domain)
            last_first = 41 if limited else 21   # 有站点限定时结果要按网址筛，多翻两页
            while len(results) < count and first <= last_first:
                tab.goto(search_url(q, after, today, first), timeout)
                r = tab.page.evaluate(_READ_JS, timeout=10) or {}
                if r.get('captcha'):
                    raise AIError('必应要求人机验证：请在网申助手的专用浏览器里打开 cn.bing.com 随便搜一次、过掉验证，再回来重试。')
                got = normalize(r.get('items'), parse_date, today)
                fresh = [x for x in got if x['url'] not in {y['url'] for y in results}]
                results.extend(x for x in fresh if host_ok(x['url'], sites, exclude, domain))
                if not fresh or len(r.get('items') or []) < 8:
                    break
                first += 10
                time.sleep(1.0)
            return {'query': q, 'results': results[:count]}
        except (cdp.BrowserError, campus_sites.CampusError) as e:
            raise AIError('浏览器搜索没成功：%s' % str(e)[:150]) from None
        finally:
            if tab:
                tab.close()
            _last[0] = time.time()
