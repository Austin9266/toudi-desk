/* AI找工作 · 高校就业网深挖：注入到就业网页面里的脚本（window.__tdCS）。
 *
 * 只读页面、不发网络请求、不填表、不提交。唯一的“动作”是点翻页按钮（下一页 / 数字页码），
 * 并且按钮文字必须像翻页（PAGER_RE），危险词（DANGER_RE，与网申助手同源）一律不点。
 * 不依赖任何框架，可以原样放进浏览器插件的 content script 里用。
 *
 *   links()            页面上所有链接（含隐藏的下拉菜单），给 Python 打分找“招聘信息”列表页
 *   domList(limit)     没有数据接口时，从页面结构里找“重复出现、带日期的一组链接”当列表
 *   hrefFor(titles)    按标题文字在页面里找对应链接（数据接口里没给详情网址时用来学网址模板）
 *   hasText(titles)    这些标题有几个出现在页面上（判断哪个接口是这页列表的数据）
 *   pager()            翻页信息：当前页、有没有下一页
 *   next()             点“下一页”（或当前页码 + 1），返回点了什么
 *   mainText(max)      详情页正文（最大的文字块）
 */
(function () {
  if (window.__tdCS && window.__tdCS.v >= 1) return;
  var DANGER_RE = /(提交|投递|确认申请|申请职位|立即申请|确认投递|报名|发送|获取验证码|验证码|退出登录|注销|登录|注册|删除|收藏|submit|apply|login|logout|delete)/i;
  var PAGER_RE = /^(下一页|下页|后一页|next|›|»|>|>>|next\s*page)$/i;
  var DATE_RE = /(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})/;

  function norm(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }
  function key(s) { return norm(s).replace(/[\s【】\[\]「」“”"'·,，。:：|｜()（）\-—_]/g, '').toLowerCase(); }
  function abs(h) { try { return new URL(h, location.href).href; } catch (e) { return ''; } }
  function visible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    var r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    var cs = getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.display !== 'none';
  }
  function menuPath(a) {   // 链接所在的菜单路径，比如“学生 > 就业信息 > 招聘信息”
    var out = [], el = a.parentElement, n = 0;
    while (el && el !== document.body && n < 8) {
      if (el.tagName === 'LI') {
        var head = el.querySelector(':scope > a, :scope > span, :scope > div > a');
        if (head && head !== a) { var t = norm(head.textContent).slice(0, 12); if (t && out.indexOf(t) < 0) out.unshift(t); }
      }
      el = el.parentElement; n++;
    }
    return out.join(' > ');
  }

  function links() {
    var out = [], seen = {};
    var as = document.querySelectorAll('a[href], [onclick*="location"], [data-href], [data-url]');
    for (var i = 0; i < as.length && out.length < 800; i++) {
      var a = as[i];
      var raw = a.getAttribute('href') || a.getAttribute('data-href') || a.getAttribute('data-url') || '';
      if (!raw) { var m = (a.getAttribute('onclick') || '').match(/location(?:\.href)?\s*=\s*['"]([^'"]+)['"]/); raw = m ? m[1] : ''; }
      if (!raw || /^(javascript:|#|mailto:|tel:)/i.test(raw.trim())) continue;
      var href = abs(raw);
      if (!/^https?:/i.test(href)) continue;
      var text = norm(a.textContent || a.getAttribute('title') || '').slice(0, 40);
      var k = href + '|' + text;
      if (seen[k]) continue;
      seen[k] = 1;
      out.push({ text: text, title: norm(a.getAttribute('title') || '').slice(0, 40), href: href, menu: menuPath(a), vis: visible(a) });
    }
    return out;
  }

  // ---- 没有数据接口时：找“重复出现的一组链接”
  function rowOf(a) {   // 链接所在的“行”：往上找到 li / tr / dd / 兄弟元素结构相同的块
    var el = a;
    for (var n = 0; n < 6 && el.parentElement; n++) {
      var p = el.parentElement;
      if (/^(LI|TR|DD|DT|ARTICLE)$/.test(el.tagName)) return el;
      var same = 0;
      for (var c = p.firstElementChild; c; c = c.nextElementSibling) if (c.tagName === el.tagName && c.className === el.className) same++;
      if (same >= 3 && el !== a) return el;
      el = p;
    }
    return a;
  }
  function domList(limit) {
    limit = limit || 80;
    var groups = new Map();
    var as = document.querySelectorAll('a[href]');
    for (var i = 0; i < as.length; i++) {
      var a = as[i];
      var text = norm(a.getAttribute('title') || a.textContent);
      if (text.length < 6 || text.length > 140) continue;
      if (/^(javascript:|#)/i.test(a.getAttribute('href') || '') && !a.onclick) continue;
      var row = rowOf(a);
      var box = row.parentElement;
      if (!box) continue;
      var sig = box.tagName + '.' + box.className + '>' + row.tagName + '.' + row.className;
      var g = groups.get(box);
      if (!g) { g = { sig: sig, rows: [], dated: 0 }; groups.set(box, g); }
      if (g.rows.some(function (r) { return r.row === row; })) continue;
      var rt = norm(row.textContent);
      var dm = rt.match(DATE_RE);
      if (dm) g.dated++;
      g.rows.push({ row: row, title: text, href: abs(a.getAttribute('href')), date: dm ? dm[0] : '', extra: rt.replace(text, '').slice(0, 160) });
    }
    var best = null, bestScore = 0;
    groups.forEach(function (g) {
      if (g.rows.length < 3) return;
      var score = g.rows.length + g.dated * 2;
      if (/nav|menu|footer|header|link|friend/i.test(g.sig)) score -= 8;
      if (score > bestScore) { bestScore = score; best = g; }
    });
    if (!best) return { items: [], score: 0 };
    return {
      score: bestScore, dated: best.dated, sig: best.sig.slice(0, 120),
      items: best.rows.slice(0, limit).map(function (r) { return { title: r.title, href: r.href, date: r.date, extra: r.extra }; })
    };
  }

  function hrefFor(titles) {
    var as = document.querySelectorAll('a'), idx = {};
    for (var i = 0; i < as.length; i++) {
      var k = key(as[i].getAttribute('title') || as[i].textContent);
      if (k && !idx[k]) idx[k] = as[i];
    }
    return (titles || []).map(function (t) {
      var a = idx[key(t)];
      if (!a) return '';
      var h = a.getAttribute('href') || '';
      if (h && !/^(javascript:|#)/i.test(h)) return abs(h);
      var m = (a.getAttribute('onclick') || '').match(/['"]([^'"]*(?:\/|\.html?|\?)[^'"]*)['"]/);
      return m ? abs(m[1]) : '';
    });
  }

  function hasText(titles) {
    var body = key(document.body ? document.body.innerText : '');
    var n = 0;
    (titles || []).forEach(function (t) { var k = key(t).slice(0, 24); if (k.length >= 4 && body.indexOf(k) >= 0) n++; });
    return n;
  }

  function pagerCandidates() {
    var els = document.querySelectorAll('a, button, li, span, em, i');
    var nexts = [], nums = [];
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (el.children.length > 2) continue;
      var t = norm(el.textContent || el.getAttribute('title') || el.getAttribute('aria-label') || '');
      if (t.length > 12 || DANGER_RE.test(t)) continue;
      var cls = (el.className && el.className.baseVal === undefined ? el.className : '') + ' ' + (el.parentElement ? el.parentElement.className : '');
      var disabled = /disabled|unable|forbid/i.test(cls) || el.getAttribute('aria-disabled') === 'true' || el.disabled;
      if (PAGER_RE.test(t) || /btn-next|next-page|page-next|\bnext\b/i.test(el.className || '')) nexts.push({ el: el, disabled: disabled });
      else if (/^\d{1,4}$/.test(t)) nums.push({ el: el, n: +t, active: /active|current|cur\b|on\b|selected/i.test(cls) || el.tagName === 'EM' && !el.closest('a') });
    }
    return { nexts: nexts.filter(function (x) { return visible(x.el); }), nums: nums.filter(function (x) { return visible(x.el); }) };
  }
  function pager() {
    var c = pagerCandidates();
    var cur = c.nums.filter(function (x) { return x.active; })[0];
    var max = c.nums.reduce(function (m, x) { return Math.max(m, x.n); }, 0);
    return { current: cur ? cur.n : 0, max: max, hasNext: c.nexts.some(function (x) { return !x.disabled; }), nexts: c.nexts.length };
  }
  function clickEl(el) {
    var target = el.closest('a, button') || el;
    target.scrollIntoView({ block: 'center' });
    target.click();
    return norm(target.textContent).slice(0, 12) || target.tagName;
  }
  function next() {
    var c = pagerCandidates();
    var n = c.nexts.filter(function (x) { return !x.disabled; });
    if (n.length) return { clicked: clickEl(n[n.length - 1].el), how: 'next' };
    var cur = c.nums.filter(function (x) { return x.active; })[0];
    if (cur) {
      var want = c.nums.filter(function (x) { return x.n === cur.n + 1; })[0];
      if (want) return { clicked: clickEl(want.el), how: 'number' };
    }
    return { clicked: '', how: '' };
  }

  function mainText(max) {
    max = max || 8000;
    var best = document.body, bestLen = 0;
    var cands = document.querySelectorAll('article, main, [class*=content], [class*=detail], [class*=article], [id*=content], [id*=detail], td, div');
    for (var i = 0; i < cands.length; i++) {
      var el = cands[i];
      var t = el.innerText || '';
      if (t.length < 200) continue;
      var linkText = 0;
      var as = el.querySelectorAll('a');
      for (var j = 0; j < as.length && j < 400; j++) linkText += (as[j].innerText || '').length;
      var score = t.length - linkText * 2;
      if (score > bestLen || (score === bestLen && best.contains(el))) { bestLen = score; best = el; }
    }
    if (bestLen < 300) best = document.body;
    return { title: norm(document.title), url: location.href, text: (best.innerText || '').replace(/\n{3,}/g, '\n\n').trim().slice(0, max) };
  }

  window.__tdCS = { v: 1, links: links, domList: domList, hrefFor: hrefFor, hasText: hasText, pager: pager, next: next, mainText: mainText };
})();
