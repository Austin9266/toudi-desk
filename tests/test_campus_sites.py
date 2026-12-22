# -*- coding: utf-8 -*-
"""高校就业网深挖（campus_sites）的测试。

- 规则部分（打分、认列表、字段映射、日期、网址模板）不联网。
- 浏览器部分用无头 Chrome（临时资料目录、随机端口）打开本机假网站：
  “首页导航 → 页面脚本 POST 取 JSON → 点下一页翻页”（像某校那种）和“服务器直出、链接翻页”的老式列表。
  电脑上没有 Chrome / Edge 时自动跳过。
"""
import datetime as dt
import json
import os
import shutil
import socket
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import campus_sites as cs
import cdp

TODAY = dt.date(2026, 12, 12)

DEMO_LIKE = {"state": 1, "object": {"pageNo": 1, "count": 385, "list": [
    {"id": "0d42b55ea1327bc78440509ad0a8353c", "corporationinfo": {"id": "4d8d", "name": "示例保险股份有限公司", "url": "/f/corporationinfo/details?corporationinfoId=4d8d"},
     "corporationName": "示例保险股份有限公司", "title": "【关于示例保险股份有限公司】", "positionType": "1",
     "startTime": "2026-12-10 16:54:21", "endTime": "2026-12-25 00:00:00", "positionNum": 1, "education": "硕士,博士",
     "majorName": "不限专业", "url": "/f/recruitmentinfo/show?recruitmentId=0d42b55ea1327bc78440509ad0a8353c",
     "detailsUrl": "https://job.example.edu.cn//f/recruitmentinfo/show?recruitmentId=0d42b55ea1327bc78440509ad0a8353c"},
    {"id": "6d8c84e7cda2fb9651a902cc6734d1ce", "corporationinfo": {"id": "142544", "name": "示例业务中心"},
     "corporationName": "示例业务中心", "title": "示例业务中心2027年度应届生公开招聘公告",
     "startTime": "2026-12-08 16:54:21", "endTime": "2026-12-25 00:00:00", "education": "硕士,博士", "majorName": "不限专业",
     "url": "/f/recruitmentinfo/show?recruitmentId=6d8c84e7cda2fb9651a902cc6734d1ce"},
    {"id": "48304e4c38c72f75f3646c4072e70e2b", "corporationinfo": {"id": "9", "name": "示例文化传播有限公司"},
     "corporationName": "示例文化传播有限公司", "title": "招聘实习编辑", "startTime": "2026-12-08 10:00:00", "endTime": "",
     "url": "/f/recruitmentinfo/show?recruitmentId=48304e4c38c72f75f3646c4072e70e2b"}]}}
MENU_LIKE = {"state": 1, "object": [{"name": "首页", "id": "107800", "url": "/"}, {"name": "学生", "id": "2", "url": "javascript:void(0);"},
                                    {"name": "单位", "id": "3", "url": "#"}]}
NCSS_LIKE = {"flag": True, "data": {"list": [
    {"jobName": "客户运营", "highMonthPay": 15.0, "updateDate": 1792547501417, "lowMonthPay": 10.0, "publishDate": 1792545987842,
     "degreeName": "硕士及以上", "recName": "示例消费金融有限公司", "areaCodeName": "广东", "jobId": "Whw7FLcsHztpyWF7GLWhwB",
     "major": "金融 经济", "recProperty": "合资企业", "recId": "038a674dc9756dc29b1cca1c32bc6966"},
    {"jobName": "电气工程师/研发助理工程师", "highMonthPay": 10.0, "lowMonthPay": 5.5, "publishDate": 1796972328400,
     "degreeName": "本科及以上", "recName": "示例电力科技有限公司", "areaCodeName": "广东", "jobId": "PgPVxQysftYYh2wiSGL69v",
     "recId": "TgMjfkerfMW5qL5wEeMAAa"},
    {"jobName": "工程造价岗", "highMonthPay": 9.0, "lowMonthPay": 7.0, "publishDate": 1796972328400, "degreeName": "本科及以上",
     "recName": "示例工程有限公司", "areaCodeName": "全国", "jobId": "7GQvAk1C1d6B1Rn4XJRVZ8", "recId": "417015b8"}],
    "pagenation": {"count": 30}}}


class Rules(unittest.TestCase):
    def test_score_links(self):
        base = 'https://job.example.edu.cn/frontpage/demo/html/index.html'
        links = [
            {'text': '招聘信息', 'href': 'https://job.example.edu.cn/frontpage/demo/html/recruitmentinfoList.html?type=1', 'menu': '学生 > 就业信息'},
            {'text': '实习信息', 'href': 'https://job.example.edu.cn/frontpage/demo/html/recruitmentinfoList.html?type=2', 'menu': '学生 > 就业信息'},
            {'text': '招聘会', 'href': 'https://job.example.edu.cn/frontpage/demo/html/recruitmentFairList.html?type=3', 'menu': '学生'},
            {'text': '公务员|选调生', 'href': 'https://job.example.edu.cn/frontpage/demo/html/newsList.html?id=1eede31a', 'menu': '学生 > 就业信息'},
            {'text': '就业公告', 'href': 'https://job.example.edu.cn/frontpage/demo/html/newsList.html?id=107814', 'menu': '新闻公告'},
            {'text': '政策法规', 'href': 'https://job.example.edu.cn/frontpage/demo/html/newsList.html?id=1', 'menu': '学生'},
            {'text': '单位登录', 'href': 'https://job.example.edu.cn/a/login', 'menu': ''},
            {'text': '招聘信息', 'href': 'https://www.example.com/jobs', 'menu': ''},   # 别的网站
            {'text': '示例业务中心2027年度应届生公开招聘公告', 'href': 'https://job.example.edu.cn/f/recruitmentinfo/show?recruitmentId=1'},
        ]
        got = cs.pick_list_pages(links, base, 3)
        self.assertEqual([g['text'] for g in got], ['招聘信息', '实习信息', '公务员|选调生'])
        ev = cs.pick_list_pages(links, base, 3, include_events=True)
        self.assertIn('招聘会', [g['text'] for g in ev])

    def test_platform_hosts_count_as_same_site(self):
        self.assertTrue(cs.same_site('https://njupt.91job.org.cn/job/search', 'https://www.njupt.edu.cn/'))
        self.assertTrue(cs.same_site('https://job.example2.edu.cn/list', 'https://www.example2.edu.cn/'))
        self.assertFalse(cs.same_site('https://www.taobao.com/', 'https://www.example2.edu.cn/'))

    def test_pick_demo_list_not_menu(self):
        resps = [{'url': 'https://x/f/ajaxHome/ajax_cmsList', 'body': MENU_LIKE},
                 {'url': 'https://x/f/recruitmentinfo/ajax_frontRecruitinfo', 'body': DEMO_LIKE}]
        shown = lambda titles: sum(1 for t in titles if '招聘' in t or '示例' in t)
        best = cs.pick_json_list(resps, shown)
        self.assertEqual(best['resp']['url'], 'https://x/f/recruitmentinfo/ajax_frontRecruitinfo')
        self.assertEqual(best['tkey'], 'title')
        it = cs.map_item(best['rows'][1], 'title', 'https://job.example.edu.cn/frontpage/demo/html/recruitmentinfoList.html?type=1')
        self.assertEqual(it['url'], 'https://job.example.edu.cn/f/recruitmentinfo/show?recruitmentId=6d8c84e7cda2fb9651a902cc6734d1ce')
        self.assertEqual(it['date'], '2026-12-08')
        self.assertEqual(it['deadline'], '2026-12-25')
        self.assertEqual(it['company'], '示例业务中心')
        self.assertIn('学历：硕士,博士', it['snippet'])
        self.assertIn('专业：不限专业', it['snippet'])

    def test_ncss_fields_and_template(self):
        best = cs.pick_json_list([{'url': 'https://www.ncss.cn/student/jobs/jobslist/ajax/?areaCode=&categoryCode=', 'body': NCSS_LIKE}])
        self.assertIsNotNone(best)
        self.assertEqual(best['tkey'], 'jobName')
        items = [cs.map_item(r, best['tkey'], 'https://www.ncss.cn/student/jobs/index.html') for r in best['rows']]
        self.assertEqual(items[0]['company'], '示例消费金融有限公司')
        self.assertEqual(items[0]['id'], 'Whw7FLcsHztpyWF7GLWhwB')
        self.assertEqual(items[0]['date'], dt.datetime.fromtimestamp(1792545987.842).strftime('%Y-%m-%d'))  # 用发布日期，不用更新日期
        self.assertIn('薪资：10.0-15.0K/月', items[0]['snippet'])
        self.assertEqual(items[0]['url'], '')
        hrefs = ['https://www.ncss.cn/student/jobs/Whw7FLcsHztpyWF7GLWhwB/detail.html',
                 'https://www.ncss.cn/student/jobs/PgPVxQysftYYh2wiSGL69v/detail.html', '']
        tpl = cs.learn_template(items, hrefs)
        self.assertEqual(tpl, 'https://www.ncss.cn/student/jobs/{id}/detail.html')
        cs.fill_urls(items, hrefs, tpl)
        self.assertEqual(items[2]['url'], 'https://www.ncss.cn/student/jobs/7GQvAk1C1d6B1Rn4XJRVZ8/detail.html')

    def test_parse_date(self):
        self.assertEqual(cs.parse_date('2026年12月8日'), '2026-12-08')
        self.assertEqual(cs.parse_date('2026/1/3 10:00'), '2026-01-03')
        self.assertEqual(cs.parse_date(1796972328), dt.datetime.fromtimestamp(1796972328).strftime('%Y-%m-%d'))
        self.assertEqual(cs.parse_date('详见公告'), '')
        self.assertEqual(cs.parse_date(42), '')

    def test_address_is_not_a_date(self):
        it = cs.map_item({'title': '某某公司2027校园招聘', 'address': '北京市海淀区2026-01-01路', 'createTime': '2026-12-01'}, 'title', 'https://a.edu.cn/')
        self.assertEqual(it['date'], '2026-12-01')

    def test_normalize_start(self):
        self.assertEqual(cs.normalize_start('job.example.edu.cn'), 'https://job.example.edu.cn')
        with self.assertRaises(cs.CampusError):
            cs.normalize_start('192.168.1.1')
        with self.assertRaises(cs.CampusError):
            cs.normalize_start('')

    def test_recipes_roundtrip(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, 'finder_data', 'campus_sites.json')
            cs.save_recipe('a.edu.cn', {'lists': [{'url': 'https://a.edu.cn/l', 'text': '招聘信息', 'how': 'json'}]}, p)
            self.assertEqual(cs.load_recipes(p)['a.edu.cn']['lists'][0]['how'], 'json')
        finally:
            shutil.rmtree(d)


# ------------------------------------------------------------------ 浏览器：本机假网站
def _jobs(n=23):
    out = []
    for i in range(n):
        day = TODAY - dt.timedelta(days=i * 4)   # 越往后越旧；第 16 条起超过 60 天
        out.append({'id': 'job%04dabc' % i, 'title': '测试单位%d 2027届校园招聘公告' % i, 'corp': {'name': '测试单位%d' % i},
                    'pubTime': day.strftime('%Y-%m-%d 09:00:00'), 'xl': '硕士'})
    return out


HOME = u"""<!doctype html><meta charset=utf-8><title>某大学就业网</title>
<ul class=nav><li><a href="/">首页</a></li>
<li><a href="#">学生</a><ul style="display:none"><li><a href="#">就业信息</a><ul>
  <li><a href="/html/list.html?type=1">招聘信息</a></li><li><a href="/html/fair.html">招聘会</a></li></ul></li></ul></li>
<li><a href="/html/news.html">通知公告</a></li><li><a href="/login">登录入口</a></li></ul>
<div>欢迎</div><p>这里是首页，有一些介绍文字，足够长，免得被当成空页面。这里是首页，有一些介绍文字。</p>"""

LIST = u"""<!doctype html><meta charset=utf-8><title>招聘信息</title>
<div class=nav><a href="/">首页</a> <a href="/html/static.html">往年信息</a></div>
<div id=rslt>加载中</div><ul class=pager></ul>
<script>
var page = 1;
function draw(res){
  var h = res.object.list.map(function(x){ return '<div class=item><a href="javascript:;" onclick="location.href=\\'/detail?rid='+x.id+'\\'">'+x.title+'</a><span>'+x.pubTime.slice(0,10)+'</span></div>'; }).join('');
  document.getElementById('rslt').innerHTML = h;
  var p = '';
  for (var i=1;i<=res.object.pages;i++) p += '<li class="'+(i==page?'active':'')+'"><a href="javascript:">'+i+'</a></li>';
  if (page < res.object.pages) p += '<li><a href="javascript:" class=nx><em>下一页</em></a></li>';
  document.querySelector('.pager').innerHTML = p;
  document.querySelectorAll('.pager a').forEach(function(a){ a.onclick = function(){ var t=a.textContent.trim(); page = t=='下一页' ? page+1 : +t; load(); }; });
}
function load(){
  fetch('/f/ajax_dict', {method:'POST'}).then(function(r){return r.json()});
  fetch('/f/recruit/ajax_list', {method:'POST', headers:{'Content-Type':'application/x-www-form-urlencoded','token':'t0k'},
     body:'pageNo='+page+'&pageSize=5'}).then(function(r){return r.json()}).then(draw);
}
load();
</script>"""


def _static_page(n):
    rows = ''.join(u'<li><a href="/news/%d.html" title="老式网站招聘公告第%d条">老式网站招聘公告第%d条</a><span>[%s]</span></li>'
                   % (i, i, i, (TODAY - dt.timedelta(days=i)).isoformat()) for i in range((n - 1) * 10, n * 10))
    nxt = u'<a href="/html/static.html?p=%d">下一页</a>' % (n + 1) if n < 3 else ''
    return (u'<!doctype html><meta charset=utf-8><title>往年信息</title><div class=menu><a href="/">首页</a><a href="/a">关于我们</a>'
            u'<a href="/b">联系我们</a></div><ul class=newslist>%s</ul><div class=pg>%s</div>' % (rows, nxt))


class FakeSite(BaseHTTPRequestHandler):
    jobs = _jobs()
    hits = []

    def log_message(self, *a):
        pass

    def _send(self, body, ctype='text/html; charset=utf-8'):
        b = body.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == '/':
            return self._send(HOME)
        if u.path == '/html/list.html':
            return self._send(LIST)
        if u.path == '/html/static.html':
            return self._send(_static_page(int((q.get('p') or ['1'])[0])))
        if u.path == '/detail':
            rid = (q.get('rid') or [''])[0]
            return self._send(u'<!doctype html><meta charset=utf-8><title>详情</title><div class=nav><a href="/">首页</a></div>'
                              u'<div class=content><h1>%s</h1><p>%s</p></div>' % (rid, u'岗位职责：负责产品事务。' * 30))
        self._send(u'<!doctype html><meta charset=utf-8><p>其他页面</p>')

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8'))
        FakeSite.hits.append(self.path)
        if self.path.startswith('/f/ajax_dict'):
            return self._send(json.dumps({'state': 1, 'object': [{'label': '国有企业'}, {'label': '民营企业'}, {'label': '外资企业'}]}), 'application/json')
        if self.path.startswith('/f/recruit/ajax_list'):
            if self.headers.get('token') != 't0k':
                return self._send(json.dumps({'state': 0}), 'application/json')
            pg, size = int(body['pageNo'][0]), int(body['pageSize'][0])
            rows = self.jobs[(pg - 1) * size: pg * size]
            pages = (len(self.jobs) + size - 1) // size
            return self._send(json.dumps({'state': 1, 'object': {'list': rows, 'pages': pages}}, ensure_ascii=False), 'application/json')
        self._send('{}', 'application/json')


def _free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


@unittest.skipUnless(any(os.path.isfile(p) for _, p in cdp._candidates()), '没有 Chrome / Edge')
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), FakeSite)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = 'http://127.0.0.1:%d' % cls.srv.server_address[1]
        cls.tmp = tempfile.mkdtemp()
        os.environ['TOUDI_AUTOFILL_PROFILE'] = os.path.join(cls.tmp, 'profile')
        os.environ['TOUDI_AUTOFILL_HEADLESS'] = '1'
        cls.port = _free_port()
        cdp.launch('', port=cls.port)
        cs._ALLOW_LOCAL = True
        cls.recipes = os.path.join(cls.tmp, 'finder_data', 'campus_sites.json')

    @classmethod
    def tearDownClass(cls):
        cs._ALLOW_LOCAL = False
        cdp.close_browser(cls.port)
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        os.environ.pop('TOUDI_AUTOFILL_PROFILE', None)
        os.environ.pop('TOUDI_AUTOFILL_HEADLESS', None)

    def test_home_discovers_list_and_pages_through_json(self):
        logs = []
        res = cs.crawl(self.base + '/', {'max_lists': 1, 'max_pages': 6}, port=self.port, browser_path='',
                       recipes_path=self.recipes, refresh=True, log=logs.append, today=TODAY)
        self.assertEqual(len(res['lists']), 1, logs)
        lst = res['lists'][0]
        self.assertTrue(lst['url'].endswith('/html/list.html?type=1'), lst)
        self.assertEqual(lst['how'], 'json', logs)
        titles = [it['title'] for it in res['items']]
        # 每页 5 条；第 17 条（64 天前）起超过时限：第 5 页整页过期就停，过期的不带回
        self.assertEqual(titles[0], '测试单位0 2027届校园招聘公告')
        self.assertEqual(len(titles), 16, logs)
        self.assertEqual(lst['pages'], 5)
        it = res['items'][3]
        self.assertEqual(it['url'], self.base + '/detail?rid=job0003abc')   # 网址从页面上的链接学出来
        self.assertEqual(it['date'], (TODAY - dt.timedelta(days=12)).isoformat())
        self.assertEqual(it['company'], '测试单位3')
        self.assertIn('学历：硕士', it['snippet'])
        self.assertEqual(it['source'], 'campus')
        # 记住了列表页，下次直接用
        rec = cs.load_recipes(self.recipes)['127.0.0.1']
        self.assertEqual(rec['lists'][0]['how'], 'json')

    def test_static_list_with_link_pager(self):
        res = cs.crawl(self.base + '/html/static.html', {'max_lists': 1, 'max_pages': 5}, port=self.port, browser_path='',
                       recipes_path=self.recipes, today=TODAY)
        lst = res['lists'][0]
        self.assertEqual(lst['how'], 'dom')
        self.assertEqual(lst['pages'], 3)
        self.assertEqual(len(res['items']), 30)
        self.assertEqual(res['items'][0]['url'], self.base + '/news/0.html')
        self.assertEqual(res['items'][5]['date'], (TODAY - dt.timedelta(days=5)).isoformat())

    def test_read_page_main_text(self):
        r = cs.read_page(self.base + '/detail?rid=abc', port=self.port, browser_path='')
        self.assertIn('岗位职责', r['text'])
        self.assertNotIn('首页', r['text'][:5])


if __name__ == '__main__':
    unittest.main()
