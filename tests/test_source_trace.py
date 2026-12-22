# -*- coding: utf-8 -*-
"""追源头（source_trace）的测试：不联网，网页读取用假函数。"""
import datetime
import unittest

import source_trace as st


class Score(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(st.score_link('https://demo.hotjob.cn/', '')[1], 'apply')
        self.assertGreaterEqual(st.score_link('https://demo.hotjob.cn/')[0], 9)
        self.assertEqual(st.score_link('https://career.energy-example.com.cn/campus/index', '')[1], 'apply')
        self.assertEqual(st.score_link('https://www.abc.com/news/123.html', '阅读原文')[1], 'notice')
        self.assertEqual(st.score_link('https://www.abc.com/x', '点击这里网申')[1], 'apply')
        self.assertEqual(st.score_link('https://xiaoyuan.zhaopin.com/job/1', '')[1], 'board')
        self.assertEqual(st.score_link('https://weibo.com/u/1', '官方微博'), (0, ''))
        self.assertEqual(st.score_link('https://a.com/logo.png', '网申')[0], 0)
        self.assertEqual(st.score_link('https://a.com/岗位表.xlsx', '岗位表')[1], 'file')
        # 转载站自己的栏目页扣分
        s_same, _ = st.score_link('https://job.example.edu.cn/frontpage/demo/html/newsList.html?id=1', '招聘信息', {'job.example.edu.cn'})
        s_other, _ = st.score_link('https://www.example.gov.cn/x/zhaopin.html', '招聘公告', {'job.example.edu.cn'})
        self.assertLess(s_same, s_other)

    def test_company_core(self):
        self.assertEqual(st.company_core('示例保险股份有限公司'), '示例保险')
        self.assertEqual(st.company_core('示例市产业投资发展集团业务中心')[:4], '示例市产')
        self.assertEqual(st.company_core(''), '')


def gather_of(text, links, url='https://mp.weixin.qq.com/s/abc', qrs=None):
    return {'sources': [{'type': '公众号文章', 'label': '某公众号：转载', 'text': text, 'url': url, 'links': links}],
            'qrs': qrs or [], 'allowed': [url] + [l['url'] for l in links], 'ai_images': [], 'warnings': []}


class Trace(unittest.TestCase):
    def test_direct_ats_link_in_repost(self):
        g = gather_of('示例业务中心2027年度招聘。报名网址：https://demo.hotjob.cn/ 即日起至12月25日', [])
        g['allowed'].append('https://demo.hotjob.cn/')
        tr = st.trace(g, {'company': '示例业务中心', 'url': 'https://mp.weixin.qq.com/s/abc'}, fetch=lambda u: self.fail('不该去读'))
        self.assertEqual(tr['best']['url'], 'https://demo.hotjob.cn/')

    def test_follow_read_original_to_apply_entry(self):
        pages = {
            'https://www.energy-example.com.cn/news/2026/zp.html': {'title': '示例能源2027届校园招聘公告', 'final_url': 'https://www.energy-example.com.cn/news/2026/zp.html',
                                                         'text': '示例能源集团有限公司2027届高校毕业生招聘公告。应聘者请登录招聘系统投递简历。' * 3,
                                                         'links': [{'url': 'https://zhaopin.energy-example.com.cn/campus', 'text': '示例能源招聘平台'},
                                                                   {'url': 'https://www.energy-example.com.cn/', 'text': '首页'}]},
        }
        reads = []

        def fetch(u):
            reads.append(u)
            if u not in pages:
                raise ValueError('404')
            return pages[u]
        g = gather_of('转载：示例能源2027届校园招聘公告……详情请点击阅读原文',
                      [{'url': 'https://www.energy-example.com.cn/news/2026/zp.html', 'text': '阅读原文'},
                       {'url': 'https://mp.weixin.qq.com/s/other', 'text': '往期回顾'}])
        logs = []
        tr = st.trace(g, {'company': '示例能源集团有限公司', 'url': 'https://mp.weixin.qq.com/s/abc'}, fetch=fetch, log=logs.append)
        self.assertEqual(reads, ['https://www.energy-example.com.cn/news/2026/zp.html'])
        self.assertEqual(tr['chain'][0]['title'], '示例能源2027届校园招聘公告')
        self.assertEqual(tr['best']['url'], 'https://zhaopin.energy-example.com.cn/campus')
        self.assertIn('https://zhaopin.energy-example.com.cn/campus', g['allowed'])     # 追到的页面上的链接进白名单
        self.assertEqual(g['sources'][-1]['url'], 'https://www.energy-example.com.cn/news/2026/zp.html')   # 原始公告成为新材料
        self.assertIn('原始页面', st.material_block(tr))

    def test_irrelevant_page_ignored_and_browser_fallback(self):
        g = gather_of('某单位招聘，详见官网', [{'url': 'https://www.unit-a.com/jobs/notice1', 'text': '官网公告'},
                                         {'url': 'https://www.other.com/news/2', 'text': '详情'}])

        def fetch(u):
            if 'unit-a' in u:
                return {'title': '', 'text': '', 'links': [], 'final_url': u}   # 脚本加载，读不到
            return {'title': '别的新闻', 'text': '今天天气很好，和招聘没关系。' * 20, 'links': [{'url': 'https://x.hotjob.cn/', 'text': '网申'}], 'final_url': u}

        def browser(u):
            return {'title': '甲单位2027校园招聘', 'url': u, 'final_url': u, 'text': '甲单位2027届校园招聘，网申入口见下方。' * 5,
                    'links': [{'url': 'https://unit-a.zhiye.com/campus', 'text': '网申入口'}]}
        tr = st.trace(g, {'company': '甲单位有限公司'}, fetch=fetch, browser_read=browser)
        self.assertEqual(tr['best']['url'], 'https://unit-a.zhiye.com/campus')
        self.assertNotIn('https://x.hotjob.cn/', [c['url'] for c in tr['apply']])   # 无关页面上的链接不要
        self.assertEqual(tr['chain'][0]['how'], '专用浏览器读取')

    def test_qr_counts(self):
        g = gather_of('扫码投递', [], qrs=[{'payload': 'https://u.wechat.com/xyz', 'final': 'https://abc.mokahr.com/campus-recruitment/abc', 'kind': '网址', 'from': '文章第 2 张图'}])
        g['allowed'] += ['https://u.wechat.com/xyz', 'https://abc.mokahr.com/campus-recruitment/abc']
        tr = st.trace(g, {'company': 'ABC'}, fetch=lambda u: (_ for _ in ()).throw(ValueError('x')))
        self.assertEqual(tr['best']['url'], 'https://abc.mokahr.com/campus-recruitment/abc')

    def test_nothing_found(self):
        g = gather_of('某单位招聘产品，简历发邮箱。', [{'url': 'https://mp.weixin.qq.com/s/other', 'text': '往期回顾'}])
        tr = st.trace(g, {'company': '某单位'}, fetch=lambda u: self.fail('不该读'))
        self.assertIsNone(tr['best'])
        self.assertEqual(tr['apply'], [])


class WeixinReadOriginal(unittest.TestCase):
    def test_read_original_link_extracted(self):
        import web_fetch
        doc = ('<html><head><meta property="og:title" content="转载：某集团2027校招"></head><body><div id="js_content"><p>' + '某集团招聘公告正文。' * 10 +
               '</p></div><script>var msg_source_url = \'https://www.unit-example.com.cn/news/zp.html?a=1\\x26b=2\';</script></body></html>')
        out = web_fetch._weixin(doc, 'https://mp.weixin.qq.com/s/x')
        self.assertEqual(out['links'][0], {'url': 'https://www.unit-example.com.cn/news/zp.html?a=1&b=2', 'text': '阅读原文'})


class Search(unittest.TestCase):
    def test_official_candidates_filtered(self):
        res = [{'title': '示例保险2027校园招聘-官网', 'url': 'https://www.example-life.com/join/campus', 'snippet': ''},
               {'title': '示例保险2027校园招聘', 'url': 'https://www.gaoxiaojob.com/x', 'snippet': ''},     # 转载站
               {'title': '示例保险网申', 'url': 'https://example.hotjob.cn/', 'snippet': ''},
               {'title': '别家公司招聘', 'url': 'https://career.other.com/', 'snippet': ''},             # 不是这家
               {'title': '示例保险 智联招聘', 'url': 'https://xiaoyuan.zhaopin.com/c/1', 'snippet': ''}]  # 求职平台
        qs = []
        out = st.search_official('示例保险股份有限公司', lambda q, n: (qs.append(q), res)[1], datetime.date(2026, 12, 12))
        self.assertIn('2027届', qs[0])
        self.assertEqual({o['url'] for o in out}, {'https://www.example-life.com/join/campus', 'https://example.hotjob.cn/'})


if __name__ == '__main__':
    unittest.main()
