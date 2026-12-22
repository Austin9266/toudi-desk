# -*- coding: utf-8 -*-
"""招聘信息识别、笔面试日程、日历写入。不联网、不碰真日历。"""
import datetime,json,os,shutil,tempfile,unittest
from unittest.mock import patch
import db,intake,exam_events,calendar_export,web_fetch,job_eval,ai_providers as ai
from importer import url_key

TODAY=datetime.date(2026,11,14)

class Url(unittest.TestCase):
    def test_url_key(self):
        self.assertEqual(url_key('HTTPS://X.com/a/?b=1#ab199e91cedbd40ba8f0fa5b6264ec67'),url_key('http://x.com/a?b=1'))
        self.assertNotEqual(url_key('https://x.com/#/job/1'),url_key('https://x.com/#/job/2'));self.assertEqual(url_key('chrome://x'),'')

class Recruit(unittest.TestCase):
    def test_urls_must_come_from_material(self):
        g={'allowed':['https://campus.example.com/'],'article_urls':['https://mp.weixin.qq.com/s/abc']}
        rows=intake._postprocess([{'单位名称':'示例科技','投递网址':'https://campus.example.com','投递截止时间':'2026-11-30','单位性质':'民企'},
                                  {'单位名称':'乙','投递网址':'https://made.up/x','可投递岗位':['产品','运营']},{'可投递岗位':'无单位'}],g,TODAY)
        self.assertEqual(len(rows),2);self.assertEqual(rows[0]['投递网址'],'https://campus.example.com/');self.assertEqual(rows[0]['投递截止时间'],'2026年11月30日');self.assertEqual(rows[0]['单位性质'],'')
        self.assertEqual(rows[1]['投递网址'],'https://mp.weixin.qq.com/s/abc');self.assertEqual(rows[1]['可投递岗位'],'产品、运营');self.assertTrue(any('不在原文' in x for x in rows[1]['_issues']))
    def test_weixin_parse_and_block(self):
        doc='<html><meta property="og:title" content="某集团2027校招"><span id="js_name"> 某集团招聘 </span><script>var ct = "1794400000";</script><div id="js_content"><p>网申截止11月30日</p><a href="https://hr.example.com/apply">投递</a><img data-src="https://mmbiz.qpic.cn/a.png"></div><script>var x=1</script></html>'
        out=web_fetch._weixin(doc,'https://mp.weixin.qq.com/s/abc')
        self.assertEqual(out['title'],'某集团2027校招');self.assertEqual(out['account'],'某集团招聘');self.assertIn('网申截止',out['text']);self.assertEqual(out['links'][0]['url'],'https://hr.example.com/apply');self.assertEqual(len(out['images']),1)
        self.assertIn('参数错误',web_fetch._weixin('<html><body><div>参数错误</div></body></html>','https://mp.weixin.qq.com/s/x')['blocked'])
        with self.assertRaises(web_fetch.FetchError):web_fetch._check_public('http://127.0.0.1:8765/api/jobs')
        self.assertEqual(web_fetch.find_urls('见 https://a.com/x?y=1。和(https://b.cn/z)'),['https://a.com/x?y=1','https://b.cn/z'])

class Exam(unittest.TestCase):
    def test_check_and_calendar(self):
        e={'单位':'某公司','类型':'笔试','日期':'2026-11-21','开始':'9:00','结束':'11:30','星期':'周五','形式':'线上','地点或链接':'https://exam.example.com/a'}
        ev,issues,blocking=exam_events.check_event(e,TODAY);self.assertFalse(blocking);self.assertTrue(any('周六' in x for x in issues));self.assertEqual(ev['开始'],'09:00')
        it=calendar_export.build(e,'1440, 30',TODAY);self.assertEqual(it['alarms'],[1440,30]);self.assertEqual(it['url'],'https://exam.example.com/a');self.assertFalse(it['allday'])
        ics=calendar_export.make_ics([it]);self.assertIn('DTSTART;TZID=Asia/Shanghai:20261121T090000',ics);self.assertIn('TRIGGER:-PT30M',ics);self.assertTrue(all(len(l.encode())<=75 for l in ics.split('\r\n')))
        d=calendar_export.build({'单位':'某公司','类型':'测评','日期':'2026-11-20','结束':'18:00','限时任务':True},None,TODAY);self.assertEqual(d['start'].hour,17);self.assertIn('截止',d['title'])
        a=calendar_export.build({'单位':'某公司','类型':'面试','日期':'2026-11-25'},None,TODAY);self.assertTrue(a['allday']);self.assertIn('DTSTART;VALUE=DATE:20261125',calendar_export.make_ics([a]))
        for bad in [{'类型':'面试','日期':'2026-11-25'},{'单位':'x','日期':'11月25日'},{'单位':'x','日期':'2026-11-25','开始':'25:00'}]:
            with self.assertRaises(calendar_export.CalendarError):calendar_export.build(bad,None,TODAY)
        with self.assertRaises(calendar_export.CalendarError):calendar_export.build(e,'abc',TODAY)
    def test_fallback_without_ai(self):
        with patch('ai_providers.active_info',return_value={'configured':False,'label':'x','model':'m','id':'deepseek','storage':'keychain'}):
            out=exam_events.extract('请于2026年11月25日下午2点30-4点参加面试，线下，携带身份证。',use_ai=True,today=TODAY)
        ev=out['events'][0];self.assertEqual((ev['日期'],ev['开始'],ev['结束'],ev['类型']),('2026-11-25','14:30','16:00','面试'));self.assertTrue(ev['_blocking'])

class Eval(unittest.TestCase):
    def test_profile_rejects_id_number(self):
        with self.assertRaises(ValueError):job_eval.save_profile('身份证 11010120000101123X')
class ICloudCalendar(unittest.TestCase):
    """写入 iCloud 日历：这里用假的日历组件，只验证请求内容、记录文件、旧日程搬迁和报错。"""
    def setUp(self):
        self.tmp=tempfile.mkdtemp();self.old=(calendar_export.LOG_FILE,calendar_export._run_helper,calendar_export.mac_available)
        calendar_export.LOG_FILE=os.path.join(self.tmp,'calendar_log.json');calendar_export.mac_available=lambda:True;self.reqs=[]
        self.item=calendar_export.build({'单位':'某公司','类型':'笔试','日期':'2026-11-21','开始':'09:00','结束':'11:00','形式':'线上'},None,TODAY)
    def tearDown(self):
        calendar_export.LOG_FILE,calendar_export._run_helper,calendar_export.mac_available=self.old;shutil.rmtree(self.tmp)
    def fake(self,out):
        def run(req,timeout=150):
            self.reqs.append(req);return out(req) if callable(out) else out
        calendar_export._run_helper=run
    def log(self):
        return json.load(open(calendar_export.LOG_FILE,encoding='utf-8'))
    def test_write_then_replace(self):
        self.fake(lambda q:{'ok':True,'account':'iCloud','calendar':'求职','created':not self.reqs[1:],'moved':[],'elsewhere':[],
                            'results':[{'ok':True,'id':'ID%d'%len(self.reqs),'ext':'EXT','replaced':1 if q['items'][0]['old'] else 0}]})
        r=calendar_export.add_to_mac_calendar([self.item]);q=self.reqs[0]
        self.assertEqual((q['op'],q['calendar'],q['items'][0]['start'],q['items'][0]['end'],q['items'][0]['old']),('add','求职',[2026,11,21,9,0],[2026,11,21,11,0],None))
        self.assertTrue(r[0]['ok']);self.assertIn('iCloud·求职',r[0]['message']);self.assertIn('新建',r[0]['notes'][0])
        e=self.log()[self.item['key']];self.assertEqual((e['account'],e['id'],e['ext']),('iCloud','ID1','EXT'))
        r=calendar_export.add_to_mac_calendar([self.item]);old=self.reqs[1]['items'][0]['old']
        self.assertEqual(old['ids'],['ID1','EXT']);self.assertEqual(old['start'],[2026,11,21,9,0]);self.assertTrue(r[0]['replaced'])
        calendar_export.add_to_mac_calendar([self.item],replace=False);self.assertIsNone(self.reqs[2]['items'][0]['old'])
    def test_errors_never_fall_back_to_local(self):
        for out,word in (({'ok':False,'code':'no_icloud','sources':[{'title':'我的 Mac','type':0}]},'没有 iCloud 账户'),({'ok':False,'code':'denied'},'完全访问'),
                         ({'ok':False,'code':'create_failed','detail':'x'},'新建日历')):
            self.fake(out)
            with self.assertRaises(calendar_export.CalendarError) as c:calendar_export.add_to_mac_calendar([self.item])
            self.assertIn(word,str(c.exception));self.assertFalse(os.path.exists(calendar_export.LOG_FILE))
        self.fake({'ok':True,'results':[{'ok':False,'code':'save_failed','detail':'boom'}]})
        r=calendar_export.add_to_mac_calendar([self.item]);self.assertFalse(r[0]['ok']);self.assertIn('boom',r[0]['message']);self.assertEqual(self.log(),{})
        self.fake({'ok':True,'account':'iCloud','exists':False,'elsewhere':['我的 Mac']})
        st=calendar_export.calendar_status('求职');self.assertIn('新建',st['message']);self.assertIn('我的 Mac',st['message']);self.assertEqual(self.reqs[-1]['op'],'status')
        self.assertNotIn('osascript',open(calendar_export.__file__,encoding='utf-8').read())

if __name__=='__main__':unittest.main()
