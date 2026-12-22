// “确认这次的变化”这一步的公用界面：AI找工作、招聘信息识别都用它。
// 每一条的匹配方式（新增 / 更新哪一条 / 自动判断）在预览之后仍然可以改，改了由调用方立即重新比对。
(function(){
  var esc = function(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); };
  var CSS = '.pv-card{padding:14px 16px;background:var(--panel2);border:1px solid var(--line);border-left:5px solid var(--line);border-radius:9px;margin:10px 0;overflow-wrap:anywhere}' +
    '.pv-新增{border-left-color:var(--green)}.pv-更新{border-left-color:var(--accent-line)}.pv-待选择{border-left-color:var(--amber-line);background:var(--amber-bg)}' +
    '.pv-head{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.pv-kind{font-weight:700}.pv-tools{margin-left:auto;display:flex;gap:8px}' +
    '.pv-tools button{font-size:12px;padding:4px 10px}.pv-match{margin:8px 0;display:flex;gap:8px;align-items:center;flex-wrap:wrap}' +
    '.pv-match select{max-width:100%;min-width:260px}.pv-card p{margin:4px 0}.pv-before{color:var(--red);text-decoration:line-through}.pv-after{color:var(--green)}' +
    '.pv-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:8px 0 12px}.pv-flash{animation:pvflash 1.6s}' +
    '@keyframes pvflash{0%,60%{background:var(--amber-bg)}100%{background:transparent}}';
  function ensureCss(){
    if(document.getElementById('pv-css')) return;
    var s = document.createElement('style'); s.id = 'pv-css'; s.textContent = CSS; document.head.appendChild(s);
  }
  function matchHtml(r, verb){
    if(!r.candidates || !r.candidates.length) return '';
    var cur = r.target || '';
    var auto = r.kind === '待选择' ? '请选择：' + verb + '已有岗位，还是新增'
      : (cur ? '恢复自动判断' : '自动判断（现在：' + (r.id ? verb + ' ' + r.id : '新增') + '）');
    return '<div class="pv-match"><label>匹配方式 <select data-match="' + r.index + '" aria-label="匹配方式">' +
      '<option value=""' + (cur ? '' : ' selected') + '>' + esc(auto) + '</option>' +
      '<option value="new"' + (cur === 'new' ? ' selected' : '') + '>新增为一条新的岗位</option>' +
      r.candidates.map(function(c){ return '<option value="' + esc(c.id) + '"' + (cur === c.id ? ' selected' : '') + '>' + verb + ' ' + esc(c.label) + '</option>'; }).join('') +
      '</select></label><span class="muted">选错了直接重选，会立即重新比对。</span></div>';
  }
  // items：/api/import/preview 返回的 items。opts：{title, note, fillOnly}
  function html(items, opts){
    opts = opts || {};
    var verb = opts.fillOnly ? '补入' : '更新';
    return '<h2>' + esc(opts.title || '确认这次的变化') + '</h2>' + (opts.note ? '<p class="muted">' + esc(opts.note) + '</p>' : '') +
      '<div class="pv-bar"><button data-back="1">← 回到上一步修改内容</button><span class="muted">这里只是预览，点“确认写入”之前不会改动岗位表。每一条都可以改匹配方式、回去修改，或这次不导入。</span></div>' +
      items.map(function(r){
        return '<div class="pv-card pv-' + esc(r.kind) + '" data-card="' + r.index + '"><div class="pv-head"><span class="pv-kind">' + esc(r.kind) + '</span><strong>' + esc(r.row['单位名称']) + '</strong> ' +
          '<span>' + esc(r.row['可投递岗位']) + '</span>' + (r.id ? ' <small>→ ' + esc(r.id) + '</small>' : '') + (r.fill ? ' <small class="muted">（只补空白）</small>' : '') +
          '<span class="pv-tools"><button data-edit="' + r.index + '">修改这一行</button><button data-skip="' + r.index + '">这条不导入</button></span></div>' +
          matchHtml(r, verb) + (r.note ? '<p style="color:var(--amber)">' + esc(r.note) + '</p>' : '') +
          Object.keys(r.changes || {}).map(function(k){ var v = r.changes[k]; return '<p><small>' + esc(k) + '</small> <span class="pv-before">' + esc(v.before || '（空）') + '</span> → <span class="pv-after">' + esc(v.after) + '</span></p>'; }).join('') +
          (r.kind === '无变化' ? '<p class="muted">和岗位表里的内容一样，不会写入。</p>' : '') +
          (r.kind === '重复行' ? '<p class="muted">和上面某一行完全相同，只导入一次。</p>' : '') + '</div>';
      }).join('');
  }
  // handlers：{onMatch(index, value), onEdit(index), onSkip(index), onBack()}
  function bind(box, handlers){
    ensureCss();
    box.querySelectorAll('select[data-match]').forEach(function(s){ s.onchange = function(){ handlers.onMatch(+s.dataset.match, s.value); }; });
    box.querySelectorAll('button[data-edit]').forEach(function(b){ b.onclick = function(){ handlers.onEdit(+b.dataset.edit); }; });
    box.querySelectorAll('button[data-skip]').forEach(function(b){ b.onclick = function(){ handlers.onSkip(+b.dataset.skip); }; });
    box.querySelectorAll('button[data-back]').forEach(function(b){ b.onclick = function(){ handlers.onBack(); }; });
  }
  function counts(items){
    var c = {}; items.forEach(function(r){ c[r.kind] = (c[r.kind] || 0) + 1; });
    c.writes = (c['新增'] || 0) + (c['更新'] || 0); c.pending = c['待选择'] || 0;
    return c;
  }
  // 回到草稿表里的某一行：滚动、聚焦、闪一下
  function focusRow(tbody, i){
    var tr = tbody && tbody.children[i]; if(!tr) return;
    tr.scrollIntoView({behavior: 'smooth', block: 'center'});
    tr.classList.remove('pv-flash'); void tr.offsetWidth; tr.classList.add('pv-flash');
    var input = tr.querySelector('input[data-k="单位名称"]') || tr.querySelector('input:not([type=checkbox])');
    if(input) setTimeout(function(){ input.focus({preventScroll: true}); }, 350);
  }
  function showCard(box, index){
    var el = box.querySelector('[data-card="' + index + '"]');
    if(el) el.scrollIntoView({block: 'center'});
  }
  // 改了这些字段，之前选的匹配方式就不再可靠
  var KEY_FIELDS = ['单位名称', '可投递岗位', '工作地点', '投递网址'];
  window.TD_PREVIEW = {html: html, bind: bind, counts: counts, focusRow: focusRow, showCard: showCard, KEY_FIELDS: KEY_FIELDS, ensureCss: ensureCss};
})();
