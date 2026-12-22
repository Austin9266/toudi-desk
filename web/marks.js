// 星标（想不想投）和闪电（紧不紧迫）的公用画法与编辑小窗：岗位库、网申助手共用。等级由 priority.py 算好，这里只管显示和保存。
(function(){
  'use strict';
  var STAR = {'三星': 3, '两星': 2, '一星': 1}, STAR_V = ['', '一星', '两星', '三星'], URG_V = ['', '一闪', '两闪', '三闪'];
  function esc(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
  var css = document.createElement('style');
  css.textContent =
    '.tk-stars{display:inline-flex;gap:0;vertical-align:-2px;white-space:nowrap}' +
    '.tk-stars button,html.td-tool body .tk-stars button{all:unset;cursor:pointer;padding:3px 1px;line-height:0;border-radius:4px;color:var(--star)}' +
    'html .tk-stars button:focus-visible,html .tk-flash:focus-visible{outline:2px solid var(--accent)!important;outline-offset:1px}' +
    '.tk-stars svg{width:17px;height:17px;fill:none;stroke:var(--line);stroke-width:1.6}.tk-stars .on svg{fill:var(--star);stroke:var(--star)}' +
    '.tk-stars:hover button svg{stroke:var(--star)}' +
    'button.tk-flash,html.td-tool body button.tk-flash{all:unset;cursor:pointer;display:inline-flex;align-items:center;padding:3px 2px;border-radius:5px;white-space:nowrap;line-height:0;vertical-align:-2px}' +
    '.tk-flash svg,.tk-f svg{width:13px;height:17px;stroke-width:1.5;stroke-linejoin:round}.tk-f{display:inline-flex;vertical-align:-4px}' +
    '.tk-u3 svg{fill:var(--red);stroke:var(--red)}.tk-u2 svg{fill:var(--amber);stroke:var(--amber)}.tk-u1 svg{fill:var(--muted);stroke:var(--muted)}' +
    '.tk-uh svg{fill:none;stroke:var(--amber);stroke-dasharray:2.6 2}.tk-u0{font-size:12px;color:var(--muted);line-height:17px!important}' +
    '.tk-hand{font-size:11px;color:var(--muted);margin-left:3px;line-height:17px}' +
    '#tkPop{position:absolute;z-index:80;width:330px;max-width:calc(100vw - 24px);background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:12px;box-shadow:var(--shadow-lg);padding:14px 16px;font-size:13.5px;line-height:1.5}' +
    '#tkPop b.t{display:block;font-size:14.5px;margin-bottom:2px}#tkPop .k{color:var(--muted);font-size:12.5px;margin:12px 0 5px}#tkPop .r{display:flex;gap:6px;flex-wrap:wrap;align-items:center}' +
    '#tkPop button.c{all:unset;cursor:pointer;border:1px solid var(--line);border-radius:8px;padding:4px 9px;font-size:13px;color:var(--ink)}#tkPop button.c:hover{border-color:var(--accent)}#tkPop button.c.on{border-color:var(--accent);background:var(--accent-soft)}#tkPop button.c:focus-visible{outline:2px solid var(--accent)}' +
    '#tkPop input{font:inherit;padding:5px 8px;border:1px solid var(--line);border-radius:8px;background:var(--panel2);color:var(--ink);min-width:0;flex:1}#tkPop .m{margin-top:9px;color:var(--red);font-size:12.5px}#tkPop .m:empty{display:none}';
  document.head.appendChild(css);
  var SV = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l2.7 5.7 6.2.8-4.6 4.3 1.2 6.2-5.5-3-5.5 3 1.2-6.2L3.1 9.5l6.2-.8z"/></svg>';
  var FV = '<svg viewBox="0 0 18 24" aria-hidden="true"><path d="M11 2L3 13.5h5L7 22l8-12h-5z"/></svg>';
  function rep(s, n){ return new Array(n + 1).join(s); }
  function starText(v){ return STAR[v] ? rep('★', STAR[v]) : v || '未标记'; }
  function stars(r){
    var n = STAR[r['意向']] || 0, id = esc(r['岗位ID']);
    return '<span class="tk-stars" role="group" aria-label="星标">' + [1, 2, 3].map(function(i){
      return '<button type="button" class="' + (i <= n ? 'on' : '') + '" data-tkstar="' + i + '" data-tkid="' + id + '" aria-label="标成' + STAR_V[i] + '" title="' + (i === n ? '再点一下取消星标' : '标成' + STAR_V[i]) + '">' + SV + '</button>'; }).join('') + '</span>';
  }
  function icons(n, solid){ return '<span class="tk-f ' + (solid ? 'tk-u' + n : 'tk-uh') + '">' + rep(FV, n) + '</span>'; }
  function urgText(u){ return !u ? '' : u.n === 0 ? '已过截止' : (u.solid ? '' : '虚') + ['', '一', '两', '三'][u.n] + '闪'; }
  function flash(r){
    var u = r._urg; if(!u) return '';
    var t = '紧迫程度：' + urgText(u) + '（' + u.why + '）。点开可以核对截止时间或手动改';
    return '<button type="button" class="tk-flash" data-tkedit="' + esc(r['岗位ID']) + '" title="' + esc(t) + '" aria-label="' + esc(t) + '">' +
      (u.n ? icons(u.n, u.solid) : '<span class="tk-u0">已截止</span>') + (u.manual ? '<span class="tk-hand">手动</span>' : '') + '</button>';
  }
  function post(path, body){ return window.TD.post(path, body); }
  function setStar(r, n){ return post('/api/library/batch-intent', {ids: [r['岗位ID']], intent: STAR[r['意向']] === n ? '' : STAR_V[n]}); }

  var pop = null, anchorEl = null;
  function close(){ if(pop){ pop.remove(); pop = null; if(anchorEl && anchorEl.isConnected) anchorEl.focus(); } }
  // done()：保存成功后由页面重新读数据
  function edit(anchor, r, done){
    close(); anchorEl = anchor;
    var id = r['岗位ID'], url = String(r['投递网址'] || '').trim(), web = /^https?:\/\//i.test(url), man = r['紧迫程度'] || '';
    pop = document.createElement('div'); pop.id = 'tkPop'; pop.setAttribute('role', 'dialog'); pop.setAttribute('aria-label', '核对截止时间和紧迫程度');
    pop.innerHTML = '<b class="t">' + esc(r['单位名称']) + '</b><span style="color:var(--ink2)">表里写的截止：' + esc(r['投递截止时间'] || '（空）') + '</span>' +
      '<div class="k">核对出的截止日期（保存后闪电自动变成正式等级）</div><div class="r"><input type="date" id="tkDate" aria-label="截止日期" value="' + (r._deadline_kind === 'date' ? esc(r._deadline) : '') + '"><button class="c" data-a="date">保存日期</button>' + (web ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">打开原网页</a>' : '') + '</div>' +
      '<div class="k">或者直接指定紧迫程度</div><div class="r">' + [['', '自动'], ['三闪', icons(3, true)], ['两闪', icons(2, true)], ['一闪', icons(1, true)]].map(function(x){
        return '<button class="c' + (man === x[0] ? ' on' : '') + '" data-u="' + x[0] + '" aria-label="' + (x[0] || '自动') + '">' + x[1] + '</button>'; }).join('') + '</div>' +
      '<div class="k">投递网址</div><div class="r"><input type="text" id="tkUrl" aria-label="投递网址" value="' + esc(url) + '"><button class="c" data-a="url">保存网址</button></div><div class="m" role="alert"></div>';
    document.body.appendChild(pop);
    var b = anchor.getBoundingClientRect(), h = pop.offsetHeight, w = pop.offsetWidth;
    var top = b.bottom + 6 + h > innerHeight && b.top - h - 6 > 0 ? b.top - h - 6 : b.bottom + 6;
    pop.style.top = (top + scrollY) + 'px'; pop.style.left = (Math.max(12, Math.min(b.left, innerWidth - w - 12)) + scrollX) + 'px';
    pop.querySelector('#tkDate').focus();
    pop.addEventListener('click', function(e){
      e.stopPropagation();
      var t = e.target.closest('button'); if(!t) return;
      var job, u = t.getAttribute('data-u'), a = t.getAttribute('data-a');
      if(u != null) job = post('/api/library/batch-urgency', {ids: [id], urgency: u});
      else if(a === 'date') job = post('/api/library/set-deadline', {id: id, date: pop.querySelector('#tkDate').value, old: r['投递截止时间'] || ''});
      else job = post('/api/library/set-url', {id: id, url: pop.querySelector('#tkUrl').value.trim(), old: r['投递网址'] || ''});
      var me = pop; t.disabled = true;
      job.then(function(){ if(pop === me) close(); done(); }, function(err){ t.disabled = false; me.querySelector('.m').textContent = err.message; });
    });
  }
  document.addEventListener('mousedown', function(e){ if(pop && !pop.contains(e.target)) { anchorEl = null; close(); } });
  document.addEventListener('keydown', function(e){ if(e.key === 'Escape' && pop){ e.stopPropagation(); close(); } }, true);
  window.TD_MARKS = {STAR: STAR, STAR_V: STAR_V, URG_V: URG_V, stars: stars, flash: flash, icons: icons, starText: starText, urgText: urgText, setStar: setStar, edit: edit, post: post, esc: esc};
})();
