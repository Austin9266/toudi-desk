# -*- coding: utf-8 -*-
"""AI找工作 · 追源头：从转载的招聘信息一路追到原始公告和真正的投递入口。

为什么要有它
------------
就业网、公众号、招聘资讯站上的岗位大多是转载，“前往”打开的是转载页，不是能投递的地方。真正的入口通常藏在：
正文或文末的链接（“阅读原文”、“点击报名”、“详见官网”）、二维码、或者原始公告页上的“网申入口”。

做法（规则为主，不额外调模型）
------------------------------
1. 收集候选：深读时读到的每个页面的链接（带链接文字）、正文里写出来的网址、二维码。`score_link` 按
   网址和链接文字打分并分类：
   - apply：网申系统 / 招聘系统（hotjob、zhiye、mokahr、北森 italent、wintalent、dayee、飞书招聘……，
     或 job. / career. / campus. / zhaopin. 开头的域名、“网申 / 投递 / 报名入口”这类链接文字）；
   - notice：像原始公告的页面（“阅读原文 / 官网 / 招聘公告 / 详见”，gov.cn、单位官网的招聘栏目）；
   - 转载站、社交媒体、下载站、同一个转载网站的其他页面会被扣分。
2. 顺着链接走（最多 2 层、最多读 `max_fetch` 个页面）：先读最像“原始公告”的页面，读到的正文作为新材料、
   它上面的链接继续打分。读不到的（脚本加载、反爬）可以交给专用浏览器（campus_sites.read_page）。
   只读页面，不登录、不点按钮、不提交。
3. 结果：按分数排好的投递入口候选（每个都带“从哪一页追到的”）、追到的原始公告。程序追到的页面都是从
   原文的链接一路点过去的，所以它们上面的网址算“原文里出现过的网址”，可以进投递网址的白名单
   （硬规矩：网址必须出自原文、链接或二维码，不能编）。
4. 可选的搜索兜底（`search_official`）：链接里什么都没追到、又知道单位名时，搜一次“单位名 校园招聘 官网 网申”，
   只留域名像官网 / 网申系统、标题里有单位名的结果。**搜索找到的不在原文里，只作为“官方来源候选（待核对）”
   给用户看，不自动写进投递网址。**
"""
import re
import urllib.parse

# 网申 / 招聘系统（看到就基本是投递入口）
ATS_HOST = re.compile(r'(^|\.)(hotjob\.cn|zhiye\.com|mokahr\.com|italent\.cn|beisen\.com|wintalent\.cn|dayee\.com|'
                      r'hrsaas|zhaopin\.cmbchina\.com|jobs\.bytedance\.com|careers\.tencent\.com|talent\.alibaba\.com|'
                      r'campus\.163\.com|hr\.ruixue|51job\.com|zhaopin\.com|liepin\.com|iguopin\.com|ncss\.cn|'
                      r'yingjiesheng\.com|neitui|hirede|feishu\.cn|jobs\.feishu\.cn|moka|ehr\.|e-hr\.|eac\.)', re.I)
ATS_STRONG = re.compile(r'(^|\.)(hotjob\.cn|zhiye\.com|mokahr\.com|italent\.cn|beisen\.com|wintalent\.cn|dayee\.com|'
                        r'jobs\.feishu\.cn|hirede|zhaopin\.cmbchina\.com)$', re.I)
# 求职平台：能投，但常常也是转载 / 二手信息
BOARD_HOST = re.compile(r'(^|\.)(51job\.com|zhaopin\.com|liepin\.com|zhipin\.com|iguopin\.com|ncss\.cn|yingjiesheng\.com)$', re.I)
# 学校就业网也叫 job.xxx.edu.cn，那是转载，不是投递入口，所以排除
HR_SUBDOMAIN = re.compile(r'^(?!.*\.edu\.cn$)(job|jobs|career|careers|campus|xiaozhao|zhaopin|zp|hr|recruit|recruitment|talent|talents|join|joinus|rczp)\d*\.', re.I)
APPLY_PATH = re.compile(r'/(campus|recruit|recruitment|zhaopin|zp|job|jobs|position|positions|apply|join|joinus|career|careers|talent|'
                        r'xiaozhao|school|graduate|social|portal/recruit)(/|\.|\?|$|-|_)', re.I)
APPLY_TEXT = re.compile(r'(网申|投递|报名入口|报名网址|报名系统|报名链接|在线报名|申请入口|在线申请|立即申请|招聘系统|招聘网站|招聘平台|'
                        r'应聘|简历投递|职位申请|岗位申请|申请链接|网申地址|官方招聘|apply)', re.I)
NOTICE_TEXT = re.compile(r'(阅读原文|原文链接|原文|官网|官方网站|招聘公告|公告原文|详见|详情|点击查看|官方公告|原公告|官方发布)', re.I)
REPOST_HOST = re.compile(r'(^|\.)(mp\.weixin\.qq\.com|gaoxiaojob\.com|offcn\.com|huatu\.com|chinagwy\.org|eoffcn\.com|'
                         r'51test\.net|yjbys\.com|job1001\.com|qianlima\.com|sohu\.com|163\.com|toutiao\.com|baijiahao\.baidu\.com|'
                         r'jobui\.com|kanzhun\.com|dajie\.com|haitou\.cc|haitou\.com|xiaohongshu\.com|zhihu\.com)$', re.I)
NOISE_HOST = re.compile(r'(^|\.)(weibo\.com|weibo\.cn|qq\.com|baidu\.com|map\.|amap\.com|beian\.|miit\.gov\.cn|beian\.gov\.cn|'
                        r'apple\.com|douyin\.com|bilibili\.com|wps\.cn|w3\.org|adobe\.com|microsoft\.com|qcc\.com|tianyancha\.com)$', re.I)
NOISE_PATH = re.compile(r'(\.(jpg|jpeg|png|gif|svg|css|js|apk|ipa|exe|zip|rar)(\?|$)|/share|login|logout|register|signin|javascript:)', re.I)
FILE_PATH = re.compile(r'\.(pdf|docx?|xlsx?|wps)(\?|$)', re.I)
RECRUIT_WORDS = re.compile(r'招聘|招录|招考|网申|校园招聘|校招|应届|毕业生|岗位|职位|报名')
COMPANY_SUFFIX = re.compile(r'(股份有限公司|有限责任公司|有限公司|集团公司|集团|股份|公司|总公司|分公司|研究院|研究所|中心|事务所)$')


def host_of(u):
    return (urllib.parse.urlsplit(u or '').hostname or '').lower()


def company_core(name):
    """单位名的核心部分，用来在页面里认单位：去掉“有限公司 / 集团 / 股份”等后缀和括号。"""
    n = re.sub(r'[（(].*?[)）]', '', str(name or '')).strip()
    for _ in range(3):
        n2 = COMPANY_SUFFIX.sub('', n)
        if n2 == n:
            break
        n = n2
    return n[:10] if len(n) >= 2 else ''


def has_company(core, text):
    """页面 / 标题里有没有这家单位：核心名整段出现，或前 4 个字出现（“星河人寿保险”→“星河人寿”）。"""
    text = text or ''
    return bool(core) and (core in text or (len(core) >= 4 and core[:4] in text))


def _plain_site(u):
    """普通网站（不是网申系统、求职平台）：这类页面值得点进去看看上面有没有真正的入口。"""
    h = host_of(u)
    return not (ATS_STRONG.search(h) or ATS_HOST.search(h) or BOARD_HOST.search(h) or HR_SUBDOMAIN.match(h))


def score_link(url, text='', base_hosts=(), company=''):
    """一个链接像不像投递入口 / 原始公告。返回 (分数, 种类)；种类 apply / notice / board / file / ''。"""
    u = str(url or '').strip()
    if not re.match(r'^https?://', u, re.I):
        return 0, ''
    h = host_of(u)
    sp = urllib.parse.urlsplit(u)
    path = sp.path + ('?' + sp.query if sp.query else '')
    t = re.sub(r'\s+', '', str(text or ''))[:40]
    if NOISE_HOST.search(h) and not h.endswith('mp.weixin.qq.com') or NOISE_PATH.search(u):
        return 0, ''
    s, kind = 0, ''
    if ATS_STRONG.search(h):
        s, kind = 9, 'apply'
    elif BOARD_HOST.search(h):
        s, kind = 4, 'board'
    elif HR_SUBDOMAIN.match(h):
        s, kind = 6, 'apply'
    elif ATS_HOST.search(h):
        s, kind = 5, 'apply'
    if APPLY_TEXT.search(t):
        s += 5
        kind = kind if kind in ('apply', 'board') else 'apply'
    if APPLY_PATH.search(path) and kind != 'board':
        s += 2
        kind = kind or 'apply'
    if NOTICE_TEXT.search(t):
        s += 3
        kind = kind or 'notice'
    if FILE_PATH.search(path):
        return (2 if RECRUIT_WORDS.search(t) else 0), 'file'
    if not kind and RECRUIT_WORDS.search(t):
        s += 2
        kind = 'notice'
    if h.endswith('.gov.cn') and kind in ('notice', ''):
        s += 2
        kind = 'notice'
    core = company_core(company)
    if has_company(core, t):
        s += 2
        kind = kind or 'notice'
    if REPOST_HOST.search(h):
        s -= 3 if t and ('阅读原文' in t) else 4
    if h in base_hosts and kind != 'apply':
        s -= 3   # 转载网站自己的其他页面（栏目、首页）
    if sp.path in ('', '/') and not sp.query and kind != 'apply' and not ATS_HOST.search(h):
        s -= 2   # 单位官网首页：知道是官网，但不是公告本身
    return max(s, 0), kind if s > 0 else ''


def _cands_from(src_links, text, base_hosts, company, via, depth):
    out = {}
    for ln in src_links or []:
        u = ln.get('url') or ''
        sc, kind = score_link(u, ln.get('text') or '', base_hosts, company)
        if sc > 0:
            key = u.split('#', 1)[0]
            if key not in out or out[key]['score'] < sc:
                out[key] = {'url': u, 'text': (ln.get('text') or '')[:40], 'score': sc, 'kind': kind, 'via': via, 'depth': depth}
    for u in re.findall(r'https?://[^\s<>"\'，。；、）)]+', text or ''):
        u = u.rstrip('.,;:')
        # 正文里直接写出来的网址：看它前面的几个字（“网申地址：”“报名网址：”）
        i = (text or '').find(u)
        ctx = (text or '')[max(0, i - 16):i]
        sc, kind = score_link(u, ctx, base_hosts, company)
        if sc > 0:
            key = u.split('#', 1)[0]
            if key not in out or out[key]['score'] < sc:
                out[key] = {'url': u, 'text': ctx.strip()[-16:], 'score': sc, 'kind': kind, 'via': via, 'depth': depth}
    return out


def trace(g, item, fetch=None, browser_read=None, max_fetch=4, max_depth=2, log=None):
    """g：intake.gather 的结果（会被就地补充：追到的页面作为新材料，页面上的链接进白名单）。item：{company, title, url}。

    fetch(url) → {title, text, links, final_url} 或抛异常；browser_read(url) 同样格式（可为 None）。
    返回 {apply: [候选...], notices: [...], chain: [{url, title, depth, how}], best: 最可信的投递入口或 None, notes}。"""
    if fetch is None:
        import web_fetch

        def fetch(u):
            p = web_fetch.fetch_page(u)
            return {'title': p.get('title', ''), 'text': p.get('text', ''), 'links': p.get('links', []), 'final_url': p.get('final_url') or u}
    company = (item or {}).get('company') or ''
    base_hosts = set(host_of(s.get('url')) for s in g.get('sources', []) if s.get('url'))
    base_hosts.add(host_of((item or {}).get('url')))
    base_hosts.discard('')
    visited = set(s.get('url') for s in g.get('sources', []) if s.get('url'))
    cands = {}
    for s in list(g.get('sources', [])):
        cands.update({k: v for k, v in _cands_from(s.get('links'), s.get('text'), base_hosts, company, s.get('label') or s.get('url') or '原文', 0).items()
                      if k not in cands or cands[k]['score'] < v['score']})
    for q in g.get('qrs', []):
        for u in (q.get('final'), q.get('payload')):
            sc, kind = score_link(u or '', '二维码 ' + (q.get('kind') or ''), base_hosts, company)
            if sc > 0:
                cands.setdefault(u, {'url': u, 'text': '二维码', 'score': sc + 1, 'kind': kind, 'via': q.get('from') or '二维码', 'depth': 0})
    chain, notes, fetched = [], [], 0

    def allow(u):
        if u and re.match(r'^https?://', u) and u not in g.setdefault('allowed', []):
            g['allowed'].append(u)

    for depth in range(1, max_depth + 1):
        # 下一步读哪些：原始公告优先；网申系统本身不用读（多是脚本页面，读了也没用）
        todo = sorted([c for c in cands.values() if c['url'] not in visited and c['depth'] == depth - 1 and
                       (c['kind'] == 'notice' or (c['kind'] == 'apply' and _plain_site(c['url'])))],
                      key=lambda c: (c['kind'] != 'notice', -c['score']))
        for c in todo:
            if fetched >= max_fetch:
                break
            visited.add(c['url'])
            fetched += 1
            page, how = None, ''
            try:
                page = fetch(c['url'])
                how = '直接读取'
            except Exception as e:
                notes.append('没读到 %s（%s）' % (c['url'][:80], str(e)[:40]))
            if (page is None or len((page or {}).get('text') or '') < 150) and browser_read:
                try:
                    page = browser_read(c['url'])
                    how = '专用浏览器读取'
                except Exception as e:
                    notes.append('专用浏览器也没读到 %s（%s）' % (c['url'][:80], str(e)[:40]))
            if not page or len(page.get('text') or '') < 80:
                continue
            text = page.get('text') or ''
            core = company_core(company)
            relevant = bool(RECRUIT_WORDS.search(text)) and (not core or has_company(core, text) or has_company(core, page.get('title')))
            if log:
                log('追到：%s%s' % ((page.get('title') or c['url'])[:40], '' if relevant else '（和这条关系不大，忽略）'))
            if not relevant:
                continue
            c['read'] = True
            chain.append({'url': page.get('final_url') or c['url'], 'title': (page.get('title') or '')[:80], 'depth': depth, 'how': how, 'via': c['via']})
            g['sources'].append({'type': '追到的原始页面（第 %d 层，%s）' % (depth, how), 'label': (page.get('title') or c['url'])[:120],
                                 'text': text[:20000], 'note': '', 'url': page.get('final_url') or c['url'], 'links': page.get('links') or []})
            allow(c['url'])
            allow(page.get('final_url'))
            for ln in page.get('links') or []:
                allow(ln.get('url'))
            for u in re.findall(r'https?://[^\s<>"\'，。；、）)]+', text):
                allow(u.rstrip('.,;:'))
            hosts = base_hosts | {host_of(c['url'])}
            more = _cands_from(page.get('links'), text, hosts, company, (page.get('title') or c['url'])[:40], depth)
            found_entry = False
            for k, v in more.items():
                v['score'] += 1   # 从原始公告上找到的入口，比转载页上的更可信
                found_entry = found_entry or v['kind'] in ('apply', 'board')
                if k not in cands or cands[k]['score'] < v['score']:
                    cands[k] = v
            if found_entry or c['kind'] != 'apply':
                c['kind'] = 'notice'   # 上面还有入口：它是公告，不是入口本身
    allowed = set(g.get('allowed') or [])
    apply = sorted([c for c in cands.values() if c['kind'] in ('apply', 'board') and c['url'] in allowed], key=lambda c: (-c['score'], c['depth']))
    notices = [c for c in cands.values() if c.get('read')]
    best = apply[0] if apply and apply[0]['score'] >= 7 else None
    return {'apply': apply[:6], 'notices': notices[:4], 'chain': chain, 'best': best, 'notes': notes[:4]}


def material_block(tr):
    """给模型看的“程序追到的线索”（追加在材料后面，模型仍只能从可用网址清单里选投递网址）。"""
    lines = []
    for c in tr.get('chain') or []:
        lines.append('- 原始页面：%s %s（从“%s”追到）' % (c['title'] or '', c['url'], c['via'][:30]))
    for c in tr.get('apply') or []:
        lines.append('- 投递入口候选（可信度 %d）：%s %s（在“%s”上）' % (c['score'], c['text'] or '', c['url'], c['via'][:30]))
    if not lines:
        return ''
    return '【程序追到的线索】下面是程序顺着原文链接找到的页面和可能的投递入口，供你判断哪个是真正的投递入口：\n' + '\n'.join(lines)


def search_official(company, search, today=None, count=8):
    """链接里什么都没追到时，搜一次单位官方的招聘入口。search(query, count) → [{title, url, snippet}]。

    返回 [{url, title, why}]：只留域名像官网 / 网申系统、标题或摘要里有单位名的。这些不在原文里，只能当“待核对”的候选。"""
    core = company_core(company)
    if not core or len(core) < 2:
        return []
    year = (today.year + 1) if today and today.month >= 7 else (today.year if today else '')
    q = '%s %s 校园招聘 官网 网申' % (company[:30], ('%s届' % year) if year else '')
    out = []
    for r in search(q.strip(), count) or []:
        u, title = r.get('url') or '', r.get('title') or ''
        h = host_of(u)
        if not h or REPOST_HOST.search(h) or NOISE_HOST.search(h) or BOARD_HOST.search(h):
            continue
        if not has_company(core, title) and not has_company(core, r.get('snippet')):
            continue
        sc, kind = score_link(u, title, (), company)
        if ATS_STRONG.search(h) or HR_SUBDOMAIN.match(h):
            why = '网申系统'
        elif kind == 'apply' or APPLY_PATH.search(urllib.parse.urlsplit(u).path):
            why = '官网招聘栏目'
        elif h.endswith('.gov.cn') or RECRUIT_WORDS.search(title):
            why = '官方公告'
        else:
            continue
        out.append({'url': u, 'title': title[:80], 'why': why, 'score': sc})
    out.sort(key=lambda x: -x['score'])
    return out[:3]
