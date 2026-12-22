# -*- coding: utf-8 -*-
"""网申助手的浏览器集成测试：用无头 Chrome 打开一个本机临时网页，测页面结构读取和真实的点击 / 输入 / 回读。
不联网（网页由测试自己在 127.0.0.1 上提供）、不调模型；资料目录用临时目录。电脑上没有 Chrome / Edge 时自动跳过。"""
import http.server
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import autofill as af
import autofill_skills as sk
import cdp

PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>测试网申</title>
<style>body{font:14px sans-serif;padding:20px}.sec{font-size:18px;font-weight:700;margin:16px 0 8px}
.row{margin:10px 0;display:flex;gap:8px;align-items:center}.lbl{width:110px}
.dd{position:relative;width:200px;border:1px solid #999;padding:3px 6px;cursor:pointer}.dd input{border:0;width:170px;cursor:pointer}
.arrow-down{position:absolute;right:6px;top:8px;width:6px;height:6px;border-right:2px solid #777;border-bottom:2px solid #777;transform:rotate(45deg)}
.pop{position:absolute;left:118px;top:30px;background:#fff;border:1px solid #888;z-index:9;width:200px}.pop span{display:block;padding:3px 8px;cursor:pointer}</style></head>
<body>
<div class="sec">基本信息</div>
<div class="row"><span class="lbl"><span style="color:red">*</span>姓名：</span><input id="name"></div>
<div class="row"><label for="edu" class="lbl">学历：</label><select id="edu"><option value="">请选择</option><option>本科</option><option>硕士研究生</option></select></div>
<div class="row"><span class="lbl">性别：</span><label><input type="radio" name="sex" value="m">男</label><label><input type="radio" name="sex" value="f">女</label></div>
<div class="row"><span class="lbl">毕业时间：</span><input type="date" id="grad"></div>
<div class="row" style="position:relative"><span class="lbl">民族：</span><div class="dd" id="dd"><input readonly placeholder="请选择" id="ddv"><i class="arrow-down"></i></div>
  <div class="pop" id="pop" style="display:none"><span>汉族</span><span>回族</span><span>满族</span></div></div>
<div class="sec">北森控件</div>
<div class="row" style="display:block"><div>籍贯<i>*</i></div><div><div><div class="phoenix-select" id="px1" style="position:relative;width:240px;height:30px;border:1px solid #999"><div class="phoenix-select__placeHolder" style="position:absolute;cursor:pointer">请选择</div><ul class="phoenix-select__content" style="margin:0;padding:0"><li class="phoenix-select__inputWrapper" style="list-style:none;position:relative"><input class="phoenix-select__input phoenix-select__input--unText" style="width:200px;opacity:.2"></li></ul></div></div></div></div>
<div class="row" style="display:block"><div>政治面貌</div><div><div><div class="phoenix-select" id="px2" style="position:relative;width:240px;height:30px;border:1px solid #999"><div class="phoenix-select__placeHolder" style="position:absolute;cursor:pointer">请选择</div><ul class="phoenix-select__content" style="margin:0;padding:0"><li class="phoenix-select__inputWrapper" style="list-style:none;position:relative"><input class="phoenix-select__input phoenix-select__input--unText" style="width:200px;opacity:.2"></li></ul></div></div></div></div>
<div class="sec">附件</div>
<div class="row"><span class="lbl">简历附件：</span><input type="file" id="f"></div>
<div class="row"><label><input type="checkbox" id="agree">我已阅读并同意《个人信息授权书》</label></div>
<button id="draft" onclick="window.LOG.push('draft')">暂存</button> <button id="sub" onclick="window.LOG.push('SUBMIT')">提交申请</button>
<script>window.LOG=[];var dd=document.getElementById('dd'),pop=document.getElementById('pop'),v=document.getElementById('ddv');
dd.onclick=function(e){pop.style.display=pop.style.display==='none'?'block':'none';e.stopPropagation();};
pop.onclick=function(e){if(e.target.tagName==='SPAN'){v.value=e.target.textContent;pop.style.display='none';}e.stopPropagation();};
document.onclick=function(){pop.style.display='none';shut();};
function shut(){document.querySelectorAll('.common-unmodeled-layer').forEach(function(x){x.remove();});}
function layer(btn,html){shut();var r=btn.getBoundingClientRect(),d=document.createElement('div');d.className='common-unmodeled-layer common-unmodeled-layer-placement-bottomLeft';d.style.cssText='position:absolute;z-index:1200;background:#fff;border:1px solid #888;width:420px;left:'+r.left+'px;top:'+(r.bottom+scrollY)+'px';d.innerHTML=html;d.onclick=function(e){e.stopPropagation();};document.body.appendChild(d);return d;}
var px1=document.getElementById('px1'),px2=document.getElementById('px2');
px2.onclick=function(e){e.stopPropagation();var d=layer(px2,'<ul><li class="phoenix-selectList__listItem"><div>群众</div></li><li class="phoenix-selectList__listItem"><div>共青团员</div></li></ul>');
 d.querySelectorAll('li').forEach(function(l){l.onclick=function(){px2.querySelector('input').value=l.textContent;shut();};});};
px1.onclick=function(e){e.stopPropagation();var sel='';var d=layer(px1,'<input placeholder="搜索"><div id="rows"></div><button class="no">取消</button><button class="yes">确定</button>');
 function draw(list){var R=d.querySelector('#rows');R.innerHTML='';list.forEach(function(t){var w=document.createElement('div');w.innerHTML='<span class="icon-container"><svg class="area-icon-RadioUnchecked" width="14" height="14"></svg></span><span class="area-text-label" style="cursor:pointer">'+t.split('/').pop()+'</span>';w.querySelector('svg').style.cursor='pointer';w.querySelector('svg').onclick=function(){sel=t;};R.appendChild(w);});}
 var all=['浙江省/杭州市/拱墅区','浙江省/杭州市/西湖区','浙江省/杭州市/杭州经济技术开发区'];draw(['北京市','浙江省']);
 d.querySelector('input').oninput=function(){var k=this.value;setTimeout(function(){draw(k?all.filter(function(x){return x.indexOf(k)>=0;}):['北京市','浙江省']);},150);};
 d.querySelector('.yes').onclick=function(){if(sel)px1.querySelector('input').value=sel;shut();};d.querySelector('.no').onclick=shut;};</script></body></html>'''


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


try:
    cdp.find_browser()
    HAVE_BROWSER = True
except cdp.BrowserError:
    HAVE_BROWSER = False


@unittest.skipUnless(HAVE_BROWSER, '没有找到 Chrome / Edge，跳过浏览器集成测试')
class BrowserIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        with open(os.path.join(cls.tmp, 'form.html'), 'w', encoding='utf-8') as f:
            f.write(PAGE)
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=cls.tmp, **k)
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        cls.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.port = free_port()
        cls.env = patch.dict(os.environ, {'TOUDI_AUTOFILL_PROFILE': os.path.join(cls.tmp, 'profile'), 'TOUDI_AUTOFILL_HEADLESS': '1'})
        cls.env.start()
        url = 'http://127.0.0.1:%d/form.html' % cls.httpd.server_address[1]
        cdp.launch(url, port=cls.port, headless=True)
        deadline = time.time() + 15
        while time.time() < deadline:
            pages = [p for p in cdp.pages(cls.port) if p['url'] == url]
            if pages:
                break
            time.sleep(0.3)
        time.sleep(1)
        cls.page = cdp.Page(cls.port, pages[0])
        with open(af.PAGE_JS_FILE, 'r', encoding='utf-8') as f:
            cls.js = f.read()
        cls.page.evaluate(cls.js)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.page.close()
        except Exception:
            pass
        cdp.close_browser(cls.port)
        cls.env.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        d = os.path.join(self.tmp, 'data')
        for mod, name, val in [(sk, 'SKILL_DIR', os.path.join(d, 'skills')), (sk, 'MEMORY_FILE', os.path.join(d, 'memory.json'))]:
            p = patch.object(mod, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.ex = af.Executor(self.page, af.Masker(''), host='127.0.0.1', platform='北森', page_js=self.js)
        self.snap()

    def snap(self):
        s = self.page.call_af('snapshot', {})
        self.ex.elmap = {e['id']: e for e in s['els']}
        return s

    def el(self, label):
        for e in self.ex.elmap.values():
            if e.get('lab') == label:
                return e['id']
        self.fail('页面结构里没有“%s”：%s' % (label, [e.get('lab') for e in self.ex.elmap.values()]))

    def test_snapshot_structure(self):
        s = self.snap()
        labs = {e.get('lab'): e for e in s['els']}
        self.assertTrue(labs['姓名']['req'])
        self.assertEqual(labs['姓名']['sec'], '基本信息')
        self.assertEqual(labs['学历']['k'], 'select')
        self.assertEqual(labs['性别']['k'], 'radio')
        self.assertEqual(labs['毕业时间']['w'], 'native-date')
        self.assertEqual(labs['民族']['w'], 'readonly-select')
        self.assertEqual(labs['简历附件']['k'], 'upload')
        self.assertTrue(labs['我已阅读并同意《个人信息授权书》']['consent'])
        self.assertTrue(labs['提交申请']['danger'])
        self.assertFalse(labs['暂存'].get('danger'))

    def test_fill_select_date_dropdown_and_guards(self):
        self.assertTrue(self.ex.run({'op': 'fill', 'el': self.el('姓名'), 'value': '林小满'})['ok'])
        self.assertTrue(self.ex.run({'op': 'select', 'el': self.el('学历'), 'value': '硕士'})['ok'])
        self.assertTrue(self.ex.run({'op': 'select', 'el': self.el('性别'), 'value': '男'})['ok'])
        self.assertTrue(self.ex.run({'op': 'date', 'el': self.el('毕业时间'), 'value': '2026-10-15'})['ok'])
        r = self.ex.run({'op': 'select', 'el': self.el('民族'), 'value': '回族'})   # 自定义下拉：靠“浮起来的选项列表”识别
        self.assertTrue(r['ok'], r)
        self.assertFalse(self.ex.run({'op': 'click', 'el': self.el('提交申请')})['ok'])
        self.assertTrue(self.ex.run({'op': 'click', 'el': self.el('暂存')})['ok'])
        self.assertEqual(self.page.evaluate('window.LOG'), ['draft'])               # 提交从没被点过
        vals = self.page.evaluate("[document.getElementById('name').value, document.getElementById('edu').value, document.querySelector('input[name=sex]:checked').value, document.getElementById('grad').value, document.getElementById('ddv').value]")
        self.assertEqual(vals, ['林小满', '硕士研究生', 'm', '2026-10-15', '回族'])

    def test_beisen_phoenix(self):
        """北森：下拉 / 地区共用 phoenix-select 外壳；透明 input 盖着“请选择”；地区要点圆圈再点确定。"""
        labs = {e.get('lab'): e for e in self.snap()['els']}
        self.assertEqual(labs['政治面貌']['k'], 'select')
        self.assertEqual(labs['籍贯']['w'], 'phoenix-select')
        self.assertNotIn('请选择', labs)
        self.assertTrue(self.ex.run({'op': 'select', 'el': self.el('政治面貌'), 'value': '共青团员'})['ok'])
        r = self.ex.run({'op': 'select', 'el': self.el('籍贯'), 'value': '浙江省/杭州市/西湖区'})
        self.assertTrue(r['ok'], r)
        self.assertEqual(r['value'], '浙江省/杭州市/西湖区')  # 以前会把下一行的圆圈当成“确定”，选成杭州经济技术开发区
        self.page.evaluate("document.getElementById('px2').querySelector('input').value=''")
        r = self.ex.run({'op': 'select', 'el': self.el('政治面貌'), 'value': '少先队员'})
        self.assertFalse(r['ok'])
        self.assertEqual(r['opts'], ['群众', '共青团员'])     # 选不上时要把真实选项告诉模型
        self.assertEqual(self.page.call_af('popupInfo')['popups'], [])  # 失败也要把弹层收起来

    def test_snapshot_with_open_dropdown(self):
        self.page.evaluate("document.getElementById('px2').click()")
        s = self.snap()  # 以前下拉开着时读页面会报 ReferenceError: e is not defined
        self.assertEqual([o['t'] for o in s['popups'][0]['opts']], ['群众', '共青团员'])
        self.assertTrue(all('icon' != e['k'] or e['lab'] != '确定' for e in s['els']))
        self.page.evaluate('shut()')

    def test_screenshot_marks_and_redaction(self):
        self.page.evaluate("document.getElementById('name').value = '13800138000'")
        s = self.snap()
        r = self.page.call_af('mark', [e['id'] for e in s['els'] if e.get('iv')], ['13800138000'])
        self.assertGreater(r['marked'], 3)
        self.assertGreaterEqual(r['redacted'], 1)
        img, meta = self.page.screenshot()
        self.assertTrue(img.startswith('data:image/jpeg;base64,'))
        self.page.call_af('unmark')
        self.page.evaluate("document.getElementById('name').value = ''")


# 智联校园那种“选一个下拉，整块表单重画”的页面；“请选择行政区”弹窗（省 → 市 → 区）；
# 仿 Ant Design Vue 1.x 的远程搜索下拉（打字后 1.5 秒才送回结果，默认列表里没有要找的学校）。
PAGE2 = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>重画测试</title>
<style>body{font:14px sans-serif;padding:20px}.sec{font-size:18px;font-weight:700;margin:16px 0 8px}.row{margin:10px 0}.lbl{display:inline-block;width:110px}
.modal{position:fixed;left:100px;top:60px;width:420px;background:#fff;border:1px solid #888;z-index:50;padding:10px}.modal span{display:inline-block;margin:4px 8px;cursor:pointer}
.ant-select{display:inline-block;position:relative;width:240px;border:1px solid #999}.ant-select-selection{min-height:26px;cursor:pointer}.ant-select-search__field{border:0;width:220px}
.ant-select-dropdown{position:absolute;background:#fff;border:1px solid #888;z-index:20;width:240px}.ant-select-dropdown-menu-item{padding:3px 8px;cursor:pointer;list-style:none}</style></head><body>
<div class="sec">个人基本信息</div><div id="form"></div>
<div class="sec">教育经历</div>
<div class="row"><span class="lbl">学校</span><div class="ant-select ant-select-enabled" id="school"><div class="ant-select-selection ant-select-selection--single" role="combobox"><div class="ant-select-selection__rendered"><div class="ant-select-selection-selected-value" id="schoolv"></div><div class="ant-select-search ant-select-search--inline"><div class="ant-select-search__field__wrap"><input class="ant-select-search__field" autocomplete="off"></div></div></div></div></div></div>
<div class="modal" id="dlg" role="dialog" style="display:none"><div class="title">请选择行政区</div><div id="lv"></div><button id="cc">取消</button></div>
<script>
var V={yj:'',hy:'',da:'',sy:'',jj1:'',jj2:''},R={'北京':{'北京':['东城区']},'浙江':{'杭州':['上城区','西湖区'],'宁波':['海曙区']}},tgt='';
function draw(){var f=document.getElementById('form');f.innerHTML='';
 function sel(k,l,o){var d=document.createElement('div');d.className='row';d.innerHTML='<label class="lbl" for="'+k+'">'+l+'</label><select id="'+k+'"><option value="">请选择</option>'+o.map(function(x){return '<option'+(V[k]===x?' selected':'')+'>'+x+'</option>';}).join('')+'</select>';f.appendChild(d);d.querySelector('select').onchange=function(){V[k]=this.value;setTimeout(draw,50);};}
 function txt(k,l,ro){var d=document.createElement('div');d.className='row';d.innerHTML='<span class="lbl">'+l+'</span><input '+(ro?'readonly placeholder="请选择"':'')+'>';f.appendChild(d);var i=d.querySelector('input');i.value=V[k];
  if(ro)i.onclick=function(){tgt=k;lvl(0);document.getElementById('dlg').style.display='block';};else i.onchange=function(){V[k]=this.value;setTimeout(draw,50);};}
 sel('yj','是否应届',['是','否']);sel('hy','婚姻状况',['未婚','已婚']);txt('da','档案存放单位');txt('sy','生源地',true);txt('jj1','联系人');txt('jj2','联系人');}
var pv,ct;function lvl(n,a){var L=document.getElementById('lv');L.innerHTML='';var list=n===0?Object.keys(R):n===1?Object.keys(R[pv]):R[pv][ct];
 list.forEach(function(x){var s=document.createElement('span');s.textContent=x;s.onclick=function(){if(n===0){pv=x;lvl(1);}else if(n===1){ct=x;lvl(2);}else{V[tgt]=pv+'-'+ct+'-'+x;document.getElementById('dlg').style.display='none';setTimeout(draw,50);}};L.appendChild(s);});}
document.getElementById('cc').onclick=function(){document.getElementById('dlg').style.display='none';};
draw();
var D=['北京大学','复旦大学','南开大学'],ALL=D.concat(['示例大学','示例大学（南校区）','样例大学']),sc=document.getElementById('school'),inp=sc.querySelector('input'),dd=null,tm=0;
function menu(list,msg){if(!dd){dd=document.createElement('div');dd.className='ant-select-dropdown ant-select-dropdown--single ant-select-dropdown-placement-bottomLeft';document.body.appendChild(dd);}
 var r=sc.getBoundingClientRect();dd.style.left=r.left+'px';dd.style.top=(r.bottom+scrollY)+'px';dd.style.display='block';
 dd.innerHTML='<ul class="ant-select-dropdown-menu" role="listbox">'+(list.length?list.map(function(x){return '<li class="ant-select-dropdown-menu-item" role="option">'+x+'</li>';}).join(''):'<li class="ant-select-dropdown-menu-item ant-select-dropdown-menu-item-disabled">'+msg+'</li>')+'</ul>';
 dd.querySelectorAll('li[role=option]').forEach(function(li){li.onmousedown=function(e){e.preventDefault();document.getElementById('schoolv').textContent=li.textContent;inp.value='';dd.style.display='none';};});}
sc.onclick=function(){inp.focus();menu(D);};
inp.oninput=function(){var k=inp.value;menu([],'加载中');clearTimeout(tm);tm=setTimeout(function(){menu(ALL.filter(function(x){return x.indexOf(k)>=0;}),'暂无数据');},1500);};
document.addEventListener('mousedown',function(e){if(dd&&!sc.contains(e.target)&&!dd.contains(e.target))dd.style.display='none';});
</script></body></html>"""


@unittest.skipUnless(HAVE_BROWSER, '没有找到 Chrome / Edge，跳过浏览器集成测试')
class RerenderDialogSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        with open(os.path.join(cls.tmp, 'form2.html'), 'w', encoding='utf-8') as f:
            f.write(PAGE2)
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=cls.tmp, **k)
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        cls.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.port = free_port()
        cls.env = patch.dict(os.environ, {'TOUDI_AUTOFILL_PROFILE': os.path.join(cls.tmp, 'profile'), 'TOUDI_AUTOFILL_HEADLESS': '1'})
        cls.env.start()
        cls.url = 'http://127.0.0.1:%d/form2.html' % cls.httpd.server_address[1]
        cdp.launch(cls.url, port=cls.port, headless=True)
        deadline = time.time() + 15
        while time.time() < deadline:
            pages = [p for p in cdp.pages(cls.port) if p['url'] == cls.url]
            if pages:
                break
            time.sleep(0.3)
        time.sleep(1)
        cls.page = cdp.Page(cls.port, pages[0])
        with open(af.PAGE_JS_FILE, 'r', encoding='utf-8') as f:
            cls.js = f.read()
        cls.page.add_script_on_new_document(cls.js)
        cls.page.evaluate(cls.js)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.page.close()
        except Exception:
            pass
        cdp.close_browser(cls.port)
        cls.env.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        d = os.path.join(self.tmp, 'data')
        for mod, name, val in [(sk, 'SKILL_DIR', os.path.join(d, 'skills')), (sk, 'MEMORY_FILE', os.path.join(d, 'memory.json'))]:
            p = patch.object(mod, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.reload()
        self.ex = af.Executor(self.page, af.Masker(''), host='127.0.0.1', platform='智联招聘', page_js=self.js)
        self.snap()

    def reload(self):
        self.page.evaluate('location.reload()')
        time.sleep(1.2)
        self.page.evaluate(self.js)

    def snap(self):
        self.ex.js('seed', self.ex.max_id)
        s = self.ex.js('snapshot', {})
        self.ex.set_view({e['id']: e for e in s['els']}, s.get('doc'))
        return s

    def ids(self, label):
        return [e['id'] for e in self.ex.elmap.values() if e.get('lab') == label]

    def vals(self):
        return self.page.evaluate('JSON.stringify(V)')

    def test_rerender_whole_form(self):
        # 一批动作用的都是重画前的编号：每填一个，整块表单就换成新元素
        acts = [('select', '是否应届', '是'), ('select', '婚姻状况', '未婚'), ('fill', '档案存放单位', '杭州市人才服务中心')]
        old = {l: self.ids(l)[0] for _, l, _ in acts}
        for op, l, v in acts:
            r = self.ex.run({'op': op, 'el': old[l], 'value': v})
            self.assertTrue(r['ok'], r)
        self.assertIn('"yj":"是","hy":"未婚","da":"杭州市人才服务中心"', self.vals())
        moved = self.ex.js('moved', 0)
        self.assertTrue(any(m['lab'] == '婚姻状况' for m in moved), moved)

    def test_rerender_same_label_by_order(self):
        a, b = self.ids('联系人')
        self.assertTrue(self.ex.run({'op': 'select', 'el': self.ids('是否应届')[0], 'value': '否'})['ok'])  # 触发重画
        self.assertTrue(self.ex.run({'op': 'fill', 'el': b, 'value': '第二个'})['ok'])
        self.assertTrue(self.ex.run({'op': 'fill', 'el': a, 'value': '第一个'})['ok'])
        self.assertIn('"jj1":"第一个","jj2":"第二个"', self.vals())

    def test_gone_when_label_disappears(self):
        el = self.ids('档案存放单位')[0]
        self.page.evaluate("document.querySelectorAll('#form .row')[2].remove()")
        r = self.ex.run({'op': 'fill', 'el': el, 'value': 'x'})
        self.assertFalse(r['ok'])
        self.assertIn('不在页面上', r['msg'])

    def test_reload_never_reuses_old_numbers(self):
        before = {e['id']: e.get('lab') for e in self.ex.elmap.values()}
        self.reload()
        self.page.call_af('snapshot', {})  # 新页面上的脚本从 1 开始编号：旧编号 [1] 在新页面上可能是别的格子
        el = self.ids('婚姻状况')[0]
        r = self.ex.run({'op': 'select', 'el': el, 'value': '已婚'})
        self.assertTrue(r['ok'], r)
        self.assertIn('"hy":"已婚"', self.vals())
        self.assertIn('"yj":""', self.vals())          # 没有填到别的格子上
        s = self.snap()
        for e in s['els']:  # 新编号都排在旧编号后面；旧编号只会出现在按标签重新对上的同一个格子上
            self.assertTrue(int(e['id']) > max(int(k) for k in before) or before.get(e['id']) == e.get('lab'), (e['id'], e.get('lab')))

    def test_region_dialog_levels(self):
        el = self.ids('生源地')[0]
        r = self.ex.run({'op': 'select', 'el': el, 'value': '浙江省/杭州市/西湖区'})
        self.assertTrue(r['ok'], r)
        self.assertIn('"sy":"浙江-杭州-西湖区"', self.vals())
        self.assertFalse(self.page.evaluate("document.getElementById('dlg').style.display==='block'"))

    def test_region_dialog_not_found_closes(self):
        r = self.ex.run({'op': 'select', 'el': self.ids('生源地')[0], 'value': '广东-广州-天河区'})
        self.assertFalse(r['ok'])
        self.assertIn('浙江', r.get('opts') or [])
        self.assertFalse(self.page.evaluate("document.getElementById('dlg').style.display==='block'"))  # 弹窗关掉了，不会挡住“保存”

    def test_remote_search_select(self):
        r = self.ex.run({'op': 'select', 'el': self.ids('学校')[0], 'value': '示例大学'})
        self.assertTrue(r['ok'], r)
        self.assertEqual(self.page.evaluate("document.getElementById('schoolv').textContent"), '示例大学')

    def test_region_helpers(self):
        self.assertEqual(af.region_levels('浙江省杭州市西湖区'), ['浙江省', '杭州市', '西湖区'])
        self.assertEqual(af.region_levels('浙江-杭州-西湖区'), ['浙江', '杭州', '西湖区'])
        self.assertEqual(af.region_key('浙江省'), af.region_key('浙江'))
        self.assertEqual(af.region_key('西湖区'), af.region_key('西湖'))


if __name__ == '__main__':
    unittest.main()
