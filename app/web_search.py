# -*- coding: utf-8 -*-
"""联网搜索（AI找工作用）：用“AI 设置”里已经保存的 DeepSeek / 智谱 API Key 调这两家的搜索接口。

默认用“浏览器搜索”，不用另外买任何搜索服务。下面两家是可选的付费接口，按次收费，和模型费用分开算。

- DeepSeek 搜索（按 api-docs.deepseek.com/guides/search 核对）：
  POST https://api.deepseek.com/v1/tools/search，{query（1–128 字符，可带 site: / -site: / after: / before: / lang: 运算符）, count 1–50}
  返回 results[]：title, url, snippet（短）, summary（长，给模型看）, content, site_name, date（UTC，RFC 3339）,
  rerank_score（0–3）, authority（0–4，-1 未知）。按成功且非空的请求计费（约 $0.75 / 1000 次），count 不影响价格。
  POST https://api.deepseek.com/v1/tools/fetch，{url} → {title, content（Markdown）}，同价；404 = 读不到可用内容。
- 智谱搜索（按 docs.bigmodel.cn 的“网络搜索”接口核对）：POST https://open.bigmodel.cn/api/paas/v4/web_search，
  {search_query（≤70 字符）, search_engine: search_std / search_pro / search_pro_sogou / search_pro_quark, search_intent: false,
   count 1–50（搜狗只能 10/20/30/40/50）, search_domain_filter（单个白名单域名）, search_recency_filter: oneDay/oneWeek/oneMonth/oneYear/noLimit}
  返回 search_result[]：title, content, link, media（网站名）, icon, refer, publish_date。不支持 site: 这类运算符。
价格只用于页面估算，以各家账单为准；接口参数会变，改之前先查文档。错误都抛 AIError（中文原因），不静默。
"""
import datetime
import re
from urllib.parse import urlsplit

import ai_providers
from ai_providers import AIError

# price：每次搜索的大约价格（元），只用于估算。ops：支持 site:/after: 这类运算符。
ENGINES = {
    'browser': {'label': '浏览器搜索（免费）', 'provider': None, 'price': 0.0, 'ops': True, 'max_query': 150,
                'hint': '不花搜索费：用网申助手的专用浏览器在后台打开必应搜索页读结果，不用另外买搜索服务，初筛用“AI 设置”里的模型。比接口慢，偶尔要在专用浏览器里过一次人机验证。'},
    'deepseek': {'label': 'DeepSeek 搜索', 'provider': 'deepseek', 'price': 0.005, 'ops': True, 'max_query': 128,
                 'hint': '付费，约 0.005 元/次（空结果不计费），从 DeepSeek 余额里扣。支持限定网站和“某日之后发布”，增量搜索最准。'},
    'glm_std': {'label': '智谱搜索 · 基础版', 'provider': 'glm', 'engine': 'search_std', 'price': 0.01, 'ops': False, 'max_query': 70,
                'hint': '付费，约 0.01 元/次，扣智谱账户现金余额（模型资源包和编码套餐都不能抵扣）。不支持多个网站限定，渠道靠关键词区分；时间只能按天/周/月/年筛。'},
    'glm_pro': {'label': '智谱搜索 · 高级版', 'provider': 'glm', 'engine': 'search_pro', 'price': 0.03, 'ops': False, 'max_query': 70,
                'hint': '付费，约 0.03 元/次，多引擎协作、召回更好。'},
    'glm_sogou': {'label': '智谱搜索 · 搜狗', 'provider': 'glm', 'engine': 'search_pro_sogou', 'price': 0.05, 'ops': False, 'max_query': 70,
                  'hint': '付费，约 0.05 元/次，覆盖微信公众号等腾讯生态内容。'},
    'glm_quark': {'label': '智谱搜索 · 夸克', 'provider': 'glm', 'engine': 'search_pro_quark', 'price': 0.05, 'ops': False, 'max_query': 70,
                  'hint': '付费，约 0.05 元/次。'},
}
ENGINE_ORDER = ['browser', 'deepseek', 'glm_std', 'glm_pro', 'glm_sogou', 'glm_quark']
FETCH_PRICE = 0.005


def engines():
    """页面用：各搜索引擎及其密钥是否已配置（密钥和“AI 设置”里的同一把）。"""
    out = []
    for eid in ENGINE_ORDER:
        e = ENGINES[eid]
        ok = configured(eid)
        out.append({'id': eid, 'label': e['label'], 'provider': e['provider'] or '',
                    'provider_label': ai_providers.PROVIDERS[e['provider']]['label'] if e['provider'] else '专用浏览器',
                    'configured': ok, 'price': e['price'], 'ops': e['ops'], 'hint': e['hint']})
    return out


def configured(engine):
    """这个搜索引擎现在能不能用：接口类要有密钥；浏览器搜索不要密钥。"""
    e = ENGINES.get(engine)
    if not e:
        return False
    return True if not e['provider'] else ai_providers.key_status(e['provider'])['configured']


def _clean(v, limit):
    return re.sub(r'\s+', ' ', str(v or '')).strip()[:limit]


def _host(url):
    try:
        return (urlsplit(url).hostname or '').lower()
    except ValueError:
        return ''


_ISO = re.compile(r'^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?\s*(Z|[+-]\d{2}:?\d{2})?')


def parse_date(value, today=None):
    """搜索接口给的发布时间 → 'YYYY-MM-DD'（本地日期）；看不懂或在未来的返回 ''。"""
    today = today or datetime.date.today()
    v = str(value or '').strip()
    if not v:
        return ''
    d = None
    m = _ISO.match(v)
    if m:
        y, mo, da = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            if m.group(4) and m.group(7):
                tz = m.group(7)
                if tz == 'Z':
                    off = datetime.timedelta(0)
                else:
                    sign = 1 if tz[0] == '+' else -1
                    hh, mm = int(tz[1:3]), int(tz[-2:])
                    off = sign * datetime.timedelta(hours=hh, minutes=mm)
                dt = datetime.datetime(y, mo, da, int(m.group(4)), int(m.group(5)), int(m.group(6) or 0),
                                       tzinfo=datetime.timezone(off))
                d = dt.astimezone().date()
            else:
                d = datetime.date(y, mo, da)
        except (ValueError, OverflowError):
            d = None
    if d is None:
        m = re.search(r'(\d{4})\s*[年/.]\s*(\d{1,2})\s*[月/.]\s*(\d{1,2})', v)
        if m:
            try:
                d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                d = None
    if d is None:
        m = re.search(r'(\d+)\s*(分钟|小时|天|周)前', v)
        if m:
            n = int(m.group(1))
            d = today - datetime.timedelta(days={'分钟': 0, '小时': n // 24, '天': n, '周': 7 * n}[m.group(2)])
        elif v.startswith('昨天'):
            d = today - datetime.timedelta(days=1)
        elif v.startswith('前天'):
            d = today - datetime.timedelta(days=2)
        elif v.startswith('今天'):
            d = today
    if d is None or not 2000 <= d.year <= 2100 or d > today + datetime.timedelta(days=1):
        return ''
    return d.isoformat()


def recency_for(after, today=None):
    """智谱只能按天/周/月/年筛时间：取能覆盖“after 之后”的最小一档。"""
    if not after:
        return 'noLimit'
    days = ((today or datetime.date.today()) - after).days
    for limit, name in ((1, 'oneDay'), (7, 'oneWeek'), (31, 'oneMonth'), (366, 'oneYear')):
        if days <= limit:
            return name
    return 'noLimit'


def deepseek_query(text, sites=None, exclude=None, after=None):
    """把站点和日期写成 DeepSeek 的运算符，总长不超过 128 个字符（超了先去掉排除项，再减少站点）。"""
    head = _clean(text, 60)
    sites = [s for s in (sites or []) if s][:6]
    ex = ['-site:' + s for s in (exclude or []) if s][:4]
    tail = ['after:' + after.isoformat()] if after else []

    def join():
        return ' '.join(x for x in [head, ' OR '.join('site:' + s for s in sites)] + ex + tail if x)
    q = join()
    while len(q) > 128 and ex:
        ex.pop()
        q = join()
    while len(q) > 128 and len(sites) > 1:
        sites.pop()
        q = join()
    return q[:128]


def _norm_deepseek(r, today):
    url = str(r.get('url') or '').strip()
    score = r.get('rerank_score')
    auth = r.get('authority')
    return {'title': _clean(r.get('title'), 200), 'url': url, 'snippet': _clean(r.get('snippet'), 300),
            'summary': _clean(r.get('summary'), 900), 'date': parse_date(r.get('date'), today),
            'site': _clean(r.get('site_name'), 40) or _host(url),
            'score': float(score) if isinstance(score, (int, float)) else None,
            'authority': int(auth) if isinstance(auth, int) and auth >= 0 else None}


def _norm_glm(r, today):
    url = str(r.get('link') or '').strip()
    content = _clean(r.get('content'), 900)
    return {'title': _clean(r.get('title'), 200), 'url': url, 'snippet': content[:300], 'summary': content,
            'date': parse_date(r.get('publish_date'), today), 'site': _clean(r.get('media'), 40) or _host(url),
            'score': None, 'authority': None}


def search(engine, text, sites=None, exclude=None, after=None, count=10, domain='', words='', today=None, timeout=40):
    """执行一次搜索。after：只要这天之后发布的（datetime.date）。sites/exclude：DeepSeek 的站点限定；
    domain/words：智谱用（单个白名单域名 / 追加的渠道关键词）。
    返回 {'engine', 'query'（实际发送的）, 'results': [...], 'billed', 'cost'}。"""
    today = today or datetime.date.today()
    eng = ENGINES.get(engine)
    if not eng:
        raise AIError('未知的搜索引擎，请到“AI找工作 → 设置”里重新选择。')
    text = _clean(text, 200)
    if not text:
        raise AIError('搜索词是空的。')
    count = max(1, min(int(count or 10), 50))
    if engine == 'browser':
        import browser_search
        r = browser_search.search(text, sites, exclude, after, count, domain, words, today, parse_date=parse_date)
        return {'engine': engine, 'query': r['query'], 'results': r['results'], 'billed': False, 'cost': 0.0}
    key = ai_providers.get_key(eng['provider'])
    if engine == 'deepseek':
        q = deepseek_query(text, sites, exclude, after)
        data = ai_providers._http('deepseek', '/v1/tools/search', key, {'query': q, 'count': count}, timeout=timeout)
        raw = data.get('results') if isinstance(data, dict) else None
        if raw is not None and not isinstance(raw, list):
            raise AIError('DeepSeek 搜索返回的内容格式不对。')
        results = [_norm_deepseek(r, today) for r in raw or [] if isinstance(r, dict)]
    else:
        q = text if domain or not words else '%s %s' % (text, _clean(words, 30))
        q = q[:eng['max_query']]
        body = {'search_query': q, 'search_engine': eng['engine'], 'search_intent': False}
        if eng['engine'] == 'search_pro_sogou':
            body['count'] = min(50, max(10, (count + 9) // 10 * 10))
        else:
            body['count'] = count
        if domain:
            body['search_domain_filter'] = _clean(domain, 100)
        rec = recency_for(after, today)
        if rec != 'noLimit':
            body['search_recency_filter'] = rec
        data = ai_providers._http('glm', '/web_search', key, body, timeout=timeout)
        raw = data.get('search_result') if isinstance(data, dict) else None
        if raw is not None and not isinstance(raw, list):
            raise AIError('智谱搜索返回的内容格式不对。')
        results = [_norm_glm(r, today) for r in raw or [] if isinstance(r, dict)]
    out, seen = [], set()
    for r in results:
        if not re.match(r'^https?://[^/\s]+', r['url']) or r['url'] in seen:
            continue
        seen.add(r['url'])
        out.append(r)
    billed = bool(out) if engine == 'deepseek' else True
    return {'engine': engine, 'query': q, 'results': out, 'billed': billed, 'cost': eng['price'] if billed else 0.0}


_LOCAL = re.compile(r'^(localhost|.*\.local|.*\.internal|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|0\.|\[)', re.I)


def fetch(url, timeout=45):
    """用 DeepSeek 的读网页接口读一个网址的正文（Markdown）。本机读不到（验证页、脚本加载）时的备用路径。
    返回 {'title', 'content'}；读不到抛 AIError。"""
    url = str(url or '').strip()
    if not re.match(r'^https?://[^/\s]+', url) or len(url) > 8192 or _LOCAL.match(_host(url)):
        raise AIError('网址不完整或不是公开网页，无法读取。')
    key = ai_providers.get_key('deepseek')
    try:
        data = ai_providers._http('deepseek', '/v1/tools/fetch', key, {'url': url}, timeout=timeout)
    except AIError as e:
        code = getattr(e, 'http_code', None)
        if code == 404:
            raise AIError('DeepSeek 也没读到这个网页的正文（可能需要登录、被网站拦截，或不是网页）。') from None
        if code == 403:
            raise AIError('DeepSeek 拒绝读取这个网址（安全策略）。') from None
        raise
    if not isinstance(data, dict):
        raise AIError('DeepSeek 读网页返回的内容格式不对。')
    return {'title': _clean(data.get('title'), 200), 'content': str(data.get('content') or '')[:60000]}
