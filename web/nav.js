// 所有页面共用：顶部导航、统一的请求函数、等待动画和 AI 实时文字、隐私脱敏的横条与警告。
// 对外只有一个对象 window.TD；各页面不要自己写 fetch，统一用 TD.post()。
(function(){
  'use strict';
  var ITEMS = [['/hub', '首页'], ['/', '岗位库'], ['/finder', 'AI找工作'], ['/batch', '网申助手'], ['/resume', '我的简历'],
    ['/tools#recruit', '招聘信息识别'], ['/tools#exam', '笔面试日历'], ['/tools#settings', 'AI 设置']];
  function esc(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){ return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); }
  function el(tag, cls, html){ var e = document.createElement(tag); if(cls) e.className = cls; if(html != null) e.innerHTML = html; return e; }
  function ready(fn){ if(document.body) fn(); else document.addEventListener('DOMContentLoaded', fn); }

  // ================================================================ 等待
  // 会让人等的操作：名称、平时大约几秒（只用来估计进度条）、是不是 AI。没列出来的操作只有页面顶端的细进度条。
  var WAITS = {
    '/api/ai/test': ['测试 AI 能不能用', 8, 1], '/api/ai/models': ['读取可用的模型', 4], '/api/ai/eval': ['AI 正在读这个岗位', 40, 1],
    '/api/intake/recruit': ['识别招聘信息', 60, 1], '/api/intake/qr': ['识别二维码', 6],
    '/api/exam/extract': ['识别笔面试通知', 35, 1], '/api/exam/progress-suggest': ['在岗位库里找对应的岗位', 20, 1], '/api/exam/eml': ['读取邮件', 3],
    '/api/exam/calendar': ['写入 iCloud 日历', 8], '/api/exam/calendar-status': ['检查 iCloud 日历', 5],
    '/api/resume/extract': ['读取简历文件', 4], '/api/resume/organize': ['AI 正在整理简历', 70, 1],
    '/api/autofill/browser-open': ['打开专用浏览器', 5], '/api/autofill/batch-open': ['打开窗口', 10], '/api/autofill/sup-test': ['测试监督者', 8, 1],
    '/api/import/apply': ['备份、写入并核对', 4], '/api/archive/plan': ['找可以清退的岗位', 3]
  };
  var waits = [], timer = null, polling = false;
  function newId(){ return 'w' + Date.now().toString(36) + Math.floor(Math.random() * 1e6).toString(36); }
  function dock(){
    var host = document.querySelector('dialog[open]') || document.body, d = document.getElementById('tdWait');
    if(!d){ d = el('div'); d.id = 'tdWait'; d.setAttribute('role', 'status'); d.setAttribute('aria-live', 'off'); }
    if(d.parentNode !== host) host.appendChild(d);
    return d;
  }
  // 开始一次等待。返回 {id, done()}；id 作为 X-Live-Id 发给服务端，就能取到 AI 正在写的文字。
  function wait(title, eta, ai){
    var w = {id: newId(), title: title, eta: eta || 10, ai: !!ai, t0: Date.now(), live: null, box: null};
    waits.push(w);
    if(!timer) timer = setInterval(tick, 1000);
    setTimeout(function(){ if(waits.indexOf(w) >= 0){ show(w); tick(); } }, 450);   // 很快就完的不闪一下
    return {id: w.id, done: function(){
      var i = waits.indexOf(w); if(i >= 0) waits.splice(i, 1);
      if(w.box){ w.box.querySelector('.td-bar i').style.width = '100%'; setTimeout(function(){ w.box.remove(); }, 380); }
      if(!waits.length && timer){ clearInterval(timer); timer = null; }
    }};
  }
  function show(w){
    if(w.box) return;
    w.box = el('div', 'td-w', '<div class="hd"><i class="td-spin"></i><b>' + esc(w.title) + '</b><small></small></div><div class="td-bar"><i></i></div><div class="ph"></div>' +
      '<pre class="th" hidden aria-label="AI 的思考"></pre><pre class="an" hidden aria-label="AI 的回答"></pre>');
    dock().appendChild(w.box);
  }
  function put(pre, text, more){
    if(pre.hidden !== !text) pre.hidden = !text;
    var end = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 12;
    if(text) pre.textContent = (more ? '…' : '') + text;
    if(end) pre.scrollTop = pre.scrollHeight;
  }
  function draw(w){
    if(!w.box) return;
    dock();
    var s = (Date.now() - w.t0) / 1000, e = w.live;
    // 走得越久越慢，永远不会自己走满：只是估计，做完才到 100%
    w.box.querySelector('.td-bar i').style.width = Math.min(96, 100 * (1 - Math.exp(-1.5 * s / w.eta))).toFixed(1) + '%';
    w.box.querySelector('small').textContent = Math.round(s) + ' 秒';
    var ph = e ? e.phase + (e.model ? ' · ' + e.model : '') + (e.state === 'running' && e.idle >= 20 ? ' · 已经 ' + e.idle + ' 秒没有新内容，可能在排队' : '') : s > w.eta * 2.5 ? '比平时久一些，还在进行' : '通常约 ' + w.eta + ' 秒';
    w.box.querySelector('.ph').textContent = ph;
    if(e){ put(w.box.querySelector('.th'), e.think, e.think_n > (e.think || '').length); put(w.box.querySelector('.an'), e.answer, e.answer_n > (e.answer || '').length); }
  }
  function tick(){
    var ids = waits.filter(function(w){ return w.ai && w.box; }).map(function(w){ return w.id; });
    waits.forEach(draw);
    if(!ids.length || polling) return;
    polling = true;
    raw('/api/ai/live', {ids: ids}).then(function(j){ waits.forEach(function(w){ if(j.live && j.live[w.id]){ w.live = j.live[w.id]; draw(w); } }); }, function(){}).then(function(){ polling = false; });
  }
  // 顶端细进度条：任何请求超过半秒就出现
  var busyN = 0, load = el('div', '', '<i></i>'); load.id = 'tdLoad'; load.setAttribute('aria-hidden', 'true');
  function busy(on){ busyN += on ? 1 : -1; load.classList.toggle('on', busyN > 0); }

  // ================================================================ 请求
  function raw(path, body, headers){
    var h = {'Content-Type': 'application/json', 'X-Toudi-Request': '1'};
    Object.keys(headers || {}).forEach(function(k){ h[k] = headers[k]; });
    return fetch(path, {method: 'POST', headers: h, body: JSON.stringify(body || {})}).then(function(r){
      return r.json().catch(function(){ return {}; }).then(function(j){
        if(r.ok) return j;
        var err = Error(j.message || ('请求失败（' + r.status + '）'));
        err.status = r.status; err.data = j;
        throw err;
      });
    }, function(){ throw Error('连不上本机程序。启动它的终端窗口是不是关掉了？重新双击 start_mac.command 就好。'); });
  }
  var QUIET = /\/(live|state|batch-state|browser|status)$/;   // 页面自己定时来取的，不显示进度
  function post(path, body, opts){
    opts = opts || {};
    var cfg = opts.wait === false ? null : opts.wait || WAITS[path], w = cfg ? wait(cfg[0], cfg[1], cfg[2]) : null, on = false, t = null;
    if(!w && !QUIET.test(path)) t = setTimeout(function(){ on = true; busy(true); }, 500);
    function end(){ if(w) w.done(); clearTimeout(t); if(on) busy(false); }
    return raw(path, body, w && cfg[2] ? {'X-Live-Id': w.id} : null).then(function(j){ end(); return j; }, function(e){
      end();
      if(e.status !== 409 || !e.data || e.data.error !== 'privacy' || opts.again) throw e;
      return gate(e.data.privacy).then(function(ok){
        if(!ok) throw Error('没有开始：你取消了。');
        return post(path, body, Object.assign({}, opts, {again: true}));
      });
    });
  }

  // ================================================================ 隐私脱敏
  var P = null, subs = [], bar = null, asking = null;
  var WHAT = '证件号、手机号、邮箱、住址、学号、家人和证明人的电话';
  function setP(p){ P = p; drawPriv(); subs.forEach(function(f){ f(p); }); return p; }
  function loadP(){ return raw('/api/privacy/status', {}).then(setP, function(){}); }
  function drawPriv(){
    if(!bar) return;
    var old = document.getElementById('tdPriv'); if(old) old.remove();
    if(!P || P.mask) return;
    var days = Math.ceil(P.snooze_left / 86400);
    var b = el('div', '', '<span><b>隐私脱敏已关闭。</b>填网申时，' + WHAT + '会原样发给 AI 服务商。' + (days ? '全屏提醒已暂停，还剩 ' + days + ' 天。' : '') + '</span><button type="button">恢复脱敏</button>');
    b.id = 'tdPriv'; b.setAttribute('role', 'alert');
    b.querySelector('button').onclick = restore;
    bar.parentNode.insertBefore(b, bar.nextSibling);
  }
  function restore(){ return raw('/api/privacy/on', {}).then(setP); }
  // 弹一个盖住全屏的警告。build(box, close)；关掉时 Promise 得到 close 的参数
  function overlay(cls, build){
    return new Promise(function(ok){
      var m = el('div', 'td-warn ' + (cls || '')), b = el('div', 'bx'), before = document.activeElement;
      m.setAttribute('role', 'alertdialog'); m.setAttribute('aria-modal', 'true'); m.appendChild(b);
      function close(v){ document.removeEventListener('keydown', key, true); m.remove(); if(before && before.focus) before.focus(); ok(v); }
      function key(e){
        if(e.key === 'Escape'){ e.preventDefault(); e.stopPropagation(); return close(false); }
        if(e.key !== 'Tab') return;
        var f = b.querySelectorAll('button:not(:disabled),input'), i = Array.prototype.indexOf.call(f, document.activeElement);
        if(i < 0 || (!e.shiftKey && i === f.length - 1) || (e.shiftKey && i === 0)){ e.preventDefault(); f[e.shiftKey ? f.length - 1 : 0].focus(); }
      }
      build(b, close);
      document.addEventListener('keydown', key, true);
      (document.querySelector('dialog[open]') || document.body).appendChild(m);
      var first = b.querySelector('input,button'); if(first) first.focus();
    });
  }
  function typed(b, phrase, path, close, value){   // 必须亲手输入那句话，按钮才亮
    var i = b.querySelector('input'), go = b.querySelector('[data-go]'), er = b.querySelector('.er');
    i.onpaste = i.ondrop = function(e){ e.preventDefault(); er.textContent = '请亲手输入，不能粘贴。'; };
    i.oninput = function(){ go.disabled = i.value.replace(/[\s，,。.！!]/g, '') !== phrase; er.textContent = ''; };
    go.disabled = true;
    go.onclick = function(){ go.disabled = true; raw(path, {phrase: i.value}).then(function(p){ setP(p); close(value); }, function(e){ er.textContent = e.message; go.disabled = false; }); };
    b.querySelector('[data-no]').onclick = function(){ close(false); };
  }
  // 第一道：关闭脱敏之前
  function turnOff(){
    return raw('/api/privacy/status', {}).then(setP).then(function(p){
      if(!p.mask) return true;
      return overlay('soft', function(b, close){
        b.innerHTML = '<h2>确定要关闭隐私脱敏吗？</h2><p>现在，' + WHAT + '在发给 AI 之前会换成占位符，截图里也会涂黑，真实内容只在你的电脑上填进网页。</p>' +
          '<p>关闭以后：</p><ul><li>这些内容会<b>原样发给你选的 AI 服务商</b>，用中转站的话，中转站也能看到。</li><li>发出去就收不回来，对方怎么保存、保存多久，这个程序管不了。</li><li>简历里写的家人、证明人的信息也会一起发出去，他们并没有同意过。</li></ul>' +
          '<p>多数网申用不着关闭。只是某一格填不好的话，自己动手填那一格更安全。</p>' +
          '<p>坚持要关，请输入：<span class="ph">' + esc(p.off_phrase) + '</span></p><input type="text" autocomplete="off" aria-label="输入确认的话"><div class="er" role="alert"></div>' +
          '<div class="ac"><button type="button" class="go" data-no>保持脱敏</button><button type="button" class="risk" data-go>关闭脱敏</button></div>';
        typed(b, p.off_phrase, '/api/privacy/off', close, true);
      });
    });
  }
  // 第二道：关着脱敏开始填写时，每次全屏警告；满一周后恢复的那次也走这里
  function warnEach(p){
    return overlay('', function(b, close){
      b.innerHTML = '<h2>隐私脱敏是关着的，这次填写会把真实信息发给 AI</h2>' + (p.need === 'weekly' ? '<p><b>距离你上次选择“一周内不再提醒”已满 7 天，所以再确认一次。</b></p>' : '') +
        '<p>会原样发出去的包括：' + WHAT + '，以及页面截图里能看到的一切。</p><p>建议先恢复脱敏，再开始填写。</p><div class="er" role="alert"></div>' +
        '<div class="ac"><button type="button" class="go" data-a="on">恢复脱敏，再开始</button><button type="button" class="risk" data-a="ack">我知道风险，继续这次</button><button type="button" data-a="week">一周内不再提醒</button><button type="button" data-a="no">先不填了</button></div>';
      b.querySelector('.ac').onclick = function(e){
        var a = e.target.getAttribute('data-a'); if(!a) return;
        if(a === 'no') return close(false);
        if(a === 'week') return close('week');
        raw('/api/privacy/' + a, {}).then(function(q){ setP(q); close(true); }, function(err){ b.querySelector('.er').textContent = err.message; });
      };
    }).then(function(v){ return v === 'week' ? warnWeek(p) : v; });
  }
  // 第三道：想一周不再提醒
  function warnWeek(p){
    return overlay('', function(b, close){
      b.innerHTML = '<h2>最后确认：接下来 7 天不再提醒你</h2><p>这 7 天里，每一次填写都会<b>直接</b>把真实的' + WHAT + '发给 AI，开始之前不会再问你。</p>' +
        '<ul><li>页面顶部会一直有红色横条，点“恢复脱敏”随时可以恢复。</li><li>满 7 天后，全屏警告会自动回来一次。</li></ul>' +
        '<p>确定的话，请输入：<span class="ph">' + esc(p.snooze_phrase) + '</span></p><input type="text" autocomplete="off" aria-label="输入确认的话"><div class="er" role="alert"></div>' +
        '<div class="ac"><button type="button" class="go" data-no>返回</button><button type="button" class="risk" data-go>7 天内不再提醒，继续</button></div>';
      typed(b, p.snooze_phrase, '/api/privacy/snooze', close, true);
    }).then(function(v){ return v || warnEach(p); });
  }
  function gate(p){   // 几份同时开始时只弹一次
    setP(p);
    if(!asking) asking = warnEach(p).then(function(v){ asking = null; return v; }, function(e){ asking = null; throw e; });
    return asking;
  }
  // 设置页里的开关卡片
  function privacyCard(host){
    function show(p){
      if(!p) return;
      host.innerHTML = p.mask
        ? '<b>隐私脱敏：已打开</b><p>' + WHAT + '在发给 AI 之前会换成占位符，截图里涂黑，真实内容只在这台电脑上填进网页。</p><button type="button" class="small">关闭脱敏…</button>'
        : '<div class="td-warnbox"><b>隐私脱敏：已关闭' + (p.off_at ? '（' + esc(p.off_at) + '）' : '') + '</b><br>' + WHAT + '会原样发给 AI 服务商。</div><button type="button" class="primary">恢复脱敏</button>';
      host.querySelector('button').onclick = p.mask ? turnOff : restore;
    }
    subs.push(show); show(P);
  }

  // ================================================================ 导航栏
  var LABEL = {auto: '跟随系统', light: '白天', dark: '黑夜'};
  function button(id, text, title){ var b = el('button'); b.type = 'button'; b.id = id; b.textContent = text; b.title = title; return b; }
  function here(){ return (location.pathname === '/autofill' ? '/batch' : location.pathname) + (location.pathname === '/tools' ? location.hash || '#recruit' : ''); }
  function mark(){
    bar.querySelectorAll('a[data-nav]').forEach(function(a){
      if(a.dataset.nav === here()){ a.setAttribute('aria-current', 'page'); a.scrollIntoView({block: 'nearest', inline: 'nearest'}); } else a.removeAttribute('aria-current');
    });
  }
  function build(){
    bar = el('div'); bar.id = 'tdnav'; bar.setAttribute('role', 'navigation'); bar.setAttribute('aria-label', '主导航');
    bar.innerHTML = '<a class="td-brand" href="/hub"><span class="td-mark"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.6 11.2 20.4 3.4c.8-.3 1.5.4 1.2 1.2l-7.8 17.8c-.4.8-1.5.7-1.8-.1L9.8 15l-7.3-2.1c-.8-.3-.8-1.4.1-1.7z"/></svg></span><span>投递台</span></a>' +
      '<div class="td-links">' + ITEMS.map(function(i){ return '<a href="' + i[0] + '" data-nav="' + i[0] + '">' + i[1] + '</a>'; }).join('') + '</div><div class="td-right"></div>';
    var right = bar.querySelector('.td-right'), T = window.TD_THEME, t = button('tdThemeBtn', LABEL[T.get()], '切换外观：跟随系统、白天、黑夜');
    t.onclick = function(){ T.set({auto: 'light', light: 'dark', dark: 'auto'}[T.get()]); t.textContent = LABEL[T.get()]; };
    right.appendChild(t);
    if(!/Chrome\//.test(navigator.userAgent)){
      var c = button('tdOpenChrome', '用 Chrome 打开', '在 Google Chrome 里打开当前页面。还没写入的草稿存在现在这个浏览器里，不会跟过去。');
      c.onclick = function(){
        c.disabled = true;
        raw('/api/ai/open-in', {browser: 'chrome', page: location.pathname === '/tools' ? here() : location.pathname}).then(function(j){ c.textContent = j.ok ? '已在 Chrome 打开' : '没能打开 Chrome'; }, function(){ c.textContent = '没能打开 Chrome'; })
          .then(function(){ setTimeout(function(){ c.textContent = '用 Chrome 打开'; c.disabled = false; }, 4000); });
      };
      right.appendChild(c);
    }
    document.body.insertBefore(bar, document.body.firstChild);
    document.body.appendChild(load);
    mark(); loadP();
  }
  ready(build);
  window.addEventListener('hashchange', function(){ if(bar) mark(); });
  document.addEventListener('visibilitychange', function(){ if(!document.hidden && bar) loadP(); });   // 别的页面可能刚改过开关

  window.TD = {post: post, wait: wait, esc: esc, privacy: {card: privacyCard, off: turnOff, on: restore, get: function(){ return P; }}};
})();
