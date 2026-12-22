/* 网申助手注入页面的脚本。只在“网申专用浏览器”里、由投递台通过 Chrome DevTools 协议注入（见 autofill.py）。
   作用：读出页面结构（可填的格子、按钮、弹窗、已打开的下拉/日期面板、已保存的条目、报错和提示消息），
   帮 Python 端定位元素、回读填写结果、在截图上标编号、显示右下角的状态条、记录人工演示的操作。
   本脚本不发任何网络请求、不读 cookie / 存储；页面上的点击和输入只由 Python 端用浏览器的原生输入事件完成。
   所有入口都挂在 window.__tdAF 上；元素用 data-td-id 属性编号（页面刷新后重新编号，Python 端用 doc 区分）。 */
(function () {
  'use strict';
  var VERSION = 10;
  if (window.__tdAF && window.__tdAF.version === VERSION) return 'same';
  var ATTR = 'data-td-id';
  var HOST = '__td_af_host', MARKS = '__td_af_marks';
  var S = window.__tdAF_state || (window.__tdAF_state = {
    n: 0, doc: Math.random().toString(36).slice(2, 10), msgs: [], rec: null, map: {}, lastSnap: 0, obs: null
  });
  if (!S.fp) S.fp = {};      // 编号 → 格子特征（区块 + 标签 + 控件 + 占位提示 + 同名第几个），页面重画后按它重新找
  if (!S.moved) S.moved = []; // 重新找到过的编号（给 Python 端记日志）

  // ------------------------------------------------------------------ 小工具
  function norm(s) { return String(s == null ? '' : s).replace(/[\s 　]+/g, ' ').trim(); }
  function short(s, n) { s = norm(s); return s.length > n ? s.slice(0, n - 1) + '…' : s; }
  function cls(el) { var c = el && el.className; return typeof c === 'string' ? c : (c && c.baseVal) || ''; }
  function has(el, re) { return re.test(cls(el)); }
  function ours(el) { while (el) { if (el.id === HOST || el.id === MARKS) return true; el = el.parentElement || (el.getRootNode && el.getRootNode().host) || null; } return false; }
  function idOf(el) {
    var v = el.getAttribute(ATTR);
    if (!v) { v = String(++S.n); el.setAttribute(ATTR, v); }
    S.map[v] = el;
    return v;
  }
  function byId(id) {
    id = String(id).replace(/^e/, '');
    var el = S.map[id];
    if (el && el.isConnected && el.getAttribute(ATTR) === id) return el;
    var docs = allDocs();
    for (var i = 0; i < docs.length; i++) {
      el = docs[i].doc.querySelector('[' + ATTR + '="' + id + '"]');
      if (el) { S.map[id] = el; return el; }
    }
    return relocate(id);
  }
  // ------------------------------------------------------------------ 页面重画后按特征重新找格子
  // 智联等 Vue 表单每选一个下拉就整块重画：旧元素被换掉，编号（data-td-id）跟着没了。
  // 这里按快照时记下的特征重新读一遍页面结构，只有唯一对得上时才把旧编号贴到新元素上；对不上就当“不在页面上”，绝不猜。
  function fpKey(e) { return [e.lab || '', e.k || '', e.w || '', e.sec || '', e.ph || '', e.dlg ? 1 : 0].join('\u0001'); }
  var FIELD_KINDS = /^(text|textarea|select|multiselect|cascader|date|daterange|time|picker|radio|checkboxes|checkbox|switch|number)$/;
  function recordFp(els) {
    var groups = {};
    els.forEach(function (e) { if (e.lab && !e.pop) (groups[fpKey(e)] = groups[fpKey(e)] || []).push(e); });
    Object.keys(groups).forEach(function (key) {
      var g = groups[key];
      g.forEach(function (e, i) { S.fp[e.id] = {key: key, n: i, c: g.length, field: FIELD_KINDS.test(e.k || '') ? 1 : 0}; });
    });
    var ks = Object.keys(S.fp);
    if (ks.length > 5000) ks.slice(0, ks.length - 3000).forEach(function (k) { delete S.fp[k]; });
  }
  function relocate(id) {
    var fp = S.fp[id];
    if (!fp || S.relocating) return null;
    S.relocating = true;
    var s;
    try { s = snapshot({internal: 1}); } catch (e) { s = null; } finally { S.relocating = false; }
    if (!s) return null;
    var c = s.els.filter(function (e) { return e.id !== id && fpKey(e) === fp.key; });
    var hit = null;
    if (c.length === 1 && fp.c === 1) hit = c[0];                       // 唯一的同名格子
    else if (fp.field && c.length === fp.c && fp.c > 1) hit = c[fp.n];  // 同名的好几个（如几条教育经历都有“学校”）：个数没变才按顺序对
    if (!hit) return null;
    var el = S.map[hit.id];
    if (!el || !el.isConnected) return null;
    el.setAttribute(ATTR, id);
    S.map[id] = el;
    S.moved.push({id: id, lab: short(fp.key.split('\u0001')[0], 30), at: Date.now()});
    if (S.moved.length > 50) S.moved.shift();
    return el;
  }
  // Python 端告诉脚本：编号要从 n 往后排（整页刷新后脚本状态清零，不能让新页面的 [10] 撞上模型看到的旧 [10]）；
  // els 是模型看到的那份页面结构，用来在新页面上按特征重新找格子。
  function seed(n, els) {
    n = +n || 0;
    if (S.n < n) {
      allDocs().forEach(function (d) {
        Array.prototype.forEach.call(d.doc.querySelectorAll('[' + ATTR + ']'), function (x) { if (+x.getAttribute(ATTR) <= n) x.removeAttribute(ATTR); });
      });
      S.map = {};
      S.n = n;
    }
    if (els && els.length) recordFp(els);
    return {doc: S.doc, n: S.n};
  }
  function moved(since) { return S.moved.filter(function (m) { return m.at > (since || 0); }); }
  // 同源 iframe 也读（跨域的读不到，会在 frames 里标出来）
  function allDocs() {
    var out = [{doc: document, ox: 0, oy: 0, frame: null}];
    function walk(doc, ox, oy, depth) {
      if (depth > 3) return;
      var fs = doc.querySelectorAll('iframe,frame');
      for (var i = 0; i < fs.length; i++) {
        var f = fs[i], d = null;
        try { d = f.contentDocument; } catch (e) { d = null; }
        var r = f.getBoundingClientRect();
        if (d && d.documentElement) {
          var x = ox + r.left + (f.clientLeft || 0), y = oy + r.top + (f.clientTop || 0);
          out.push({doc: d, ox: x, oy: y, frame: f});
          walk(d, x, y, depth + 1);
        }
      }
    }
    try { walk(document, 0, 0, 0); } catch (e) {}
    return out;
  }
  function offsetOf(el) {
    var doc = el.ownerDocument, docs = allDocs();
    for (var i = 0; i < docs.length; i++) if (docs[i].doc === doc) return docs[i];
    return docs[0];
  }
  function rectOf(el) {
    var r = el.getBoundingClientRect(), o = offsetOf(el);
    return {x: Math.round(r.left + o.ox), y: Math.round(r.top + o.oy), w: Math.round(r.width), h: Math.round(r.height)};
  }
  function styleOf(el) { try { return el.ownerDocument.defaultView.getComputedStyle(el); } catch (e) { return null; } }
  function visible(el) {
    if (!el || !el.getClientRects || !el.getClientRects().length) return false;
    var cs = styleOf(el);
    if (!cs || cs.visibility === 'hidden' || cs.display === 'none') return false;
    var r = el.getBoundingClientRect();
    if (r.width < 2 && r.height < 2) return false;
    if (parseFloat(cs.opacity) < 0.05) return false;
    return true;
  }
  function inView(rc) { return rc.y + rc.h > 0 && rc.y < innerHeight && rc.x + rc.w > 0 && rc.x < innerWidth; }
  function text(el) {
    if (!el) return '';
    var t = el.innerText;
    if (t == null || (t === '' && el.textContent)) t = el.textContent;
    return norm(t);
  }
  function ownText(el) { // 去掉其中表单控件后的文字
    var t = '';
    for (var c = el.firstChild; c; c = c.nextSibling) {
      if (c.nodeType === 3) t += c.nodeValue;
      else if (c.nodeType === 1 && !/^(INPUT|SELECT|TEXTAREA|BUTTON|SCRIPT|STYLE)$/.test(c.tagName) && !c.querySelector('input,select,textarea')) t += ' ' + (c.innerText || c.textContent || '');
    }
    return norm(t);
  }
  function closest(el, sel, levels) {
    var n = 0;
    while (el && el.nodeType === 1 && n <= (levels || 99)) {
      if (el.matches && el.matches(sel)) return el;
      el = el.parentElement; n++;
    }
    return null;
  }
  function q(root, sel) { try { return root.querySelector(sel); } catch (e) { return null; } }
  function qa(root, sel) { try { return Array.prototype.slice.call(root.querySelectorAll(sel)); } catch (e) { return []; } }
  function attr(el, a) { return el && el.getAttribute ? (el.getAttribute(a) || '') : ''; }
  function iconHint(el) {
    var c = cls(el) + ' ' + qa(el, 'i,svg,span').slice(0, 3).map(cls).join(' ');
    if (/radio|checkbox|unchecked/i.test(c)) return ''; // 选项前的圆圈 / 方框，不是“确定”按钮（北森 area-icon-RadioUnchecked）
    var nv = /(prev|next)-(year|month|decade)/i.exec(c);
    if (nv) return (/prev/i.test(nv[1]) ? '上一' : '下一') + {year: '年', month: '月', decade: '十年'}[nv[2].toLowerCase()];
    var m = /(search|plus|add|delete|remove|close|edit|calendar|date|arrow|upload|check|minus|more|setting)/i.exec(c);
    var map = {search: '搜索', plus: '添加', add: '添加', 'delete': '删除', remove: '删除', close: '关闭', edit: '编辑', calendar: '日历', date: '日历',
      arrow: '展开', upload: '上传', check: '确定', minus: '减少', more: '更多', setting: '设置'};
    return m ? map[m[1].toLowerCase()] : '';
  }

  // ------------------------------------------------------------------ 控件识别
  var WRAP = [
    ['.el-select', 'select', 'el-select'], ['.el-cascader', 'cascader', 'el-cascader'], ['.el-date-editor', 'date', 'el-date'],
    ['.el-autocomplete', 'text', 'el-autocomplete'], ['.el-input-number', 'number', 'el-input-number'],
    ['.ant-select', 'select', 'ant-select'], ['.ant-cascader-picker', 'cascader', 'ant-cascader'], ['.ant-calendar-picker', 'date', 'ant-date'],
    ['.ant-picker', 'date', 'ant-date'], ['.ivu-select', 'select', 'ivu-select'], ['.ivu-date-picker', 'date', 'ivu-date'], ['.ivu-cascader', 'cascader', 'ivu-cascader'],
    ['.layui-form-select', 'select', 'layui-select'], ['.arco-select', 'select', 'arco-select'], ['.arco-picker', 'date', 'arco-date'],
    ['.t-select', 'select', 't-select'], ['.t-date-picker', 'date', 't-date'], ['.n-base-selection', 'select', 'n-select'], ['.n-date-picker', 'date', 'n-date'],
    ['.semi-select', 'select', 'semi-select'], ['.semi-datepicker', 'date', 'semi-date'], ['.van-field', 'text', 'van-field'],
    ['.phoenix-select', 'select', 'phoenix-select'], // 北森（zhiye.com / italent）的下拉、日期、地区、民族都用同一个外壳，点开才知道是哪种
    ['.v-select', 'select', 'vue-select'], ['.select2-container', 'select', 'select2'], ['.chosen-container', 'select', 'chosen'], ['.bootstrap-select', 'select', 'bootstrap-select']
  ];
  var WRAP_SEL = WRAP.map(function (w) { return w[0]; }).join(',');

  function dateVariant(root, w) {
    var c = cls(root);
    var m = /el-date-editor--(\w+)/.exec(c);
    if (w === 'el-date' && m) return m[1];
    if (/range/i.test(c) || qa(root, 'input').length > 1) return 'daterange';
    if (/month/i.test(c)) return 'month';
    if (/year/i.test(c)) return 'year';
    var ph = attr(q(root, 'input'), 'placeholder');
    if (/月份|年月/.test(ph)) return 'month';
    if (/年份/.test(ph)) return 'year';
    return 'date';
  }

  // 没登记过的组件库：输入框外面一两层的类名像 select / picker / dropdown，或占位文字是“请选择”，就当成“点开再选”的控件
  var PH_RE = /^(请(选择|输入|填写)|please (select|choose|enter)|(搜索|选择|select|search)(\s|\.|…|$))/i;
  var PICKY_RE = /(^|[-_\s])(select|selector|picker|datepicker|dropdown|combobox|cascader|calendar)([-_\s]|$)|[a-z](Select|Selector|Picker|Dropdown|Cascader|Calendar)(?![a-z])/;
  function guessPicker(el) {
    var ph = attr(el, 'placeholder'), p = el.parentElement, best = null, hit = /^请选择|^please (select|choose)/i.test(ph), sig = ph;
    for (var i = 0; i < 4 && p; i++, p = p.parentElement) {
      if (qa(p, 'input:not([type=hidden]),textarea,select').length > 1) break;
      var c = cls(p);
      if (/upload|search|form-item|formItem|field-item/i.test(c)) break;
      if (text(p).length > 60) break;
      if (PICKY_RE.test(c)) { hit = true; best = p; sig += ' ' + c; }
      else if (hit && !best) best = p;
    }
    if (!hit || /^请输入/.test(ph)) return null;
    var isDate = /date|calendar|日期|年月/i.test(sig);
    return {k: isDate ? 'date' : 'select', w: isDate ? 'guess-date' : 'guess-select', root: best || el, input: el, click: el};
  }

  // 一个控件的描述：{k 种类, w 控件库签名, root 外层, input 可以打字的那个元素, click 点哪里能打开}
  function widget(el) {
    var tag = el.tagName;
    if (el.hasAttribute('data-td-box')) return {k: 'select', w: 'guess-box', root: el, input: null, click: el, noType: true};
    var root = closest(el, WRAP_SEL, 6);
    if (root) {
      for (var i = 0; i < WRAP.length; i++) {
        if (root.matches(WRAP[i][0])) {
          var k = WRAP[i][1], w = WRAP[i][2];
          var input = q(root, 'input:not([type=hidden]),textarea') || el;
          if (k === 'date') {
            var v = dateVariant(root, w);
            w = w + ':' + v;
            if (/range/.test(v)) k = 'daterange';
          }
          if (k === 'select' && (q(root, '.el-select__tags,.ant-select-selection--multiple,.ant-select-multiple,.ivu-select-multiple') || attr(root, 'aria-multiselectable') === 'true')) k = 'multiselect';
          var click = input;
          if (w === 'ant-select') click = q(root, '.ant-select-selection,.ant-select-selector') || root;
          if (w === 'ivu-select') click = q(root, '.ivu-select-selection') || root;
          if (w === 'phoenix-select' && has(root, /phoenix-select--multi/)) k = 'multiselect';
          if (w === 'phoenix-select' || w === 'n-select' || w === 'semi-select' || w === 'select2' || w === 'chosen' || w === 'bootstrap-select' || w === 'vue-select') click = root;
          if (!visible(click)) click = root;
          return {k: k, w: w, root: root, input: input.tagName === 'INPUT' || input.tagName === 'TEXTAREA' ? input : null, click: click,
            noType: w === 'phoenix-select' && !!q(root, '.phoenix-select__input--unText')};
        }
      }
    }
    if (tag === 'SELECT') {
      // layui 等会把原生 select 藏起来，旁边放一个假的；那个假的会被上面的 WRAP 认出来
      return {k: el.multiple ? 'multiselect' : 'select', w: 'native-select', root: el, input: null, click: el};
    }
    if (tag === 'TEXTAREA') return {k: 'textarea', w: 'textarea', root: el, input: el, click: el};
    if (el.isContentEditable && tag !== 'INPUT') return {k: 'richtext', w: 'contenteditable', root: el, input: el, click: el};
    if (tag === 'INPUT') {
      var t = (el.type || 'text').toLowerCase();
      if (t === 'file') return {k: 'upload', w: 'native-file', root: closest(el.parentElement, '.el-upload,.ant-upload,.ivu-upload,.layui-upload,[class*=upload]', 4) || el, input: el, click: el};
      if (t === 'date') return {k: 'date', w: 'native-date', root: el, input: el, click: el};
      if (t === 'month') return {k: 'date', w: 'native-month', root: el, input: el, click: el};
      if (t === 'datetime-local') return {k: 'date', w: 'native-datetime', root: el, input: el, click: el};
      if (t === 'time') return {k: 'time', w: 'native-time', root: el, input: el, click: el};
      if (t === 'number') return {k: 'number', w: 'native-number', root: el, input: el, click: el};
      if (attr(el, 'role') === 'combobox' || attr(el, 'aria-haspopup') === 'listbox') return {k: 'select', w: 'aria-combobox', root: el, input: el, click: el};
      if (el.readOnly) {
        var box = el.parentElement || el;
        var near = cls(box) + ' ' + qa(box, 'i,span,svg').slice(0, 6).map(cls).join(' ');
        if (/arrow|caret|select|down/i.test(near) && !/search/i.test(near)) return {k: 'select', w: 'readonly-select', root: el, input: el, click: el};
        if (/date|calendar|time/i.test(near + ' ' + attr(el, 'placeholder'))) return {k: 'date', w: 'readonly-date', root: el, input: el, click: el};
        return {k: 'picker', w: 'readonly-input', root: el, input: el, click: el};
      }
      return guessPicker(el) || {k: 'text', w: 'input', root: el, input: el, click: el};
    }
    return null;
  }

  // ------------------------------------------------------------------ 标签、必填、报错
  var ITEM_SEL = '.el-form-item,.ant-form-item,.ant-row.ant-form-item,.ivu-form-item,.layui-form-item,.form-group,.form-item,.van-cell,.arco-form-item,.t-form__item,.n-form-item,.semi-form-field,[class*=form-item],[class*=formItem],[class*=FormItem],[class*=field-item]';
  var LABEL_SEL = '.el-form-item__label,.ant-form-item-label,.ivu-form-item-label,.layui-form-label,.van-field__label,.arco-form-item-label,.t-form__label,.n-form-item-label,.semi-form-field-label,label,[class*=label],[class*=Label]';
  var ERR_SEL = '.el-form-item__error,.ant-form-explain,.ant-form-item-explain,.ivu-form-item-error-tip,.van-field__error-message,.arco-form-message,.t-input__extra,.n-form-item-feedback,.semi-form-field-error-message,.invalid-feedback,[class*=error-tip],[class*=error-msg],[class*=errorMsg],[class*=err-msg]';

  function cleanLabel(s) { return short(String(s || '').replace(/[*＊]/g, '').replace(/[:：]\s*$/, '').replace(/^\s*[:：]/, ''), 40); }
  function cssStar(el) {
    try {
      var a = el.ownerDocument.defaultView.getComputedStyle(el, '::before').content || '';
      var b = el.ownerDocument.defaultView.getComputedStyle(el, '::after').content || '';
      return /\*/.test(a + b);
    } catch (e) { return false; }
  }
  // 按位置找标签：控件正上方或同一行左边、离得最近的短文字
  function nearLabel(root) {
    var r = root.getBoundingClientRect(), p = root.parentElement, best = '', bd = 1e9;
    for (var i = 0; i < 6 && p; i++, p = p.parentElement) {
      qa(p, 'label,span,div,p,dt,th,td,b,strong').forEach(function (e) {
        if (root.contains(e) || e.contains(root) || ours(e)) return;
        var t = directText(e);
        if (!t || t.length > 24 || PH_RE.test(t) || !/[一-鿿A-Za-z]/.test(t) || e.closest('button,a,' + WRAP_SEL) || !visible(e)) return;
        var b = e.getBoundingClientRect(), d;
        if (b.bottom <= r.top + 4 && r.top - b.bottom < 30 && Math.abs(b.left - r.left) < 24) d = r.top - b.bottom;
        else if (b.right <= r.left + 4 && r.left - b.right < 60 && b.top < r.bottom && b.bottom > r.top) d = 20 + r.left - b.right;
        else return;
        if (d < bd) { bd = d; best = t; }
      });
      if (best) return best;
      if (p.querySelectorAll('input,select,textarea').length > 6) break;
    }
    return '';
  }
  function labelInfo(w, el) {
    var root = w.root, lab = '', req = false, err = '', item = null, labEl = null;
    var ctrl = w.input || root;
    function bad(t) { return !t || PH_RE.test(t); } // 占位文字不是标签
    if (attr(root, 'aria-label')) lab = attr(root, 'aria-label');
    else if (attr(ctrl, 'aria-label')) lab = attr(ctrl, 'aria-label');
    var lb = attr(ctrl, 'aria-labelledby');
    if (!lab && lb) { var le = el.ownerDocument.getElementById(lb.split(' ')[0]); if (le) lab = text(le); }
    if (!lab && ctrl.id) {
      try { var lf = el.ownerDocument.querySelector('label[for="' + CSS.escape(ctrl.id) + '"]'); if (lf && !lf.contains(ctrl)) { lab = ownText(lf) || text(lf); labEl = lf; } } catch (e) {}
    }
    // 往上找“表单项”容器：类名像 form-item 的祖先里，第一个内部有标签文字（且标签不包住控件本身）的那个。
    // （[class*=form-item] 也会匹配 ant-form-item-children 这类内层容器，所以要看里面有没有标签）
    var anc = root.parentElement, hops = 0, firstItem = null;
    while (anc && hops < 8 && !item) {
      if (anc.matches && anc.matches(ITEM_SEL)) {
        if (!firstItem) firstItem = anc;
        var cands = qa(anc, LABEL_SEL);
        for (var i = 0; i < cands.length; i++) {
          var c = cands[i];
          if (c.contains(root) || root.contains(c) || ours(c)) continue;
          if (c.closest(WRAP_SEL) && !c.closest(WRAP_SEL).contains(anc)) continue;
          var t = ownText(c) || text(c);
          if (!bad(t) && t.length <= 40) { item = anc; if (!lab) { lab = t; labEl = c; } break; }
        }
      }
      anc = anc.parentElement; hops++;
    }
    if (!item) item = firstItem;
    if (item) {
      if (has(item, /is-required|required/) || q(item, '.ant-form-item-required,.ivu-form-item-required,[class*=required]')) req = true;
      var errs = qa(item, ERR_SEL).filter(visible);
      if (errs.length) err = text(errs[0]);
    }
    if (!lab && root.contains(ctrl) && root !== ctrl) { // 容器里、第一个选项 / 输入框前面的短文字（如 <div>性别：<label>男</label>…</div>）
      var pre = '';
      for (var c0 = root.firstChild; c0; c0 = c0.nextSibling) {
        if (c0.nodeType === 1 && (c0 === ctrl || c0.contains(ctrl) || c0.querySelector('input,select,textarea'))) break;
        pre += ' ' + (c0.nodeType === 3 ? c0.nodeValue : (c0.nodeType === 1 ? (c0.innerText || c0.textContent || '') : ''));
      }
      pre = norm(pre);
      if (!bad(pre) && pre.length <= 30) lab = pre;
    }
    if (!lab) { // 表格布局：同一行前一个格子
      var td = closest(root, 'td,th', 3);
      if (td) {
        var prev = td.previousElementSibling;
        while (prev && !text(prev)) prev = prev.previousElementSibling;
        if (prev && text(prev).length <= 30) { lab = text(prev); labEl = prev; }
      }
    }
    if (!lab) { // 前面的兄弟节点里的短文字
      var p = root, hops = 0;
      while (p && hops < 8 && !lab) {
        var s = p.previousSibling, steps = 0;
        while (s && steps < 4 && !lab) {
          var t2 = s.nodeType === 3 ? norm(s.nodeValue) : (s.nodeType === 1 && !s.querySelector('input,select,textarea') ? text(s) : '');
          if (!bad(t2) && t2.length <= 30) { lab = t2; labEl = s.nodeType === 1 ? s : null; }
          s = s.previousSibling; steps++;
        }
        p = p.parentElement; hops++;
        // 再往外就包进别的格子了：停（前两层宽松一点，放过“开始—结束”这种并排的框）
        if (p && p.querySelectorAll('input,select,textarea').length > (hops < 3 ? 3 : Math.max(1, root.querySelectorAll('input,select,textarea').length))) break;
      }
    }
    if (!lab && w.k !== 'checkbox') lab = nearLabel(root);
    if (!lab && w.k === 'checkbox') lab = text(closest(root, 'label', 3) || root);
    if (labEl && (/[*＊]/.test(text(labEl)) || cssStar(labEl))) req = true;
    if (!req && labEl && labEl.previousElementSibling && /^[*＊]$/.test(text(labEl.previousElementSibling))) req = true;
    if (!req && (ctrl.required || attr(ctrl, 'aria-required') === 'true')) req = true;
    if (!lab) lab = (w.k === 'text' || w.k === 'textarea' || !bad(attr(ctrl, 'placeholder')) ? attr(ctrl, 'placeholder') : '') || attr(ctrl, 'title') || attr(ctrl, 'name') || '';
    if (!err) { // 控件后面紧跟的红字
      var nx = root.nextElementSibling;
      if (nx && visible(nx) && /error|err|danger|invalid/i.test(cls(nx)) && text(nx).length < 60) err = text(nx);
    }
    return {lab: cleanLabel(lab), req: req, err: short(err, 60), item: item};
  }

  // ------------------------------------------------------------------ 当前值
  function selText(root, sels) {
    for (var i = 0; i < sels.length; i++) {
      var e = q(root, sels[i]);
      if (e && visible(e)) return norm(attr(e, 'title') || text(e));
    }
    return '';
  }
  function valueOf(w) {
    var r = w.root, inp = w.input;
    switch (w.w.split(':')[0]) {
      case 'native-select':
        if (r.multiple) return Array.prototype.filter.call(r.options, function (o) { return o.selected; }).map(function (o) { return norm(o.text); }).join('、');
        var o = r.options[r.selectedIndex];
        if (!o) return '';
        if ((o.value === '' || /^请选择|^--|^选择/.test(norm(o.text))) && r.selectedIndex === 0) return '';
        return norm(o.text);
      case 'el-select':
        var tags = qa(r, '.el-select__tags .el-tag,.el-select__tags-text');
        if (tags.length) return tags.map(text).filter(Boolean).join('、');
        return norm(inp ? inp.value : '');
      case 'ant-select':
        var multi = qa(r, '.ant-select-selection__choice__content,.ant-select-selection-item-content');
        if (multi.length) return multi.map(text).join('、');
        return selText(r, ['.ant-select-selection-selected-value', '.ant-select-selection-item']);
      case 'ivu-select':
        return selText(r, ['.ivu-select-selected-value']) || qa(r, '.ivu-tag-text').map(text).join('、');
      case 'n-select': return selText(r, ['.n-base-selection-label__render-label', '.n-base-selection-input__content']);
      case 'semi-select': return selText(r, ['.semi-select-selection-text']);
      case 'select2': return selText(r, ['.select2-selection__rendered', '.select2-chosen']);
      case 'chosen': return selText(r, ['.chosen-single span']);
      case 'bootstrap-select': return selText(r, ['.filter-option-inner-inner', '.filter-option']);
      case 'phoenix-select':
        var ptags = qa(r, '.phoenix-select__content li:not(.phoenix-select__inputWrapper)').map(text).filter(Boolean);
        if (ptags.length) return ptags.join('、');
        var pv = selText(r, ['.phoenix-select__tipEle']) || norm(inp ? inp.value : '');
        if (!pv) { var pe = q(r, '[class*=placeHolder]'); pv = pe && !PH_RE.test(text(pe)) && has(r, /disabled/) ? text(pe) : ''; }
        return pv;
      case 'guess-box': var bt = text(r); return PH_RE.test(bt) ? '' : bt;
      case 'guess-select': case 'guess-date':
        if (inp && inp.value) return norm(inp.value);
        var gt = text(r); return PH_RE.test(gt) || gt.length > 60 ? '' : gt;
      case 'vue-select': return selText(r, ['.vs__selected']);
      case 'el-date': case 'ant-date': case 'ivu-date': case 'arco-date': case 't-date': case 'n-date': case 'semi-date':
        var ins = qa(r, 'input').filter(function (x) { return x.type !== 'hidden'; });
        if (ins.length > 1) { var a = ins.map(function (x) { return norm(x.value); }); return a.some(Boolean) ? a.join(' 至 ') : ''; }
        return norm(ins.length ? ins[0].value : '');
      case 'el-cascader':
        var ct = qa(r, '.el-cascader__tags .el-tag');
        if (ct.length) return ct.map(text).join('、');
        return norm(inp ? inp.value : '') || selText(r, ['.el-cascader__label']);
      case 'ant-cascader': return selText(r, ['.ant-cascader-picker-label']) || norm(inp ? inp.value : '');
      case 'contenteditable': return short(text(r), 300);
      default:
        return inp ? String(inp.value == null ? '' : inp.value) : '';
    }
  }

  // ------------------------------------------------------------------ 单选 / 多选组
  function groupOf(input) {
    var g = closest(input, '.el-radio-group,.el-checkbox-group,.ant-radio-group,.ant-checkbox-group,.ivu-radio-group,.ivu-checkbox-group,[role=radiogroup],[role=group]', 6);
    if (g) return g;
    if (input.name) {
      var same = qa(input.form || input.ownerDocument, 'input[name="' + input.name.replace(/"/g, '\\"') + '"]');
      if (same.length > 1) {
        var p = input.parentElement;
        while (p && !same.every(function (x) { return p.contains(x); })) p = p.parentElement;
        return p;
      }
    }
    return null;
  }
  // 没有原生 <input> 的单选：同一个父元素下两个以上类名带 radio、有文字的兄弟（北森 phoenix-radio 等）
  var CRADIO = '[role=radio],[class*=radio],[class*=Radio]';
  function customRadios(g) {
    var out = [];
    qa(g, CRADIO).forEach(function (e) {
      if (e.tagName === 'INPUT' || q(e, 'input') || !visible(e) || out.some(function (o) { return o.contains(e); })) return;
      var t = text(e);
      if (t && t.length <= 30 && !qa(e, CRADIO).some(function (x) { return text(x) && qa(e, CRADIO).filter(function (y) { return text(y) && !x.contains(y) && !y.contains(x); }).length; })) out.push(e);
    });
    return out;
  }
  function customOn(e) {
    if (attr(e, 'aria-checked') === 'true') return true;
    return [e].concat(qa(e, '*')).some(function (x) { return /(^|[-_\s])(is-)?(checked|selected)(?=[-_\s]|$)|(Checked|Selected)\b/.test(cls(x).replace(/un-?checked/gi, '')); });
  }
  function choiceLabel(input) {
    var lab = closest(input, 'label', 4);
    var t = lab ? text(lab) : '';
    if (!t && input.id) { var lf = q(input.ownerDocument, 'label[for="' + input.id + '"]'); if (lf) t = text(lf); }
    if (!t) t = norm(input.value);
    return {text: short(t, 40), el: lab || input};
  }
  function isChecked(input, lab) {
    if (input.checked) return true;
    var w = closest(input, '.el-radio,.el-checkbox,.ant-radio-wrapper,.ant-checkbox-wrapper,.ivu-radio-wrapper,.ivu-checkbox-wrapper', 4) || lab;
    return !!(w && has(w, /is-checked|-checked\b|checked/));
  }

  // ------------------------------------------------------------------ 弹窗、下拉、提示消息
  var DIALOG_SEL = '.el-dialog__wrapper,.el-message-box__wrapper,.el-drawer__wrapper,.ant-modal-wrap,.ant-drawer-open,.ivu-modal-wrap,.layui-layer:not(.layui-layer-msg):not(.layui-layer-tips),[role=dialog],[aria-modal=true],.modal.show,.modal.in,.van-dialog,.van-popup--center,.arco-modal-wrapper,.t-dialog__ctx,.n-modal,.semi-modal-wrap';
  var POPUP_SEL = '.common-unmodeled-layer[class*=placement],[class*=-placement-bottom]:not([class*=tooltip]),[class*=-placement-top]:not([class*=tooltip]),.el-select-dropdown,.el-picker-panel,.el-cascader__dropdown,.el-cascader-panel,.el-autocomplete-suggestion,.el-dropdown-menu,.ant-select-dropdown,.ant-calendar-picker-container,.ant-picker-dropdown,.ant-cascader-menus,.ivu-select-dropdown,.layui-form-selected dl,[role=listbox],.dropdown-menu.show,.vs__dropdown-menu,.arco-select-popup,.arco-picker-container,.t-select__dropdown,.t-popup,.n-base-select-menu,.semi-select-option-list,.semi-datepicker,.select2-dropdown,.chosen-drop,.van-picker';
  var OPTION_SEL = '.el-select-dropdown__item,.el-cascader-node,.el-autocomplete-suggestion li,.el-dropdown-menu__item,.ant-select-dropdown-menu-item,.ant-select-item-option,.ant-cascader-menu-item,.ivu-select-item,.layui-form-selected dd,[role=option],.dropdown-item,.vs__dropdown-option,.arco-select-option,.t-select-option,.n-base-select-option,.semi-select-option,.select2-results__option,.chosen-results li,.van-picker-column__item,li';
  var MSG_SEL = '.el-message,.el-notification,.el-message-box,.ant-message-notice,.ant-notification-notice,.ivu-message-notice,.ivu-notice-notice,.layui-layer-msg,.layui-layer-tips,[role=alert],.toast,.van-toast,.arco-message,.t-message,.n-message,.semi-toast';
  var DANGER_RE = /(提交|投递|确认申请|申请职位|立即申请|确认投递|报名|确认报名|发送|获取验证码|发送验证码|退出登录|注销|submit|apply now|\bapply\b)/i;

  function dialogs() {
    var out = [];
    allDocs().forEach(function (d) {
      qa(d.doc, DIALOG_SEL).forEach(function (el) {
        if (ours(el) || !visible(el)) return;
        if (out.some(function (o) { return o.el.contains(el) || el.contains(o.el); })) return;
        var body = q(el, '.el-dialog,.el-message-box,.ant-modal,.ivu-modal,.el-drawer') || el;
        if (!visible(body)) return;
        var title = q(el, '.el-dialog__title,.el-message-box__title,.ant-modal-title,.ivu-modal-header-inner,.layui-layer-title,.modal-title,.el-drawer__header,.van-dialog__header,[class*=title]');
        out.push({el: el, title: short(title ? text(title) : '', 40), z: +(styleOf(el) || {}).zIndex || 0});
      });
    });
    out.sort(function (a, b) { return a.z - b.z; });
    return out;
  }
  function popupKind(p) {
    var c = cls(p);
    if (q(p, '[class*=calendar-header],[class*=calendar-table],[class*=month-panel],[class*=year-panel],[class*=calendar] table')) return 'date';
    if (confirmBtn(p) && panelRows(p).length) return 'confirm';
    if (/picker-panel|calendar|picker-dropdown|datepicker|date-picker|arco-picker/.test(c) || q(p, '.el-date-table,.el-month-table,.el-year-table,.ant-calendar-table,.ant-calendar-month-panel,.ant-calendar-year-panel,.ant-picker-content')) return 'date';
    if (/cascader/.test(c)) return 'cascader';
    return 'select';
  }
  function popups() {
    var out = [];
    allDocs().forEach(function (d) {
      qa(d.doc, POPUP_SEL).forEach(function (p) {
        if (ours(p) || !visible(p)) return;
        if (out.some(function (o) { return o.el.contains(p) || p.contains(o.el); })) return;
        var rc = rectOf(p);
        if (rc.h < 8) return;
        out.push({el: p, kind: popupKind(p)});
      });
    });
    var op = S.opened; // 刚点开控件后新冒出来的浮层（不认识的组件库靠这个）
    if (op && op.isConnected && visible(op) && !out.some(function (o) { return o.el.contains(op) || op.contains(o.el); }) && !dialogs().some(function (d) { return d.el === op || op.contains(d.el); })) out.push({el: op, kind: popupKind(op)});
    genericPanels().forEach(function (p) {
      if (!out.some(function (o) { return o.el.contains(p) || p.contains(o.el); })) out.push({el: p, kind: 'select', generic: true});
    });
    return out;
  }
  // 认不出组件库的“浮起来的选项列表”：绝对 / 固定定位、有层级、里面是 2 个以上短文字的选项、没有输入框和按钮、不是整行横条
  function floats() {
    var out = [];
    qa(document.body, 'div,ul,section,dl,table,form').forEach(function (e) {
      var cs = styleOf(e);
      if (!cs || (cs.position !== 'absolute' && cs.position !== 'fixed') || ours(e) || !visible(e)) return;
      var r = e.getBoundingClientRect();
      if (r.height < 24 || r.width < 60 || /tooltip|toast|message|mask|backdrop|notif/i.test(cls(e))) return;
      out.push(e);
    });
    return out;
  }
  function armOpen() { S.opened = null; S.before = floats(); S.dlgBefore = dialogs().map(function (d) { return d.el; }); return true; }
  function opened() { // 点开以后：有没有弹层、是哪一种、里面有几个选项
    var ps = popups();
    if (!ps.length && S.before) {
      var fresh = floats().filter(function (e) {
        return S.before.indexOf(e) < 0 && !q(e, 'iframe') && qa(e, 'input,textarea').length <= 6 && (text(e) || q(e, 'input')) && !dialogs().some(function (d) { return d.el.contains(e) && !d.el.contains(S.trigger || e); });
      });
      fresh = fresh.filter(function (e) { return !fresh.some(function (x) { return x !== e && x.contains(e); }); });
      fresh.sort(function (a, b) { return b.offsetWidth * b.offsetHeight - a.offsetWidth * a.offsetHeight; });
      if (fresh[0]) { S.opened = fresh[0]; ps = popups(); }
    }
    if (!ps.length) {
      // 点开的是一个新弹窗（智联的“请选择行政区”就是 el-dialog，不是下拉浮层）
      var nd = S.dlgBefore ? dialogs().filter(function (d) { return S.dlgBefore.indexOf(d.el) < 0 && !d.el.contains(S.trigger || null); }) : [];
      if (nd.length) {
        var top = nd[nd.length - 1];
        return {kind: 'dialog', title: top.title, n: dialogChoices().items.length, search: !!qa(top.el, 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([readonly])').filter(visible).length, text: short(text(top.el), 60)};
      }
      return null;
    }
    var p = ps[ps.length - 1];
    var n = p.kind === 'date' ? datePanelOf(p.el).cells.length : p.kind === 'confirm' ? panelRows(p.el).length : optionItems(p.el).length;
    return {kind: p.kind, n: n, search: !!qa(p.el, 'input:not([type=hidden]):not([type=checkbox]):not([type=radio])').filter(visible).length, text: short(text(p.el), 60)};
  }
  function center(e) { var r = rectOf(e); return {x: Math.round(r.x + r.w / 2), y: Math.round(r.y + r.h / 2)}; }
  function btnIn(p, re) {
    return qa(p, 'button,a,[role=button],[class*=button],[class*=btn],[class*=footer] span,[class*=footer] div').filter(function (b) { return visible(b) && re.test(text(b)); }).sort(function (a, b) { return a.contains(b) ? 1 : b.contains(a) ? -1 : 0; })[0] || null;
  }
  function confirmBtn(p) { return btnIn(p, /^(确\s*定|确\s*认|完\s*成|OK)$/i); }
  // “先点圆圈、再点确定”的选择面板（北森的民族、地区、学校……）里的一行行选项
  function panelRows(p) {
    var out = [];
    qa(p, 'svg[class*=adio],svg[class*=heckbox],[class*=icon-container],[class*=radio],[class*=Radio],[class*=checkbox],[class*=Checkbox],input[type=radio],input[type=checkbox]').forEach(function (m) {
      if (!visible(m) && m.tagName !== 'INPUT') return;
      if (out.some(function (o) { return o.row.contains(m); })) return;
      var row = m, t = text(m);
      for (var i = 0; i < 3 && !t && row.parentElement && row.parentElement !== p; i++) { row = row.parentElement; t = text(row); }
      if (!t || t.length > 80 || !visible(row)) return;
      var labEl = qa(row, '[class*=text-label],[class*=label],span,div').filter(function (e) { return visible(e) && !e.contains(m) && text(e); })[0] || row;
      var lt = text(labEl);
      out.push({row: row, mark: visible(m) ? m : labEl, lab: labEl, t: short(lt, 60), full: short(t, 80)});
    });
    return out;
  }
  function confirmPanel() {
    var ps = popups().filter(function (p) { return p.kind === 'confirm'; });
    if (!ps.length) return null;
    var p = ps[ps.length - 1].el, inp = qa(p, 'input:not([type=hidden]):not([type=checkbox]):not([type=radio])').filter(visible)[0];
    var ok = confirmBtn(p), no = btnIn(p, /^(取\s*消|关\s*闭)$/);
    return {rows: panelRows(p).slice(0, 300).map(function (r, i) { return {i: i, t: r.t, full: r.full}; }),
      search: inp ? {id: idOf(inp), x: center(inp).x, y: center(inp).y, v: inp.value} : null, ok: ok ? center(ok) : null, cancel: no ? center(no) : null};
  }
  function confirmRow(i, what) { // 第 i 行的点击位置：mark 点圆圈、lab 点文字（进下一级）
    var ps = popups().filter(function (p) { return p.kind === 'confirm'; });
    var r = ps.length ? panelRows(ps[ps.length - 1].el)[i] : null;
    if (!r) return null;
    var e = what === 'lab' ? r.lab : r.mark;
    try { e.scrollIntoView({block: 'nearest'}); } catch (x) {}
    var c = center(e);
    return {id: idOf(e), t: r.t, x: c.x, y: c.y};
  }
  function popupOk() { var ps = popups(); var b = ps.length ? confirmBtn(ps[ps.length - 1].el) : null; return b ? center(b) : null; }
  function scrollPopup(toTop) { // 长列表 / 虚拟列表往下翻一屏；翻不动返回 false
    var ps = popups();
    if (!ps.length) return false;
    var p = ps[ps.length - 1].el;
    var s = [p].concat(qa(p, '*')).filter(function (e) { return e.scrollHeight > e.clientHeight + 8 && e.clientHeight > 30 && /auto|scroll/.test((styleOf(e) || {}).overflowY || ''); })[0];
    if (!s) return false;
    var a = s.scrollTop;
    s.scrollTop = toTop ? 0 : a + s.clientHeight * 0.8;
    return s.scrollTop !== a;
  }
  function blankPoint() { // 页面上一块点了不会有任何作用的空白处（用来收起下拉）
    var ds = dialogs(), pops = popups(), box = ds.length ? (q(ds[ds.length - 1].el, '.el-dialog,.ant-modal,.ivu-modal') || ds[ds.length - 1].el).getBoundingClientRect() : {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
    for (var y = box.top + 12; y < box.bottom - 12; y += 23) for (var x = box.left + 8; x < box.right - 8; x += 37) {
      var e = document.elementFromPoint(x, y);
      if (!e || ours(e) || pops.some(function (p) { return p.el.contains(e); })) continue;
      if (e.closest('button,a,input,textarea,select,label,svg,img,iframe,canvas,[role],[onclick],[contenteditable],' + WRAP_SEL)) continue;
      var cs = styleOf(e);
      if (!cs || cs.cursor === 'pointer' || directText(e)) continue;
      return {x: Math.round(x), y: Math.round(y)};
    }
    return null;
  }
  function leafItems(p) {
    var out = [];
    qa(p, '*').forEach(function (e) {
      var t = directText(e) || (e.children.length === 0 ? text(e) : '');
      if (!t || t.length > 40 || !visible(e) || e.closest('button,[class*=footer],[class*=header]')) return;
      var cs = styleOf(e);
      if (cs && cs.cursor === 'pointer' && !out.some(function (o) { return o.contains(e); })) out.push(e);
    });
    return out;
  }
  function genericPanels() {
    var out = [];
    qa(document, 'div,ul,ol,section').forEach(function (p) {
      if (out.length >= 3 || ours(p) || p.children.length < 2 || p.children.length > 300) return;
      var cs = styleOf(p);
      if (!cs || (cs.position !== 'absolute' && cs.position !== 'fixed') || cs.zIndex === 'auto' || +cs.zIndex < 1) return;
      if (!visible(p)) return;
      var rc = p.getBoundingClientRect();
      if (rc.height < 20 || rc.height > 700 || rc.width < 40 || rc.width > innerWidth * 0.7) return;
      if (p.querySelector('input:not([type=hidden]),textarea,select,button,.el-button,.ant-btn,iframe')) return;
      var kids = Array.prototype.filter.call(p.children, function (c) { return visible(c); });
      if (kids.length < 2) return;
      var shortKids = kids.filter(function (c) { var t = text(c); return t && t.length <= 30 && c.children.length <= 3; });
      if (shortKids.length < 2 || shortKids.length < kids.length * 0.8) return;
      if (out.some(function (o) { return o.contains(p) || p.contains(o); })) return;
      out.push(p);
    });
    return out;
  }
  function optionItems(p) {
    var items = [];
    var cand = qa(p, OPTION_SEL);
    if (!cand.filter(visible).length) { var kids = Array.prototype.slice.call(p.children); cand = kids.filter(function (k) { return visible(k) && text(k).length <= 40; }).length > 1 ? kids : leafItems(p); }
    cand.forEach(function (o) {
      if (o.tagName === 'LI' && (q(o, 'li') || closest(o.parentElement, OPTION_SEL.replace(',li', ''), 2))) return;
      if (!visible(o) || items.some(function (x) { return x.el.contains(o); })) return;
      var t = text(o);
      if (!t || t.length > 60) return;
      items.push({el: o, text: t, dis: has(o, /disabled/) || attr(o, 'aria-disabled') === 'true',
        sel: has(o, /selected|active|is-checked|-checked\b/) || attr(o, 'aria-selected') === 'true'});
    });
    return items;
  }
  function watchMessages() {
    if (S.obs) return;
    try {
      S.obs = new MutationObserver(function (list) {
        for (var i = 0; i < list.length; i++) {
          var added = list[i].addedNodes;
          for (var j = 0; j < added.length; j++) {
            var n = added[j];
            if (n.nodeType !== 1 || ours(n)) continue;
            var hits = n.matches && n.matches(MSG_SEL) ? [n] : qa(n, MSG_SEL);
            hits.slice(0, 3).forEach(function (h) {
              setTimeout(function () {
                var t = short(text(h), 120);
                if (t && !S.msgs.some(function (m) { return m.t === t && Date.now() - m.ts < 1500; })) {
                  S.msgs.push({t: t, ts: Date.now(), kind: /error|danger|warn|fail/i.test(cls(h) + ' ' + cls(h.firstElementChild)) ? 'error' : /success/.test(cls(h)) ? 'ok' : ''});
                  if (S.msgs.length > 30) S.msgs.shift();
                }
              }, 60);
            });
          }
        }
      });
      S.obs.observe(document.documentElement, {childList: true, subtree: true});
    } catch (e) {}
  }

  // ------------------------------------------------------------------ 区块标题
  var HEAD_SEL = 'h1,h2,h3,h4,h5,h6,legend,caption,dt,.el-card__header,.ant-card-head-title,.el-divider__text,.el-collapse-item__header,.ivu-card-head,.panel-title,.panel-heading,.layui-card-header,[class*=title],[class*=Title],[class*=header],[class*=Header],[class*=section-name],[class*=module-name],[class*=block-name]';
  function directText(el) {
    var t = '';
    for (var c = el.firstChild; c; c = c.nextSibling) if (c.nodeType === 3) t += c.nodeValue;
    return norm(t);
  }
  var BASE = {ts: 0, fs: 14};
  function baseFont() { // 页面正文最常见的字号（不同网站基准字号不一样，标题要比它明显大或加粗）
    if (Date.now() - BASE.ts < 3000) return BASE.fs;
    var count = {}, n = 0;
    qa(document, 'label,span,td,p,div,li').some(function (e) {
      if (n >= 400) return true;
      var t = directText(e);
      if (t.length < 2 || t.length > 40 || e.closest(POPUP_SEL)) return false;
      var cs = styleOf(e);
      if (!cs) return false;
      var f = Math.round(parseFloat(cs.fontSize) || 14);
      count[f] = (count[f] || 0) + 1; n++;
      return false;
    });
    var best = 14, bc = 0;
    Object.keys(count).forEach(function (k) { if (count[k] > bc) { bc = count[k]; best = +k; } });
    BASE = {ts: Date.now(), fs: best};
    return best;
  }
  function headingText(el, generic) {
    if (ours(el) || el.closest(POPUP_SEL) || el.closest('table,.el-table,thead,button,a,label,option,select,.el-form-item__label,.ant-form-item-label')) return '';
    if (el.querySelector('input,select,textarea,button')) return '';
    var t = generic ? directText(el) : text(el);
    if (!t || t.length > 24 || t.length < 2) return '';
    if (/[:：]$/.test(t) || /^(序号|操作|姓名|性别|是|否|添加|删除|修改|保存|编辑|取消|确定)$/.test(t)) return '';
    if (!visible(el)) return '';
    var cs = styleOf(el);
    if (!cs) return '';
    var fs = parseFloat(cs.fontSize) || 14, fw = parseInt(cs.fontWeight, 10) || 400, base = baseFont();
    var bar = parseFloat(cs.borderLeftWidth) >= 2 && cs.borderLeftStyle !== 'none';
    if (/^H\d$|LEGEND|CAPTION/.test(el.tagName)) return t;
    if (cs.cursor === 'pointer' && !bar) return '';
    // 和输入框在同一行、紧挨着的短文字是格子的标签，不是区块标题
    var sib = el.nextElementSibling;
    if (sib && (sib.matches('input,select,textarea') || (qa(sib, 'input:not([type=hidden]),select,textarea').length === 1 && qa(sib, '*').length < 15))) {
      var r1 = el.getBoundingClientRect(), r2 = sib.getBoundingClientRect();
      if (Math.abs(r1.top - r2.top) < Math.max(r1.height, 12) && r2.left >= r1.left) return '';
    }
    if (generic) return (fs >= base + 2 || (fw >= 600 && fs >= base) || bar) ? t : '';
    if (el.matches('[class*=label],[class*=Label]')) return '';
    return (fs >= base + 1 || fw >= 600 || bar) ? t : '';
  }
  function collectHeads(docs) {
    var heads = [];
    function add(h, t) { if (t && !heads.some(function (x) { return x.el.contains(h) || h.contains(x.el); })) heads.push({el: h, t: t}); }
    docs.forEach(function (d) {
      qa(d.doc, HEAD_SEL).forEach(function (h) { add(h, headingText(h, false)); });
      var n = 0;
      qa(d.doc, 'div,span,p,strong,b').forEach(function (h) {
        if (n > 4000 || h.children.length > 3) return;
        var dt = directText(h);
        if (dt.length < 2 || dt.length > 20) return;
        n++;
        add(h, headingText(h, true));
      });
    });
    heads.sort(function (a, b) {
      if (a.el.ownerDocument !== b.el.ownerDocument) return 0;
      return a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
    });
    return heads;
  }

  // ------------------------------------------------------------------ 表格（已保存的条目）
  function tables(limitRows) {
    var out = [];
    allDocs().forEach(function (d) {
      qa(d.doc, '.el-table,.ant-table-wrapper,.ivu-table-wrapper,.vxe-table,.layui-table-view,table').forEach(function (t) {
        if (ours(t) || !visible(t) || t.closest(POPUP_SEL) || (S.opened && S.opened.contains(t))) return;
        if (t.tagName === 'TABLE' && t.closest('.el-table,.ant-table-wrapper,.ivu-table-wrapper,.vxe-table,.layui-table-view,.el-picker-panel,.ant-calendar,.ant-picker-panel')) return;
        if (out.some(function (o) { return o.el.contains(t); })) return;
        var heads = qa(t, 'thead th,.el-table__header th,.ant-table-thead th,.ivu-table-header th,.layui-table-header th').map(text).filter(Boolean);
        var rows = [];
        var trs = qa(t, '.el-table__body tr.el-table__row,.ant-table-tbody tr.ant-table-row,.ivu-table-body tr.ivu-table-row,.layui-table-body tr,tbody tr');
        if (!heads.length && trs.length) { // 没有表头：第一行当表头
          var first = qa(trs[0], 'th,td').map(text);
          if (first.some(Boolean) && qa(trs[0], 'input,select,textarea').length === 0 && trs.length > 1) { heads = first; trs = trs.slice(1); }
        }
        var formRows = 0;
        trs.forEach(function (tr) {
          if (!visible(tr)) return;
          // 表单布局的表格（格子里是输入框、单选、多选）不算“已保存的条目”；只允许第一格里的“选中这一行”勾选框
          var ins = qa(tr, 'input:not([type=hidden]),select,textarea').filter(function (x) {
            if (!/^(checkbox|radio)$/i.test(x.type || '')) return true;
            var td = closest(x, 'td', 6);
            return !(td && td === tr.querySelector('td'));
          });
          if (ins.length) { formRows++; return; }
          if (rows.length >= (limitRows || 8)) return;
          var cells = qa(tr, 'td').map(function (c) { return short(text(c), 30); });
          if (cells.some(Boolean)) rows.push(cells);
        });
        if (t.tagName === 'TABLE' && !heads.length && !rows.length) return;
        if (t.tagName === 'TABLE' && formRows >= rows.length && formRows > 0) return;
        var empty = q(t, '.el-table__empty-text,.ant-empty-description,.ivu-table-tip,.layui-none');
        out.push({el: t, heads: heads.slice(0, 14).map(function (h) { return short(h, 16); }), rows: rows, total: trs.length,
          empty: empty && visible(empty) ? text(empty) : ''});
      });
    });
    return out;
  }

  // ------------------------------------------------------------------ 收集可操作的元素
  var BTN_SEL = 'button,input[type=button],input[type=submit],input[type=reset],a[href],a[role],[role=button],[role=tab],[role=menuitem],[role=link],.el-button,.ant-btn,.ivu-btn,.layui-btn,.btn,.el-tabs__item,.ant-tabs-tab,.el-menu-item,.el-step__title,[onclick]';
  var FIELD_SEL = 'input,select,textarea,[contenteditable=""],[contenteditable=true],[role=combobox],[role=switch],.el-switch,.ant-switch,.ivu-switch,[data-td-box],' + WRAP_SEL;
  var CHOICE_WRAP = '.el-radio,.el-checkbox,.ant-radio-wrapper,.ant-checkbox-wrapper,.ivu-radio-wrapper,.ivu-checkbox-wrapper';

  function snapshot(opts) {
    opts = opts || {};
    watchMessages();
    var docs = allDocs(), els = [], seen = [], fields = 0;
    var dlg = dialogs(), pops = popups();
    var topDlg = dlg.length ? dlg[dlg.length - 1].el : null;
    function inDialog(el) { for (var i = dlg.length - 1; i >= 0; i--) if (dlg[i].el.contains(el)) return i + 1; return 0; }
    function inPopup(el) { for (var i = 0; i < pops.length; i++) if (pops[i].el.contains(el)) return i + 1; return 0; }
    function covered(el, rc) {
      if (!inView(rc)) return 0;
      var x = Math.min(innerWidth - 1, Math.max(0, rc.x + rc.w / 2)), y = Math.min(innerHeight - 1, Math.max(0, rc.y + rc.h / 2));
      var top = document.elementFromPoint(x, y);
      if (!top || ours(top)) return 0;
      if (top.tagName === 'IFRAME' || top.tagName === 'FRAME') return 0;
      return (el === top || el.contains(top) || top.contains(el) || (el.ownerDocument !== document)) ? 0 : 1;
    }
    function done(el) { for (var i = 0; i < seen.length; i++) if (seen[i] === el || seen[i].contains(el)) return true; return false; }
    function push(el, o) {
      var rc = rectOf(o.clickEl || el);
      o.id = idOf(el);
      o.r = [rc.x, rc.y, rc.w, rc.h];
      o.iv = inView(rc) ? 1 : 0;
      o.cov = covered(o.clickEl || el, rc);
      o.dlg = inDialog(el); o.pop = inPopup(el);
      delete o.clickEl;
      els.push(o); seen.push(el);
    }
    // 0) 没有原生 input 的单选组
    docs.forEach(function (d) {
      qa(d.doc, CRADIO).forEach(function (e) {
        if (ours(e) || done(e) || q(e, 'input') || e.tagName === 'INPUT' || !visible(e) || inPopup(e)) return;
        var g = e.parentElement, rs = [];
        for (var i = 0; i < 3 && g; i++, g = g.parentElement) { rs = customRadios(g); if (rs.length > 1) break; }
        if (!g || rs.length < 2 || rs.length > 12 || q(g, 'input,select,textarea') || done(g)) return;
        var li = labelInfo({root: g, input: null, k: 'radio'}, g);
        var ol = rs.map(function (r) { return {t: short(text(r), 40), on: customOn(r) ? 1 : 0, id: idOf(r)}; });
        g.setAttribute('data-td-radios', '1');
        push(g, {k: 'radio', w: 'custom-radio', lab: li.lab, req: li.req ? 1 : 0, err: li.err, val: ol.filter(function (o) { return o.on; }).map(function (o) { return o.t; }).join('、'), opts: ol, clickEl: rs[0]});
        fields++;
      });
    });
    // 1) 表单控件
    docs.forEach(function (d) {
      qa(d.doc, FIELD_SEL).forEach(function (el) {
        if (ours(el) || done(el)) return;
        if (inPopup(el) && !topDlg) return; // 下拉 / 面板里的搜索框不是要填的格子
        if (el.tagName === 'INPUT' && /搜索|search/i.test(attr(el, 'placeholder')) && el.closest('header,nav,[class*=header],[class*=Header],[class*=navbar],[class*=topbar]')) return; // 网站顶栏的站内搜索
        if (el.tagName === 'INPUT' && /^(hidden|submit|button|reset|image)$/i.test(el.type)) return;
        if (el.tagName === 'INPUT' && /^(radio|checkbox)$/i.test(el.type)) {
          var g = groupOf(el);
          var lab0 = choiceLabel(el);
          if (g && !done(g)) {
            var inputs = qa(g, 'input[type=radio],input[type=checkbox]').filter(function (x) { return !ours(x); });
            if (inputs.length > 1) {
              var shown = inputs.map(choiceLabel);
              if (!shown.some(function (c) { return visible(c.el); })) return;
              var isRadio = inputs[0].type === 'radio';
              var opts2 = shown.map(function (c, i) { return {t: c.text, on: isChecked(inputs[i], c.el) ? 1 : 0, id: idOf(c.el)}; });
              var li = labelInfo({root: g, input: inputs[0], k: 'radio'}, g);
              var lib = /el-/.test(cls(inputs[0].parentElement) + cls(g)) ? 'el' : /ant-/.test(cls(g) + cls(inputs[0].parentElement)) ? 'ant' : 'native';
              push(g, {k: isRadio ? 'radio' : 'checkboxes', w: lib + '-' + (isRadio ? 'radio' : 'checkbox'), lab: li.lab, req: li.req ? 1 : 0, err: li.err,
                val: opts2.filter(function (o) { return o.on; }).map(function (o) { return o.t; }).join('、'), opts: opts2, clickEl: shown[0].el});
              fields++;
              return;
            }
          }
          if (!visible(lab0.el) && !visible(el)) return;
          var single = closest(el, CHOICE_WRAP, 4) || lab0.el;
          var li2 = labelInfo({root: single, input: el, k: 'checkbox'}, el);
          var lt = lab0.text || li2.lab;
          var cell = closest(el, 'td,th', 6);
          if (cell && !lab0.text) { // 表格里的“选中这一行”勾选框（选中后再点修改 / 删除）
            var tr = closest(cell, 'tr', 2);
            if (cell.tagName === 'TH' || closest(cell, 'thead,.el-table__header-wrapper,.ant-table-thead', 6)) lt = '表格全选';
            else lt = '选中这一行：' + short(tr ? text(tr) : '', 40);
          }
          push(single, {k: /^(选中这一行|表格全选)/.test(lt) ? 'rowcheck' : el.type === 'radio' ? 'radio' : 'checkbox', w: (/el-/.test(cls(single)) ? 'el' : /ant-/.test(cls(single)) ? 'ant' : 'native') + '-checkbox',
            lab: short(lt, 60), req: li2.req ? 1 : 0, err: li2.err, val: isChecked(el, single) ? '已勾选' : '未勾选',
            consent: /同意|已阅读|阅读并|承诺|授权|知悉|确认.*真实/.test(lt) ? 1 : 0, clickEl: single});
          fields++;
          return;
        }
        if (el.matches('.el-switch,.ant-switch,.ivu-switch,[role=switch]')) {
          var lsw = labelInfo({root: el, input: q(el, 'input') || el, k: 'switch'}, el);
          push(el, {k: 'switch', w: 'switch', lab: lsw.lab, req: lsw.req ? 1 : 0, err: lsw.err,
            val: (has(el, /is-checked|-checked\b/) || attr(el, 'aria-checked') === 'true' || (q(el, 'input') || {}).checked) ? '开' : '关'});
          fields++;
          return;
        }
        var w = widget(el);
        if (!w) return;
        if (done(w.root)) return;
        if (w.k === 'upload') {
          var up = w.root;
          var vis = visible(up) ? up : (qa(up.parentElement || up, 'button,.el-button,.ant-btn,[class*=upload]').filter(visible)[0] || null);
          if (!vis) return;
          var lu = labelInfo({root: up, input: w.input, k: 'upload'}, el);
          var files = qa(up.parentElement || up, '.el-upload-list__item,.ant-upload-list-item,.ivu-upload-list-file,[class*=file-item],[class*=fileItem]').map(text).filter(Boolean);
          push(up, {k: 'upload', w: w.w, lab: lu.lab || short(text(vis), 20) || '上传', req: lu.req ? 1 : 0, err: lu.err, val: files.length ? files.join('、').slice(0, 80) : '', clickEl: vis});
          fields++;
          return;
        }
        var clickEl = w.click || w.root;
        if (!visible(clickEl) && !visible(w.root)) return;
        var li3 = labelInfo(w, el);
        var o = {k: w.k, w: w.w, lab: li3.lab, req: li3.req ? 1 : 0, err: li3.err, val: short(valueOf(w), 120), clickEl: visible(clickEl) ? clickEl : w.root};
        var ctrl = w.input || (w.root.tagName === 'SELECT' ? w.root : null);
        if (ctrl) {
          if (attr(ctrl, 'placeholder')) o.ph = short(attr(ctrl, 'placeholder'), 30);
          if (ctrl.readOnly) o.ro = 1;
          if (ctrl.disabled) o.dis = 1;
          if (ctrl.maxLength > 0 && ctrl.maxLength < 1000) o.max = ctrl.maxLength;
          if (ctrl.type === 'number' || attr(ctrl, 'inputmode') === 'numeric') o.num = 1;
        }
        if (has(w.root, /is-disabled|-disabled\b/)) o.dis = 1;
        if (w.w === 'native-select') {
          o.opts = Array.prototype.slice.call(w.root.options, 0, 60).map(function (op) { return {t: short(op.text, 40), on: op.selected ? 1 : 0}; })
            .filter(function (op, i) { return !(i === 0 && /^(请选择|--|选择)/.test(op.t)); });
          if (w.root.options.length > 60) o.more = w.root.options.length - 60;
        }
        if (w.w === 'el-select' && w.input && !w.input.readOnly) o.filter = 1;
        if (w.w === 'ant-select' && q(w.root, '.ant-select-search__field,input.ant-select-selection-search-input')) o.filter = 1;
        // 旁边的小按钮（放大镜、日历图标、“选择”按钮）
        var near = [];
        var scope = closest(w.root, '.el-input-group,.ant-input-group-wrapper,.input-group,.ivu-input-group', 3) || w.root.parentElement;
        if (scope && scope !== li3.item) {
          qa(scope, 'button,.el-input-group__append,.el-input__suffix i,.ant-input-group-addon,.ant-input-suffix,[class*=icon],a,span[class*=btn]').forEach(function (b) {
            if (ours(b) || b === clickEl || b.contains(clickEl) || !visible(b) || near.length >= 2) return;
            var tb = text(b);
            if (tb.length > 8) return;
            var hint = tb || iconHint(b);
            if (!hint || /展开/.test(hint) || (w.k === 'date' && /日历/.test(hint))) return;
            var btn = closest(b, 'button,a,[role=button]', 2) || q(b, 'button,a,[role=button]') || b;
            if (near.some(function (n) { return n.el === btn || n.el.contains(btn) || btn.contains(n.el); })) return;
            near.push({el: btn, t: hint});
          });
        }
        if (near.length) o.near = near.map(function (n) { return {id: idOf(n.el), t: n.t}; });
        push(/^guess-(select|date)$/.test(w.w) ? w.input : w.root, o);
        fields++;
      });
    });
    // 2) 按钮 / 链接 / 标签页
    docs.forEach(function (d) {
      qa(d.doc, BTN_SEL).forEach(function (b) {
        if (ours(b) || done(b) || !visible(b) || b.closest(POPUP_SEL) || inPopup(b)) return;
        if (b.tagName === 'A' && !b.matches('[role],[class*=btn],[class*=Btn],[class*=button],[class*=tab],[class*=menu],[class*=link]') && b.closest('p,article')) return;
        var t = text(b) || attr(b, 'value') || attr(b, 'title') || attr(b, 'aria-label') || iconHint(b);
        t = short(t, 30);
        if (!t) return;
        var k = b.matches('[role=tab],.el-tabs__item,.ant-tabs-tab,.el-menu-item,.el-step__title') ? 'tab' : b.tagName === 'A' && !b.matches('[class*=btn],[class*=Btn],[class*=button],[role=button]') ? 'link' : 'button';
        var o = {k: k, w: k, lab: t};
        if (b.disabled || has(b, /is-disabled|-disabled\b/)) o.dis = 1;
        if (DANGER_RE.test(t)) o.danger = 1;
        if (k === 'link' && b.href && /^javascript:/i.test(b.href) === false) o.href = short(b.getAttribute('href'), 60);
        push(b, o);
      });
    });
    // 3) 看起来能点、但没有语义标签的小元素（图标按钮、“+ 添加”文字）
    docs.forEach(function (d) {
      qa(d.doc, 'span,div,i,em,li,p,img,svg,label').forEach(function (b) {
        if (els.length > 600 || ours(b) || done(b) || b.closest(POPUP_SEL) || inPopup(b)) return;
        if (b.children.length > 3) return;
        var t = text(b);
        if (t.length > 12) return;
        if (!t && !/icon|btn|add|plus|edit|del|search/i.test(cls(b))) return;
        if (closest(b.parentElement, BTN_SEL + ',' + FIELD_SEL + ',' + CHOICE_WRAP, 3)) return;
        if (!visible(b)) return;
        var cs = styleOf(b);
        if (!cs || cs.cursor !== 'pointer') return;
        var lab = t || attr(b, 'title') || attr(b, 'aria-label') || iconHint(b);
        if (!lab) return;
        if (/^请选择/.test(t)) { // 没有 <input> 的自制下拉框
          b.setAttribute('data-td-box', '1');
          var lb = labelInfo({root: b, input: null, k: 'select'}, b);
          push(b, {k: 'select', w: 'guess-box', lab: lb.lab, req: lb.req ? 1 : 0, err: lb.err, val: ''});
          fields++;
          return;
        }
        var o = {k: t ? 'button' : 'icon', w: 'clickable', lab: short(lab, 20)};
        if (DANGER_RE.test(lab)) o.danger = 1;
        push(b, o);
      });
    });
    els.sort(function (a, b) { // 按页面上的先后排，方便模型看
      var x = S.map[a.id], y = S.map[b.id];
      if (x === y || x.ownerDocument !== y.ownerDocument) return 0;
      return x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
    });
    // 4) 已打开的下拉 / 日期面板里的选项
    var popOut = pops.map(function (p, i) {
      var po = {i: i + 1, kind: p.kind, opts: []};
      if (p.kind === 'date') {
        var dp = datePanelOf(p.el);
        po.head = dp.head; po.view = dp.view;
        po.opts = dp.cells.map(function (c) { return {id: c.id, t: c.t, dis: c.dis, sel: c.sel, other: c.other}; });
        po.nav = dp.nav.map(function (n) { return {id: n.id, t: n.t}; });
      } else if (p.kind === 'confirm') {
        panelRows(p.el).slice(0, 60).forEach(function (r) { po.opts.push({id: idOf(r.mark), t: r.t}); });
        var okb = confirmBtn(p.el), si = qa(p.el, 'input:not([type=hidden]):not([type=checkbox]):not([type=radio])').filter(visible)[0];
        if (okb) po.btns = [{id: idOf(okb), t: '确定'}];
        if (si) po.search = idOf(si);
      } else {
        optionItems(p.el).slice(0, 80).forEach(function (o) {
          po.opts.push({id: idOf(o.el), t: o.text, dis: o.dis ? 1 : 0, sel: o.sel ? 1 : 0});
        });
        var inputs = qa(p.el, 'input:not([type=hidden])').filter(visible);
        if (inputs.length) po.search = idOf(inputs[0]);
      }
      return po;
    });
    // 5) 区块：一次遍历，给每个元素记上它前面最近的标题
    var heads = collectHeads(docs);
    var ordered = els.map(function (e) { return {e: e, el: S.map[e.id]}; });
    ordered.forEach(function (o) {
      var best = null;
      for (var i = 0; i < heads.length; i++) {
        var h = heads[i].el;
        if (h.ownerDocument !== o.el.ownerDocument) continue;
        var pos = h.compareDocumentPosition(o.el);
        if (pos & Node.DOCUMENT_POSITION_FOLLOWING || pos & Node.DOCUMENT_POSITION_CONTAINED_BY) {
          if (!best || (best.el.compareDocumentPosition(h) & Node.DOCUMENT_POSITION_FOLLOWING)) best = heads[i];
        }
      }
      if (o.e.dlg) o.e.sec = dlg[o.e.dlg - 1].title || '弹窗';
      else if (best) o.e.sec = best.t;
    });
    recordFp(els);
    if (opts.internal) return {els: els};
    // 6) 表格、提示消息、验证码、登录、跨域框架
    var tbs = tables(opts.rows || 8).map(function (t) {
      var sec = '';
      for (var i = 0; i < heads.length; i++) {
        var pos = heads[i].el.compareDocumentPosition(t.el);
        if (heads[i].el.ownerDocument === t.el.ownerDocument && (pos & Node.DOCUMENT_POSITION_FOLLOWING)) sec = heads[i].t;
      }
      return {sec: sec, heads: t.heads, rows: t.rows, total: t.total, empty: t.empty, dlg: inDialog(t.el)};
    });
    var since = +opts.since || 0;
    var msgs = S.msgs.filter(function (m) { return m.ts > since; }).map(function (m) { return {t: m.t, kind: m.kind, ago: Math.round((Date.now() - m.ts) / 1000)}; });
    qa(document, MSG_SEL).forEach(function (m) {
      if (!visible(m) || ours(m)) return;
      var t = short(text(m), 120);
      if (t && !msgs.some(function (x) { return x.t === t; })) msgs.push({t: t, kind: /error|danger|warn|fail/i.test(cls(m)) ? 'error' : '', ago: 0});
    });
    var captcha = docs.some(function (d) {
      return qa(d.doc, 'img[src*=captcha],img[src*=verify],img[src*=kaptcha],img[src*=checkcode],img[class*=captcha],[class*=captcha],[class*=geetest],[class*=nc_wrapper],[class*=tcaptcha],[class*=slider-verify],[id*=captcha]').some(visible);
    });
    var login = docs.some(function (d) { return qa(d.doc, 'input[type=password]').some(visible); });
    var cross = [];
    qa(document, 'iframe').forEach(function (f) {
      var acc = true;
      try { acc = !!(f.contentDocument && f.contentDocument.documentElement); } catch (e) { acc = false; }
      if (!acc && visible(f)) { var r = f.getBoundingClientRect(); if (r.width > 200 && r.height > 120) cross.push({src: short(f.src, 80), w: Math.round(r.width), h: Math.round(r.height)}); }
    });
    var hints = [];
    qa(document, 'script[src],link[href]').slice(0, 80).forEach(function (s) { var u = s.src || s.href || ''; var m = /\/\/([^\/]+)/.exec(u); if (m && hints.indexOf(m[1]) < 0) hints.push(m[1]); });
    var foot = short(text(q(document, 'footer,.footer,#footer') || document.createElement('i')), 120);
    S.lastSnap = Date.now();
    return {
      doc: S.doc, url: location.href, title: short(document.title, 80), ts: Date.now(),
      vw: innerWidth, vh: innerHeight, sy: Math.round(scrollY), sh: Math.round(document.documentElement.scrollHeight),
      els: els, popups: popOut, dialogs: dlg.map(function (d) { return {title: d.title}; }), tables: tbs, msgs: msgs,
      heads: heads.map(function (h) { return h.t; }).slice(0, 40), captcha: captcha ? 1 : 0, login: login ? 1 : 0, cross: cross,
      hosts: hints.slice(0, 20), foot: foot, fields: fields, active: document.activeElement && document.activeElement.getAttribute ? (document.activeElement.getAttribute(ATTR) || '') : ''
    };
  }

  // ------------------------------------------------------------------ 日期面板
  var CN_MONTH = ['一月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '十一月', '十二月'];
  var EN_MONTH = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
  function datePanelOf(p) {
    var out = {view: '', head: '', cells: [], nav: []};
    function onTop(e) { // 月份面板会盖在日历上面：被盖住的不算
      var r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
      if (e.ownerDocument !== document || x < 0 || y < 0 || x > innerWidth || y > innerHeight) return true;
      var t = document.elementFromPoint(x, y);
      return !t || ours(t) || e.contains(t) || t.contains(e);
    }
    var headEls = qa(p, '.el-date-picker__header-label,.el-date-picker__header,.ant-picker-header-view,.ivu-date-picker-header,[class*=calendar-header],[class*=year-panel-header],[class*=month-panel-header],[class*=decade-panel-header],[class*=header-label],[class*=header-view]').filter(visible);
    var labs = qa(p, '.el-date-picker__header-label,[class*=calendar-year-select],[class*=calendar-month-select],[class*=month-panel-year-select],[class*=year-panel-decade-select],.ant-picker-year-btn,.ant-picker-month-btn,.ant-picker-decade-btn,.ivu-date-picker-header-label').filter(function (e) { return visible(e) && onTop(e); });
    labs = labs.filter(function (e) { return !labs.some(function (x) { return x !== e && x.contains(e); }); });
    out.head = short((labs.length ? labs : headEls).map(text).join(' '), 60);
    labs.forEach(function (l) { out.nav.push({id: idOf(l), t: text(l), el: l, role: 'label'}); });
    qa(p, 'button,i,a,span').forEach(function (b) {
      if (!visible(b) || !onTop(b)) return;
      var c = cls(b);
      var role = /d-arrow-left|super-prev|prev-year|year-btn-prev|prev-decade|prev-century/i.test(c) ? 'prevYear' :
        /d-arrow-right|super-next|next-year|next-decade|next-century/i.test(c) ? 'nextYear' :
          /arrow-left|-prev-month|prev-btn|picker-header-prev|\bprev\b/i.test(c) ? 'prev' : /arrow-right|-next-month|next-btn|picker-header-next|\bnext\b/i.test(c) ? 'next' : '';
      if (!role) return;
      var btn = closest(b, 'button,a', 1) || b;
      if (out.nav.some(function (n) { return n.el === btn || n.el.contains(btn) || btn.contains(n.el); })) return;
      out.nav.push({id: idOf(btn), t: {prevYear: '« 上一年/上十年', nextYear: '下一年/下十年 »', prev: '‹ 上一月', next: '下一月 ›'}[role], el: btn, role: role});
    });
    var tbl = qa(p, '.el-year-table,.el-month-table,.el-date-table,.ant-calendar-decade-panel-table,.ant-calendar-year-panel-table,.ant-calendar-month-panel-table,.ant-calendar-table,.ant-picker-content,.ivu-date-picker-cells,[class*=decade-panel-table],[class*=year-panel-table],[class*=month-panel-table],[class*=calendar-table],table').filter(function (t) { return visible(t) && (!q(t, 'td') || qa(t, 'td').slice(0, 14).filter(onTop).length > 6 || qa(t, 'td').every(onTop)); })[0];
    if (tbl) {
      var c = cls(tbl);
      out.view = /year/.test(c) ? 'year' : /month/.test(c) ? 'month' : /decade/.test(c) ? 'decade' : 'date';
      if (/ant-picker-content/.test(c)) {
        var pc = cls(closest(tbl, '[class*=ant-picker-]', 3) || p);
        out.view = /year-panel/.test(pc) ? 'year' : /month-panel/.test(pc) ? 'month' : /decade-panel/.test(pc) ? 'decade' : 'date';
      }
      qa(tbl, 'td').forEach(function (td) {
        if (!visible(td)) return;
        var inner = q(td, '.cell,.ant-calendar-date,.ant-calendar-year-panel-year,.ant-calendar-month-panel-month,.ant-calendar-decade-panel-decade,.ant-picker-cell-inner,em,span,a,div') || td;
        var t = text(inner) || text(td);
        if (!t) return;
        var tc = cls(td);
        out.cells.push({id: idOf(inner), t: t, el: inner,
          dis: /disabled/.test(tc) ? 1 : 0, sel: /current|selected|today/.test(tc) && /current|selected/.test(tc) ? 1 : 0,
          other: /prev-month|next-month|last-month|next-month-btn|ant-calendar-last-month-cell|ant-calendar-next-month-btn-day|ant-picker-cell(?!-in-view)|old|new/.test(tc) && !/in-view/.test(tc) ? 1 : 0});
      });
    }
    return out;
  }
  function datePanel() {
    var ps = popups().filter(function (p) { return p.kind === 'date'; });
    if (!ps.length) return null;
    var dp = datePanelOf(ps[ps.length - 1].el);
    function pt(e) { var r = rectOf(e); return {x: r.x + r.w / 2, y: r.y + r.h / 2}; }
    return {view: dp.view, head: dp.head,
      nav: dp.nav.map(function (n) { var p = pt(n.el); return {id: n.id, t: n.t, role: n.role, x: p.x, y: p.y}; }),
      cells: dp.cells.map(function (c) { var p = pt(c.el); return {id: c.id, t: c.t, dis: c.dis, sel: c.sel, other: c.other, x: p.x, y: p.y}; })};
  }

  // ------------------------------------------------------------------ 给 Python 端执行动作用
  function target(id) {
    var el = byId(id);
    if (!el) return {el: null};
    var w = null, click = el, input = null;
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) || el.matches(WRAP_SEL) || el.isContentEditable || el.hasAttribute('data-td-box')) {
      var base = el.matches(WRAP_SEL) ? (q(el, 'input:not([type=hidden]),select,textarea') || el) : el;
      w = widget(base);
      if (w) { click = w.click || w.root; input = w.input; }
    }
    return {el: el, w: w, click: click, input: input};
  }
  function prep(id, noScroll) {
    var t = target(id);
    if (!t.el) return {ok: false, why: 'gone'};
    var c = t.click && (visible(t.click) ? t.click : t.el);
    if (!noScroll) { try { c.scrollIntoView({block: 'center', inline: 'center'}); } catch (e) { c.scrollIntoView(); } }
    var rc = rectOf(c);
    var x = rc.x + rc.w / 2, y = rc.y + rc.h / 2;
    if (rc.w > 220 && t.w && /select|date|cascader/.test(t.w.k)) x = rc.x + Math.min(rc.w * 0.4, 160); // 点输入框的文字区域，别点到右侧清除按钮
    var top = (x >= 0 && y >= 0 && x < innerWidth && y < innerHeight) ? document.elementFromPoint(x, y) : null;
    var cov = !!(top && !ours(top) && !(c === top || c.contains(top) || top.contains(c)) && c.ownerDocument === document);
    if (cov && top) { // 盖在上面的其实是同一个控件自己的另一层（如北森下拉框里透明的 input 盖着“请选择”）
      var wr = closest(c, WRAP_SEL, 6);
      if ((wr && wr.contains(top)) || (c.parentElement && c.parentElement === top.parentElement && top.tagName === 'INPUT')) cov = false;
    }
    S.trigger = t.el;
    var inp = t.input;
    return {ok: true, x: Math.round(x), y: Math.round(y), w: rc.w, h: rc.h, vis: visible(c), cov: cov,
      coverText: cov ? short(text(top), 30) : '', k: t.w ? t.w.k : '', wid: t.w ? t.w.w : '', tag: t.el.tagName,
      ro: inp ? !!inp.readOnly || !!(t.w && t.w.noType) : false, rx: rc.x, rw: rc.w, dis: inp ? !!inp.disabled : !!t.el.disabled, hasInput: !!inp, val: t.w ? valueOf(t.w) : '',
      text: short(text(t.el), 40), danger: DANGER_RE.test(text(t.el) || attr(t.el, 'value') || '') ? 1 : 0,
      native: t.w && t.w.w === 'native-select' ? 1 : 0, ph: inp ? attr(inp, 'placeholder') : '', doc: S.doc};
  }
  function focusInput(id, select) {
    var t = target(id);
    var inp = t.input || (t.el && (t.el.isContentEditable || /^(INPUT|TEXTAREA)$/.test(t.el.tagName)) ? t.el : null);
    if (!inp) return {ok: false, why: 'no-input'};
    try { inp.focus(); } catch (e) {}
    if (select) {
      try { if (inp.select) inp.select(); else { var r = document.createRange(); r.selectNodeContents(inp); var s = getSelection(); s.removeAllRanges(); s.addRange(r); } } catch (e) {}
    }
    return {ok: true, active: document.activeElement === inp || (inp.ownerDocument.activeElement === inp)};
  }
  function val(id) {
    var t = target(id);
    if (!t.el) return {ok: false, why: 'gone'};
    var el = t.el;
    if (el.hasAttribute('data-td-radios')) return {ok: true, v: customRadios(el).filter(customOn).map(text).join('、')};
    if (t.w) return {ok: true, v: valueOf(t.w)};
    if (el.matches('.el-switch,.ant-switch,.ivu-switch,[role=switch]')) return {ok: true, v: (has(el, /is-checked|-checked\b/) || attr(el, 'aria-checked') === 'true') ? '开' : '关'};
    var inputs = qa(el, 'input[type=radio],input[type=checkbox]');
    if (inputs.length > 1) {
      return {ok: true, v: inputs.filter(function (x) { var c = choiceLabel(x); return isChecked(x, c.el); }).map(function (x) { return choiceLabel(x).text; }).join('、')};
    }
    if (inputs.length === 1 || el.matches(CHOICE_WRAP + ',label')) {
      var i1 = inputs[0] || q(el, 'input');
      return {ok: true, v: i1 && isChecked(i1, el) ? '已勾选' : (has(el, /is-checked|-checked\b/) ? '已勾选' : '未勾选')};
    }
    if (el.matches('.el-switch,.ant-switch,.ivu-switch,[role=switch]')) return {ok: true, v: (has(el, /is-checked|-checked\b/) || attr(el, 'aria-checked') === 'true') ? '开' : '关'};
    var li = labelInfo({root: el, input: el, k: ''}, el);
    return {ok: true, v: '', err: li.err};
  }
  function errOf(id) {
    var t = target(id);
    if (!t.el) return '';
    var li = labelInfo(t.w || {root: t.el, input: t.input || t.el, k: ''}, t.el);
    return li.err;
  }
  function setNative(id, value) { // 退路：用原生 setter 赋值再派发 input/change（React/Vue 都认）
    var t = target(id);
    var inp = t.input || (t.el && /^(INPUT|TEXTAREA)$/.test(t.el.tagName) ? t.el : null);
    if (!inp) return {ok: false, why: 'no-input'};
    var proto = inp.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'value');
    try { desc.set.call(inp, value); } catch (e) { inp.value = value; }
    inp.dispatchEvent(new Event('input', {bubbles: true}));
    inp.dispatchEvent(new Event('change', {bubbles: true}));
    return {ok: true, v: inp.value};
  }
  function commit(id) {
    var t = target(id);
    var inp = t.input || (t.el && /^(INPUT|TEXTAREA)$/.test(t.el.tagName) ? t.el : null);
    if (!inp) return {ok: false};
    try { inp.dispatchEvent(new Event('change', {bubbles: true})); inp.blur(); } catch (e) {}
    return {ok: true};
  }
  function selectNative(id, wanted) {
    var t = target(id);
    var s = t.w && t.w.w === 'native-select' ? t.w.root : null;
    if (!s) return {ok: false, why: 'not-select'};
    var opts = Array.prototype.slice.call(s.options).map(function (o) { return norm(o.text); });
    var m = bestMatch(wanted, opts);
    if (m.index < 0) return {ok: false, why: 'no-match', opts: opts.slice(0, 60)};
    s.selectedIndex = m.index;
    s.dispatchEvent(new Event('input', {bubbles: true}));
    s.dispatchEvent(new Event('change', {bubbles: true}));
    return {ok: true, v: opts[m.index], score: m.score};
  }
  function canon(s) {
    return norm(s).toLowerCase().replace(/[（(]/g, '(').replace(/[）)]/g, ')').replace(/[：:，,。.、\/\\\-—_·\s'"“”‘’]/g, '')
      .replace(/[０-９]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) - 65248); });
  }
  // 选项匹配：完全相同 > 去标点后相同 > 一方包含另一方（越接近越好）。返回 {index, score, ties}
  function bestMatch(wanted, list) {
    var w = canon(wanted), best = -1, score = 0, ties = 0;
    if (!w) return {index: -1, score: 0};
    list.forEach(function (t, i) {
      var c = canon(t), s = 0;
      if (norm(t) === norm(wanted)) s = 100;
      else if (c === w) s = 95;
      else if (c && (c.indexOf(w) === 0 || w.indexOf(c) === 0)) s = 70 - Math.abs(c.length - w.length);
      else if (c && (c.indexOf(w) >= 0 || w.indexOf(c) >= 0)) s = 55 - Math.abs(c.length - w.length);
      if (s > score) { score = s; best = i; ties = 0; } else if (s === score && s > 0) ties++;
    });
    return {index: score >= 40 ? best : -1, score: score, ties: ties};
  }
  function pick(wanted, popupIndex) {
    var ps = popups().filter(function (p) { return p.kind !== 'date'; });
    if (!ps.length) return {ok: false, why: 'no-popup'};
    var p = popupIndex ? ps[popupIndex - 1] : ps[ps.length - 1];
    if (!p) return {ok: false, why: 'no-popup'};
    var items = optionItems(p.el).filter(function (o) { return !o.dis; });
    var texts = items.map(function (o) { return o.text; });
    var m = bestMatch(wanted, texts);
    if (m.index < 0) return {ok: false, why: 'no-match', opts: texts.slice(0, 60)};
    var el = items[m.index].el;
    try { el.scrollIntoView({block: 'nearest'}); } catch (e) {}
    var rc = rectOf(el);
    return {ok: true, id: idOf(el), t: texts[m.index], score: m.score, ties: m.ties, x: Math.round(rc.x + Math.min(rc.w / 2, 60)), y: Math.round(rc.y + rc.h / 2), opts: texts.slice(0, 60)};
  }
  // 在弹窗 / 下拉 / 某元素附近 / 全页找写着某段文字的可点元素
  function findText(wanted, scope, nearId) {
    var roots = [];
    if (scope === 'popup') roots = popups().map(function (p) { return p.el; }).reverse();
    else if (scope === 'dialog') roots = dialogs().map(function (d) { return d.el; }).reverse();
    else if (scope === 'near' && nearId) { var b = byId(nearId); var it = b && (closest(b, ITEM_SEL, 7) || (b.parentElement && b.parentElement.parentElement)); if (it) roots = [it]; }
    else roots = [document.body];
    var w = canon(wanted);
    for (var i = 0; i < roots.length; i++) {
      var cands = qa(roots[i], 'button,a,li,td,span,div,label,i,[role=option],[role=button]').filter(function (e) { return !ours(e) && visible(e); });
      var best = null, bs = 0;
      cands.forEach(function (e) {
        var t = text(e) || attr(e, 'title') || attr(e, 'aria-label') || iconHint(e);
        if (!t || t.length > 40) return;
        var c = canon(t), s = 0;
        if (c === w) s = 100 - (e.children.length ? 5 : 0); else if (c.indexOf(w) >= 0) s = 60 - (c.length - w.length);
        if (s > bs || (s === bs && best && best.contains(e))) { bs = s; best = e; }
      });
      if (best && bs >= 40) {
        var el = closest(best, 'button,a,[role=button],[role=option],li', 2) || best;
        try { el.scrollIntoView({block: 'nearest'}); } catch (e) {}
        var rc = rectOf(el);
        return {ok: true, id: idOf(el), t: short(text(el), 40), x: Math.round(rc.x + rc.w / 2), y: Math.round(rc.y + rc.h / 2)};
      }
    }
    return {ok: false};
  }
  // 视觉点选（DOM 认不出下拉 / 面板时的最后一招）：在弹层（认不出弹层就在格子下方和周围一块区域）里按网格逐点取“屏幕上那个位置是谁”，
  // 收集看得见、有短文字的方块，返回它们的文字和屏幕位置。程序先按文字对，对不上再截图交给看图模型认。
  function visualScan(id) {
    var el = id ? byId(id) : null, box = null;
    var ps = popups();
    if (ps.length) { var pr = rectOf(ps[ps.length - 1].el); box = {x: pr.x, y: pr.y, w: pr.w, h: pr.h}; }
    if (!box && S.opened && S.opened.isConnected && visible(S.opened)) { var orc = rectOf(S.opened); box = {x: orc.x, y: orc.y, w: orc.w, h: orc.h}; }
    var ds = dialogs();
    if (!box && ds.length) { var dr = rectOf(q(ds[ds.length - 1].el, '.el-dialog,.ant-modal,.ivu-modal') || ds[ds.length - 1].el); box = {x: dr.x, y: dr.y, w: dr.w, h: dr.h}; }
    if (!box && el) { var er = rectOf(el); box = {x: Math.max(0, er.x - 40), y: Math.max(0, er.y - 10), w: Math.max(er.w + 80, 360), h: 380}; }
    if (!box) box = {x: 0, y: 0, w: innerWidth, h: innerHeight};
    box.x = Math.max(0, box.x); box.y = Math.max(0, box.y); box.w = Math.min(innerWidth - box.x, box.w); box.h = Math.min(innerHeight - box.y, box.h);
    var seen = [], out = [];
    for (var y = box.y + 4; y < box.y + box.h - 2; y += 9) {
      for (var x = box.x + 4; x < box.x + box.w - 2; x += 14) {
        var e = document.elementFromPoint(x, y);
        if (!e || ours(e) || seen.indexOf(e) >= 0) continue;
        seen.push(e);
        if (el && (e === el || el.contains(e) || e.contains(el))) continue;
        if (/^(INPUT|TEXTAREA|SELECT|IFRAME|HTML|BODY)$/.test(e.tagName)) continue;
        var t = e, tx = '';
        for (var k = 0; k < 3 && t; k++) { tx = directText(t) || (t.children.length <= 2 ? text(t) : ''); if (tx) break; t = t.parentElement; }
        if (!t || !tx || tx.length > 40) continue;
        var rc = rectOf(t);
        if (rc.h > 80 || rc.w < 6 || rc.h < 6) continue;
        if (out.some(function (o) { return o.el === t || (o.el.contains(t) && o.t === tx); })) continue;
        out.push({el: t, t: short(tx, 40), x: Math.round(rc.x), y: Math.round(rc.y), w: Math.round(rc.w), h: Math.round(rc.h)});
        if (out.length >= 80) break;
      }
      if (out.length >= 80) break;
    }
    out = out.filter(function (o) { return !out.some(function (p) { return p !== o && o.el.contains(p.el) && p.t === o.t; }); });
    return {box: {x: Math.round(box.x), y: Math.round(box.y), w: Math.round(box.w), h: Math.round(box.h)}, popup: !!ps.length,
      items: out.map(function (o, i) { return {n: i + 1, t: o.t, x: o.x, y: o.y, w: o.w, h: o.h, cx: Math.round(o.x + o.w / 2), cy: Math.round(o.y + o.h / 2)}; })};
  }
  function popupSearch() { // 下拉里自带的搜索框（有的组件把搜索框放在弹层里）
    var ps = popups();
    for (var i = ps.length - 1; i >= 0; i--) {
      var inp = qa(ps[i].el, 'input:not([type=hidden])').filter(visible)[0];
      if (inp) { inp.focus(); return {ok: true, id: idOf(inp)}; }
    }
    return {ok: false};
  }
  function anyPopup() { return popups().map(function (p) { return p.kind; }); }
  // 单选 / 多选组的各个选项（文字、是否选中、点哪里）
  function choices(id) {
    var el = byId(id);
    if (!el) return {ok: false, why: 'gone'};
    var inputs = qa(el, 'input[type=radio],input[type=checkbox]');
    if (!inputs.length && /^(INPUT)$/.test(el.tagName)) inputs = [el];
    if (!inputs.length) { var inner = q(el, 'input'); if (inner) inputs = [inner]; }
    if (el.hasAttribute('data-td-radios')) {
      try { el.scrollIntoView({block: 'center'}); } catch (e) {}
      return {ok: true, opts: customRadios(el).map(function (r) { var c = rectOf(r); return {id: idOf(r), t: short(text(r), 40), on: customOn(r) ? 1 : 0, x: Math.round(c.x + Math.min(c.w / 2, 12)), y: Math.round(c.y + c.h / 2), dis: 0}; })};
    }
    try { el.scrollIntoView({block: 'center'}); } catch (e) {}
    return {ok: true, opts: inputs.map(function (x) {
      var c = choiceLabel(x), tgt = visible(c.el) ? c.el : (visible(x) ? x : (closest(x, CHOICE_WRAP, 4) || c.el));
      var rc = rectOf(tgt);
      return {id: idOf(tgt), t: c.text, on: isChecked(x, c.el) ? 1 : 0, x: Math.round(rc.x + Math.min(rc.w / 2, 40)), y: Math.round(rc.y + rc.h / 2), dis: x.disabled ? 1 : 0};
    })};
  }
  // 在最上面的弹窗（或下拉）里找含某文字的一行；有 button 就点这一行里写着 button 的按钮，否则点这一行
  function pickRow(wanted, button, scope) {
    var roots = scope === 'popup' ? popups().map(function (p) { return p.el; }) : dialogs().map(function (d) { return d.el; });
    if (!roots.length) roots = [document.body];
    var root = roots[roots.length - 1];
    var rows = qa(root, 'tr,.el-table__row,.ant-table-row,li,[role=row],[role=option]').filter(function (r) { return visible(r) && !closest(r, 'thead', 3); });
    var texts = rows.map(function (r) { return text(r); });
    var m = bestMatch(wanted, texts.map(function (t) { return t.replace(/(选择|确定|选中|查看)\s*$/, ''); }));
    if (m.index < 0) return {ok: false, why: rows.length ? 'no-match' : 'no-rows', rows: texts.slice(0, 20)};
    var row = rows[m.index], tgt = row;
    if (button) {
      var b = qa(row, 'button,a,span,[role=button],.el-button').filter(function (x) { return visible(x) && canon(text(x)) === canon(button); })[0];
      if (b) tgt = closest(b, 'button,a,[role=button]', 2) || b;
    }
    try { tgt.scrollIntoView({block: 'nearest'}); } catch (e) {}
    var rc = rectOf(tgt);
    return {ok: true, id: idOf(tgt), t: short(texts[m.index], 40), score: m.score, x: Math.round(rc.x + Math.min(rc.w / 2, 80)), y: Math.round(rc.y + rc.h / 2)};
  }
  // 最上面那个弹窗里第一个能打字的输入框（搜索框）
  // 最上面那个弹窗里能点的短文字（行政区的省 / 市 / 区、学校列表等），给“逐级点选”用。按钮类（确定、取消、关闭、提交…）单独给出。
  function dialogChoices() {
    var ds = dialogs();
    var root = ds.length ? ds[ds.length - 1].el : null;
    if (!root) return {ok: false, items: []};
    var items = [], btns = {};
    qa(root, 'span,a,li,div,td,button,label,[role=button],[role=option],[role=tab]').forEach(function (e) {
      if (!visible(e) || ours(e)) return;
      var t = text(e);
      if (!t || t.length > 20) return;
      if (qa(e, 'span,a,li,div,td,button,label').some(function (c) { return visible(c) && text(c) === t; })) return; // 只要最里层
      if (closest(e, '.el-dialog__header,.ant-modal-header,.ivu-modal-header,.el-dialog__headerbtn,.ant-modal-close', 4)) return;
      var rc = rectOf(e);
      var o = {id: idOf(e), t: t, x: Math.round(rc.x + rc.w / 2), y: Math.round(rc.y + rc.h / 2), on: has(e, /active|selected|is-checked|current|cur\b/) ? 1 : 0};
      if (/^(确\s*定|确\s*认|完\s*成|OK)$/i.test(t)) btns.ok = o;
      else if (/^(取\s*消|关\s*闭|返\s*回|上一级|重\s*置|清\s*空|×|Close)$/i.test(t)) { if (!btns.cancel && /取消|关闭|Close|×/i.test(t)) btns.cancel = o; }
      else if (!DANGER_RE.test(t)) items.push(o);
    });
    var x = q(root, '.el-dialog__headerbtn,.ant-modal-close,.ivu-modal-close,.layui-layer-close,[class*=close]');
    if (!btns.cancel && x && visible(x)) { var rx = rectOf(x); btns.cancel = {id: idOf(x), t: '关闭', x: Math.round(rx.x + rx.w / 2), y: Math.round(rx.y + rx.h / 2)}; }
    return {ok: true, title: ds[ds.length - 1].title, items: items.slice(0, 300), ok_btn: btns.ok || null, cancel: btns.cancel || null};
  }
  function dialogOpen(title) { return dialogs().some(function (d) { return !title || d.title === title; }); }
  function dialogInput() {
    var ds = dialogs();
    var root = ds.length ? ds[ds.length - 1].el : null;
    if (!root) return {ok: false, why: 'no-dialog'};
    var inp = qa(root, 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([readonly]),textarea').filter(visible)[0];
    if (!inp) return {ok: false, why: 'no-input'};
    try { inp.scrollIntoView({block: 'center'}); } catch (e) {}
    var rc = rectOf(inp);
    try { inp.focus(); if (inp.select) inp.select(); } catch (e) {}
    return {ok: true, id: idOf(inp), x: Math.round(rc.x + Math.min(rc.w / 2, 80)), y: Math.round(rc.y + rc.h / 2)};
  }
  function describeId(id) { var el = byId(id); return el ? describe(el) : null; }
  function popupInfo() { return {popups: popups().map(function (p) { return p.kind; }), dialogs: dialogs().map(function (d) { return d.title; })}; }
  // 等页面安静下来：一段时间内没有 DOM 变化（最多等 maxMs）
  function settle(quietMs, maxMs) {
    quietMs = quietMs || 300; maxMs = maxMs || 3000;
    return new Promise(function (resolve) {
      var last = Date.now(), start = last, mo;
      try { mo = new MutationObserver(function () { last = Date.now(); }); mo.observe(document.documentElement, {childList: true, subtree: true, attributes: true, characterData: true}); } catch (e) {}
      (function tick() {
        var now = Date.now();
        if (now - last >= quietMs || now - start >= maxMs) { if (mo) mo.disconnect(); resolve({waited: now - start, quiet: now - last >= quietMs}); }
        else setTimeout(tick, 60);
      })();
    });
  }

  // ------------------------------------------------------------------ 截图标号与遮盖
  function mark(ids, redact, boxes) {
    unmark();
    var host = document.createElement('div');
    host.id = MARKS;
    host.style.cssText = 'position:fixed;left:0;top:0;width:0;height:0;z-index:2147483646;pointer-events:none';
    var n = 0;
    (ids || []).forEach(function (id) {
      var el = byId(id);
      if (!el || !visible(el)) return;
      var rc = rectOf(el);
      if (!inView(rc)) return;
      var b = document.createElement('div');
      b.style.cssText = 'position:fixed;border:2px solid #ff6a00;border-radius:3px;box-sizing:border-box;left:' + (rc.x - 2) + 'px;top:' + (rc.y - 2) + 'px;width:' + (rc.w + 4) + 'px;height:' + (rc.h + 4) + 'px';
      var l = document.createElement('div');
      l.textContent = id;
      l.style.cssText = 'position:fixed;background:#ff6a00;color:#fff;font:bold 11px/14px monospace;padding:0 3px;border-radius:3px;left:' + Math.max(0, rc.x - 2) + 'px;top:' + Math.max(0, rc.y - 15) + 'px';
      host.appendChild(b); host.appendChild(l); n++;
    });
    (boxes || []).forEach(function (b) { // 视觉点选用的“V 编号”框（visualScan 找到的位置，不一定是程序认识的控件）
      var bb = document.createElement('div');
      bb.style.cssText = 'position:fixed;border:2px solid #0a7cff;border-radius:3px;box-sizing:border-box;left:' + (b.x - 2) + 'px;top:' + (b.y - 2) + 'px;width:' + (b.w + 4) + 'px;height:' + (b.h + 4) + 'px';
      var bl = document.createElement('div');
      bl.textContent = 'V' + b.n;
      bl.style.cssText = 'position:fixed;background:#0a7cff;color:#fff;font:bold 11px/14px monospace;padding:0 3px;border-radius:3px;left:' + Math.max(0, b.x + b.w - 2) + 'px;top:' + Math.max(0, b.y - 2) + 'px';
      host.appendChild(bb); host.appendChild(bl); n++;
    });
    var r = 0;
    (redact || []).forEach(function (v) {
      v = String(v || '');
      if (v.length < 4) return;
      allDocs().forEach(function (d) {
        qa(d.doc, 'input,textarea').forEach(function (inp) {
          if (inp.value && inp.value.indexOf(v) >= 0 && visible(inp)) { cover(rectOf(inp)); }
        });
        var tw = d.doc.createTreeWalker(d.doc.body || d.doc.documentElement, NodeFilter.SHOW_TEXT, null);
        var node, guard = 0;
        while ((node = tw.nextNode()) && guard++ < 20000) {
          var idx = node.nodeValue.indexOf(v);
          if (idx < 0 || ours(node.parentElement)) continue;
          try {
            var range = d.doc.createRange(); range.setStart(node, idx); range.setEnd(node, idx + v.length);
            var rr = range.getBoundingClientRect();
            if (rr.width > 0) cover({x: rr.left + d.ox, y: rr.top + d.oy, w: rr.width, h: rr.height});
          } catch (e) {}
        }
      });
    });
    function cover(rc) {
      if (!inView(rc)) return;
      var c = document.createElement('div');
      c.style.cssText = 'position:fixed;background:#222;left:' + rc.x + 'px;top:' + rc.y + 'px;width:' + rc.w + 'px;height:' + rc.h + 'px';
      host.appendChild(c); r++;
    }
    document.documentElement.appendChild(host);
    return {marked: n, redacted: r};
  }
  function unmark() { var h = document.getElementById(MARKS); if (h) h.remove(); return true; }

  // ------------------------------------------------------------------ 右下角状态条（Shadow DOM，不受页面样式影响）
  function overlay(st) {
    var host = document.getElementById(HOST);
    if (!st || st.hide) { if (host) host.style.display = st && st.hide === 'tmp' ? 'none' : (st && st.hide ? 'none' : ''); if (!st || st.hide !== 'tmp') { if (host && !st) host.remove(); } return true; }
    if (!host) {
      host = document.createElement('div');
      host.id = HOST;
      host.style.cssText = 'position:fixed;right:14px;bottom:14px;z-index:2147483647;all:initial;position:fixed;right:14px;bottom:14px;z-index:2147483647';
      var root = host.attachShadow ? host.attachShadow({mode: 'open'}) : host;
      root.innerHTML = '<style>.b{font:13px/1.5 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#12362b;color:#fff;border-radius:10px;padding:9px 12px;box-shadow:0 6px 20px rgba(0,0,0,.25);max-width:340px}' +
        '.t{font-weight:600;margin-bottom:3px}.m{color:#cfe5da;white-space:pre-wrap;word-break:break-all}.r{margin-top:7px;display:flex;gap:6px;flex-wrap:wrap}' +
        'button{font:inherit;border:1px solid #5c8f7b;background:#1d4d3c;color:#fff;border-radius:6px;padding:3px 10px;cursor:pointer}button.p{background:#f0b429;border-color:#f0b429;color:#2a1d00;font-weight:600}' +
        '.w .b{background:#5a3a00}.x{float:right;cursor:pointer;color:#cfe5da;margin-left:8px}</style><div class="wrap"><div class="b"><span class="x" data-c="min">–</span><div class="t"></div><div class="m"></div><div class="r"></div></div></div>';
      root.addEventListener('click', function (e) {
        var b = e.target.closest('[data-c]');
        if (!b) return;
        var c = b.getAttribute('data-c');
        if (c === 'min') { var m = root.querySelector('.m'), r = root.querySelector('.r'); var hid = m.style.display === 'none'; m.style.display = r.style.display = hid ? '' : 'none'; return; }
        if (typeof window.__tdAFBinding === 'function') window.__tdAFBinding(JSON.stringify({cmd: c}));
      });
      document.documentElement.appendChild(host);
    }
    host.style.display = '';
    var r2 = host.shadowRoot || host;
    r2.querySelector('.wrap').className = 'wrap' + (st.warn ? ' w' : '');
    r2.querySelector('.t').textContent = st.title || '网申助手';
    r2.querySelector('.m').textContent = st.msg || '';
    r2.querySelector('.r').innerHTML = (st.buttons || []).map(function (b) { return '<button data-c="' + b[0] + '"' + (b[2] ? ' class="p"' : '') + '>' + String(b[1]).replace(/</g, '&lt;') + '</button>'; }).join('');
    return true;
  }

  // ------------------------------------------------------------------ 记录人工演示（暂停时用户自己怎么做的）
  function describe(el) {
    if (!el || el.nodeType !== 1) return {};
    var p = null, pops = popups();
    for (var i = 0; i < pops.length; i++) if (pops[i].el.contains(el)) p = pops[i];
    var d = dialogs().filter(function (x) { return x.el.contains(el); }).pop();
    var w = closest(el, WRAP_SEL, 6);
    return {id: idOf(el), tag: el.tagName.toLowerCase(), text: short(text(el) || attr(el, 'value') || attr(el, 'placeholder'), 30),
      cls: cls(el).split(/\s+/).filter(function (c) { return c && !/^is-|hover|active|focus/.test(c); }).slice(0, 3).join('.'),
      in: p ? p.kind + '-popup' : d ? 'dialog:' + d.title : w ? 'widget:' + (widget(q(w, 'input') || w) || {}).w : 'page',
      icon: iconHint(el)};
  }
  function recStart() {
    if (S.rec) recStop();
    S.rec = {ev: [], t0: Date.now()};
    var h = function (e) {
      if (!S.rec || ours(e.target)) return;
      var tgt = e.target.nodeType === 1 ? e.target : e.target.parentElement;
      if (e.type === 'click') S.rec.ev.push({type: 'click', at: Date.now() - S.rec.t0, el: describe(tgt)});
      else if (e.type === 'change' || e.type === 'input') {
        var last = S.rec.ev[S.rec.ev.length - 1];
        var rec = {type: 'input', at: Date.now() - S.rec.t0, el: describe(tgt), v: short(tgt.value, 60)};
        if (last && last.type === 'input' && last.el.id === rec.el.id) S.rec.ev[S.rec.ev.length - 1] = rec; else S.rec.ev.push(rec);
      } else if (e.type === 'keydown' && /^(Enter|Tab|Escape|ArrowDown|ArrowUp)$/.test(e.key)) S.rec.ev.push({type: 'key', at: Date.now() - S.rec.t0, key: e.key, el: describe(tgt)});
      if (S.rec.ev.length > 60) S.rec.ev.shift();
    };
    S.rec.h = h;
    ['click', 'change', 'input', 'keydown'].forEach(function (t) { document.addEventListener(t, h, true); });
    return true;
  }
  function recStop() {
    if (!S.rec) return [];
    var h = S.rec.h, ev = S.rec.ev;
    ['click', 'change', 'input', 'keydown'].forEach(function (t) { document.removeEventListener(t, h, true); });
    S.rec = null;
    return ev;
  }
  function pageState() {
    return {doc: S.doc, url: location.href, title: short(document.title, 80), vis: document.visibilityState, focus: document.hasFocus(), ready: document.readyState};
  }

  window.__tdAF = {
    version: VERSION, snapshot: snapshot, seed: seed, moved: moved, prep: prep, focusInput: focusInput, val: val, errOf: errOf, setNative: setNative, commit: commit,
    armOpen: armOpen, opened: opened, confirmPanel: confirmPanel, confirmRow: confirmRow, popupOk: popupOk, scrollPopup: scrollPopup, blankPoint: blankPoint,
    selectNative: selectNative, pick: pick, visualScan: visualScan, findText: findText, popupSearch: popupSearch, anyPopup: anyPopup, datePanel: datePanel,
    choices: choices, pickRow: pickRow, dialogInput: dialogInput, dialogChoices: dialogChoices, dialogOpen: dialogOpen, describeId: describeId, popupInfo: popupInfo,
    settle: settle, mark: mark, unmark: unmark, overlay: overlay, recStart: recStart, recStop: recStop, pageState: pageState,
    _dbg: {widget: widget, labelInfo: labelInfo, valueOf: valueOf, closest: closest}, bestMatch: bestMatch, msgs: function (since) { return S.msgs.filter(function (m) { return m.ts > (since || 0); }); }
  };
  watchMessages();
  return 'installed';
})();
