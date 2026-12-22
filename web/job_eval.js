// 岗位库里的“勾选 → 批量操作栏”。AI 评估在这里：结果先展示，点“写入”才落表；只写 AI 那一组列，不改星标和投递状态。
// 批量标星 / 标紧迫 / 批量清退的按钮也在这条栏上，真正改表的代码在 library.html 的 window.TD_BATCH（走 /api/library/batch-intent 和 /api/archive/apply）。
(function(){
  'use strict';
  var PICK = window.TD_PICK = new Set();
  var results = [], running = false, stop = false;
  function esc(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
  var post = function(path, body){ return window.TD.post(path, body); };
  var css = document.createElement('style');
  css.textContent = '.pick{display:inline-flex;align-items:center;margin-right:8px;cursor:pointer;vertical-align:middle}.pick input{width:17px;height:17px;accent-color:var(--accent);cursor:pointer}' +
    '#evalBar{position:fixed;left:50%;transform:translateX(-50%);bottom:18px;z-index:40;background:var(--panel);color:var(--ink);border:1px solid var(--accent-line);border-radius:12px;box-shadow:var(--shadow-lg);padding:10px 14px;display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13px;width:max-content;max-width:94vw;box-sizing:border-box}' +
    '#evalBar .grp{display:inline-flex;gap:6px;align-items:center;padding-left:8px;border-left:1px solid var(--line)}#evalBar .grp .k{color:var(--muted);font-size:12px}#evalBar .btn.warn{color:var(--red)}' +
    '#evalBar[hidden]{display:none}#evalDlg{width:min(980px,94vw);max-height:88vh;overflow:auto;border:1px solid var(--line);border-radius:14px;padding:20px;background:var(--panel);color:var(--ink)}#evalDlg::backdrop{background:rgba(10,20,15,.45)}' +
    '#evalDlg h2{font-size:18px;margin:0 0 8px}#evalDlg .it{border:1px solid var(--line);border-radius:10px;padding:12px;margin:10px 0;font-size:13px;line-height:1.7}#evalDlg .it p{margin:4px 0}#evalDlg .k{color:var(--muted);font-size:12px}' +
    '#evalDlg .err{color:var(--red)}#evalDlg .pill{display:inline-block;padding:1px 8px;border-radius:999px;background:var(--accent-soft);color:var(--accent);margin-right:6px;font-size:12px}#evalDlg details{margin-top:4px;color:var(--ink2)}#evalMsg{white-space:pre-wrap;color:var(--ink2);font-size:13px}';
  document.head.appendChild(css);

  var bar = document.createElement('div');
  bar.id = 'evalBar'; bar.hidden = true;
  bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', '批量操作');
  bar.innerHTML = '<b id="evalN"></b>' +
    '<span class="grp"><span class="k">星标</span><button class="btn small" data-batch="intent:三星">★★★</button><button class="btn small" data-batch="intent:两星">★★</button><button class="btn small" data-batch="intent:一星">★</button><button class="btn small" data-batch="intent:不考虑">不考虑</button><button class="btn small" data-batch="intent:" title="把星标清空（未标记）">清除</button></span>' +
    '<span class="grp"><span class="k">紧迫</span><button class="btn small" data-batch="urgency:三闪">三闪</button><button class="btn small" data-batch="urgency:两闪">两闪</button><button class="btn small" data-batch="urgency:一闪">一闪</button><button class="btn small" data-batch="urgency:" title="恢复按截止时间自动判断">自动</button></span>' +
    '<span class="grp"><button class="btn small warn" data-batch="archive" title="移到“已清退”，可以恢复">批量清退</button><button class="btn small primary" id="evalGo">AI 评估</button></span>' +
    '<span class="grp"><button class="btn small" id="evalAll" title="勾选当前筛选条件下的全部岗位（包括还没滚动显示出来的）">全选筛选结果</button><button class="btn small" id="evalNone">取消勾选</button></span>';
  var dlg = document.createElement('dialog');
  dlg.id = 'evalDlg'; dlg.setAttribute('aria-labelledby', 'evalTitle');
  dlg.innerHTML = '<h2 id="evalTitle">AI 评估岗位</h2><p id="evalMsg" role="status"></p><div id="evalList"></div><div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:12px"><button class="btn small" id="evalStop">停止</button><button class="btn small primary" id="evalApply" disabled>写入勾选的结果</button><button class="btn small" id="evalClose">关闭</button></div>';
  function mount(){ document.body.appendChild(bar); document.body.appendChild(dlg); bind(); }
  if(document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);

  function refresh(){
    bar.hidden = PICK.size === 0;
    var n = document.getElementById('evalN'); if(n) n.textContent = '已勾选 ' + PICK.size + ' 条';
    document.querySelectorAll('.pick input').forEach(function(c){ c.checked = PICK.has(c.value); });
  }
  window.TD_PICK_REFRESH = refresh;
  document.addEventListener('change', function(e){
    var t = e.target;
    if(!t.matches || !t.matches('.pick input')) return;
    if(t.checked) PICK.add(t.value); else PICK.delete(t.value);
    refresh();
  });
  function render(){
    document.getElementById('evalList').innerHTML = results.map(function(r, i){
      if(r.pending) return '<div class="it"><b>' + esc(r.id) + '</b> <span class="k">' + (r.running ? '正在读取链接并评估…' : '排队中') + '</span></div>';
      if(r.error) return '<div class="it"><b>' + esc(r.label || r.id) + '</b><p class="err">' + esc(r.error) + '</p></div>';
      var f = r.fields, x = r.extra, had = r.before['AI岗位解读'];
      return '<div class="it"><label><input type="checkbox" data-w="' + i + '"' + (r.write ? ' checked' : '') + (r.done ? ' disabled' : '') + '> <b>' + esc(r.id) + ' ' + esc(r.label) + '</b></label>' + (r.done ? ' <span class="pill">已写入</span>' : '') +
        '<p><span class="pill">匹配度 ' + esc(x['匹配度']) + '</span><span class="pill">建议 ' + esc(TD_MARKS.starText(x['建议意向'])) + '</span>' + (r.current_intent ? '<span class="k">你现在标的是“' + esc(TD_MARKS.starText(r.current_intent)) + '”</span>' : '') + '</p>' +
        (x['风险提示'] ? '<p class="err">风险：' + esc(x['风险提示']) + '</p>' : '') +
        '<p><span class="k">AI标签</span> ' + esc(f['AI标签']) + '</p><p><span class="k">岗位解读</span> ' + esc(f['AI岗位解读']) + '</p><p><span class="k">任职要求</span> ' + esc(f['任职要求']) + '</p><p><span class="k">薪资</span> ' + esc(f['薪资预估']) + '　<span class="k">链接</span> ' + esc(f['链接状态']) + '</p>' +
        (r.profile_used ? '' : '<p class="err">还没有填写简历，匹配判断不可用。可到“我的简历”填写。</p>') +
        (had ? '<details><summary>这条已有 AI 解读，写入会覆盖。点开看原内容</summary><p>' + esc(r.before['AI标签']) + '</p><p>' + esc(had) + '</p><p>' + esc(r.before['任职要求']) + '</p></details>' : '') + '</div>';
    }).join('');
    document.getElementById('evalApply').disabled = running || !results.some(function(r){ return r.fields && r.write && !r.done; });
    document.getElementById('evalStop').disabled = !running;
  }
  function msg(s){ document.getElementById('evalMsg').textContent = s; }
  function run(){
    var ids = Array.from(PICK);
    if(!ids.length) return;
    if(ids.length > 30 && !confirm('勾选了 ' + ids.length + ' 条，会逐条调用 AI 并计费。继续吗？')) return;
    results = ids.map(function(id){ return {id: id, pending: true}; });
    running = true; stop = false;
    if(!dlg.open) dlg.showModal();
    render();
    var i = 0, ok = 0, tokens = 0;
    function next(){
      if(stop || i >= results.length){
        running = false;
        results.forEach(function(r){ if(r.pending){ r.pending = false; r.error = '已停止，未评估'; } });
        render();
        msg((stop ? '已停止。' : '评估完成。') + '成功 ' + ok + ' 条，共用约 ' + tokens + ' tokens。勾选要保留的结果，点“写入勾选的结果”。');
        return;
      }
      var r = results[i];
      r.running = true; render();
      msg('正在评估 ' + (i + 1) + '/' + results.length + '（每条要读链接并调用一次 AI，约十几秒到一分钟）…');
      TD.post('/api/ai/eval', {id: r.id}, {wait: ['AI 正在读第 ' + (i + 1) + ' / ' + results.length + ' 个岗位', 40, 1]}).then(function(j){
        Object.assign(r, j, {pending: false, running: false, write: true}); ok++; tokens += (j.usage.input || 0) + (j.usage.output || 0);
      }, function(e){
        r.pending = false; r.running = false; r.error = e.message;
        if(/API Key|余额|没有权限|模型名|连不上|还没有配置/.test(e.message)){ stop = true; }  // 这类错误重试也没用，停下来
      }).then(function(){ i++; render(); next(); });
    }
    next();
  }
  function bind(){
    document.getElementById('evalGo').onclick = run;
    document.getElementById('evalNone').onclick = function(){ PICK.clear(); document.querySelectorAll('.pick input').forEach(function(c){ c.checked = false; }); refresh(); };
    document.getElementById('evalAll').onclick = function(){
      var ids = typeof window.TD_ROWS === 'function' ? window.TD_ROWS() : Array.from(document.querySelectorAll('#jobs .pick input')).map(function(c){ return c.value; });
      ids.forEach(function(id){ PICK.add(id); }); refresh();
    };
    bar.addEventListener('click', function(e){
      var b = e.target.closest && e.target.closest('[data-batch]');
      if(b && typeof window.TD_BATCH === 'function') window.TD_BATCH(b.getAttribute('data-batch'));
    });
    document.getElementById('evalStop').onclick = function(){ stop = true; msg('正在完成当前这一条，然后停止…'); };
    document.getElementById('evalClose').onclick = function(){ if(running){ stop = true; } dlg.close(); };
    document.getElementById('evalList').addEventListener('change', function(e){ var w = e.target.dataset.w; if(w !== undefined){ results[+w].write = e.target.checked; render(); } });
    document.getElementById('evalApply').onclick = function(){
      var items = results.filter(function(r){ return r.fields && r.write && !r.done; });
      if(!items.length) return;
      document.getElementById('evalApply').disabled = true;
      msg('正在写入…');
      post('/api/ai/eval/apply', {items: items.map(function(r){ return {id: r.id, fields: r.fields}; })}).then(function(j){
        items.forEach(function(r){ r.done = true; });
        render(); msg('已写入 ' + j.count + ' 条。星标和投递状态没有改动。');
        var b = document.getElementById('reloadBtn'); if(b) b.click();
      }, function(e){ render(); msg('写入失败：' + e.message); });
    };
  }
})();
