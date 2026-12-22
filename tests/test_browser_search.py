# -*- coding: utf-8 -*-
"""浏览器搜索（必应）：查询拼写、跳转链接还原、日期、接入 web_search。不开浏览器。"""
import base64
import datetime
import unittest
from unittest.mock import patch

import browser_search as bs
import web_search as ws

TODAY = datetime.date(2026, 12, 21)


class T(unittest.TestCase):
    def test_query(self):
        self.assertEqual(bs.build_query('2027届 产品', ['gov.cn'], words='人社 事业单位'), '2027届 产品 人社 事业单位')
        self.assertNotIn('site:', bs.build_query('产品', ['a.com'], ['z.com'], domain='mp.weixin.qq.com'))
        self.assertTrue(bs.host_ok('https://rsj.sh.gov.cn/x', ['gov.cn']))
        self.assertFalse(bs.host_ok('https://xgov.cn/x', ['gov.cn']))
        self.assertFalse(bs.host_ok('https://www.zhaopin.com/x', None, ['zhaopin.com']))
        self.assertTrue(bs.host_ok('https://mp.weixin.qq.com/s/1', None, None, 'mp.weixin.qq.com'))

    def test_url_filter(self):
        u = bs.search_url('产品', datetime.date(2026, 11, 21), TODAY)
        self.assertIn('ez5_', u); self.assertTrue(u.startswith('https://cn.bing.com/search?'))

    def test_real_url(self):
        target = 'https://www.example.com/job?id=1'
        enc = base64.urlsafe_b64encode(target.encode()).decode().rstrip('=')
        self.assertEqual(bs.real_url('https://cn.bing.com/ck/a?!&&p=x&u=a1' + enc + '&ntb=1'), target)
        self.assertEqual(bs.real_url('https://x.com/a'), 'https://x.com/a')

    def test_normalize(self):
        items = [{'title': '某集团 2027 校园招聘', 'href': 'https://a.com/1', 'snippet': '2026年12月3日 · 产品岗 若干', 'site': 'a.com'},
                 {'title': 'B', 'href': 'https://b.com/2', 'snippet': '3 天之前 · 内容', 'date': ''},
                 {'title': 'dup', 'href': 'https://a.com/1'}, {'title': 'bad', 'href': 'javascript:;'}]
        out = bs.normalize(items, ws.parse_date, TODAY)
        self.assertEqual([x['url'] for x in out], ['https://a.com/1', 'https://b.com/2'])
        self.assertEqual(out[0]['date'], '2026-12-03'); self.assertEqual(out[0]['summary'], '产品岗 若干')
        self.assertEqual(out[1]['date'], '2026-12-18')

    def test_engine_wiring(self):
        self.assertTrue(ws.configured('browser'))
        self.assertEqual([e for e in ws.engines() if e['id'] == 'browser'][0]['price'], 0.0)
        fake = {'query': 'q', 'results': [{'title': 't', 'url': 'https://a.com', 'snippet': '', 'summary': '', 'date': '', 'site': 'a.com', 'score': None, 'authority': None}]}
        with patch('browser_search.search', return_value=fake) as m:
            r = ws.search('browser', '产品', sites=['gov.cn'], after=datetime.date(2026, 11, 1), today=TODAY)
        self.assertEqual((r['cost'], r['billed'], len(r['results'])), (0.0, False, 1))
        self.assertEqual(m.call_args[0][1], ['gov.cn'])


if __name__ == '__main__':
    unittest.main()
