// AI找工作：画像 → 路径 × 渠道联网搜索 → AI 初筛 → 人工筛选 → 导入岗位表。逻辑在 job_finder.py，这里只负责页面和逐步调用。
// 密钥不进入浏览器存储；只把“当前路径、筛选条件、导入草稿”存在本浏览器里。
'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const FIELDS = ['更新日期', '单位性质', '单位名称', '可投递岗位', '工作地点', '投递截止时间', '投递网址', '备注'];
const NATURE_OPTS = ['', '央国企', '私企', '外企', '事业单位', '中资银行', '其他'];
const MANUAL = '__manual__';
let S = null, AIS = null;                 // /api/finder/state、/api/ai/status
let items = [], skips = [], pending = 0, batchList = [], reviewDays = 10;
let curPath = ls('td-finder-path', 'all');
// 默认“待筛选 + 新找到的在前”；批次和几个常用开关放在表格上方，其余收进“更多条件”
let view = Object.assign({status: 'new', batch: '', score: 0, nature: '', kind: '', loc: '', salary: '', fresh: false, deep: '', dl: '', q: '', sort: 'found'}, ls('td-finder-view', {}));
let sel = new Set(), shown = 200;
let busy = false, running = false, stopReq = false;
let draft = ls('td-finder-draft', []), token = null;
let ptImages = [], proposal = null;
let focusDirty = null;                    // 正在编辑、还没保存的侧重点（运行时优先用它）
const modelLists = {};

function ls(k, d){ try{ const v = JSON.parse(localStorage.getItem(k) || 'null'); return v == null ? d : v; }catch(e){ return d; } }
function save(k, v){ try{ localStorage.setItem(k, JSON.stringify(v)); }catch(e){} }
function status(s, error = false){ $('status').textContent = s; $('status').className = error ? 'error' : ''; }
const api = (path, body) => TD.post(path, body);
// busy：几秒内就完的短操作（保存、加入草稿、导入），期间锁住按钮；
// running：搜索 / AI 初筛 / 深读 / 分析这类长任务，期间只锁会冲突的按钮（开始、深读、交给 AI），勾选、导入、忽略、筛选照常能用。
function lock(on){
  busy = on;
  document.body.classList.toggle('working', on);
  document.querySelectorAll('button:not(.chip):not(.tab):not(#runStop):not(#moreRows)').forEach(b => { b.disabled = on; });
  if(!on) syncButtons();
}
async function work(fn){
  if(busy) return;
  lock(true);
  try{ await fn(); }catch(e){ status(e.message, true); }
  finally{ lock(false); }
}
const sleep = ms => new Promise(ok => setTimeout(ok, ms));
const lid = tag => tag + Date.now().toString(36) + Math.floor(Math.random() * 1296).toString(36);
function today(){ const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); }
function usageText(u){ return u && u.model ? (u.display || (u.label + ' · ' + u.model)) + (u.input != null ? '，输入 ' + u.input + (u.cached ? '（缓存命中 ' + u.cached + '）' : '') + ' / 输出 ' + u.output + ' token' : '') : ''; }
function settings(){ return S.settings; }
async function saveSettings(patch, msg){
  const j = await api('/api/finder/settings', {patch});
  S.settings = j.settings;
  if(msg) status(msg);
  return j.settings;
}

// ---------------------------------------------------------------- 读取
async function loadState(){
  S = await api('/api/finder/state', {});
  renderHead(); renderTarget(); renderPortrait(); renderTabs(); renderFocus(); renderChannels(); renderCampus(); renderSettingsBox();
}
async function loadItems(){
  const j = await api('/api/finder/items', {focus: curFocus()});
  items = j.items; skips = j.skips; pending = j.pending; batchList = j.batches || []; reviewDays = j.review_days || 10;
  if(view.batch && !batchList.some(b => b.key === view.batch)) view.batch = '';
  if(j.auto_archived) status('有 ' + j.auto_archived + ' 条待筛选的岗位放了 ' + reviewDays + ' 天以上没处理（或已过截止），已移到“过期归档”，需要的话可以改回待筛选。');
  const ids = new Set(items.map(x => x.id));
  [...sel].forEach(id => { if(!ids.has(id)) sel.delete(id); });
  renderResults(); renderSkips(); renderPending(); renderTabs();
}
async function refresh(){ await loadState(); await loadItems(); }

function renderHead(){
  const st = S.stats, c = items.length ? countItems() : st.counts;
  $('stats').textContent = '待筛选 ' + (c.new || 0) + ' · 已导入 ' + (c.imported || 0) + ' · 已忽略 ' + (c.dismissed || 0) + ' · 过期归档 ' + (c.stale || 0) + ' · AI 已过滤 ' + (c.filtered || 0) +
    ' · 今天新增 ' + st.today_new + (st.pending ? ' · 还没交给 AI ' + st.pending : '') + (st.last_run ? ' · 上次运行 ' + st.last_run : '');
  const ai = S.ai, eng = S.engines.find(e => e.id === settings().engine) || {};
  const miss = [ai.vision_eff, ai.text_eff].filter(x => !x.configured).map(x => x.label);
  const alt = !eng.configured && S.engines.find(e => e.configured);
  $('aiLine').innerHTML = (ai.ready ? 'AI：<b>' + esc(ai.name) + '</b>（' + (ai.follow ? '跟随全局 AI 设置' : 'AI找工作单独设置') + '）' : 'AI：<span class="warn">还没有配置</span> <a href="/tools#settings">去设置</a>') +
    (ai.ready && miss.length ? ' · <span class="warn">' + esc([...new Set(miss)].join('、')) + ' 还没有密钥</span> <a href="/tools#settings">去填写</a>' : '') +
    ' · 搜索：<b>' + esc(eng.label || settings().engine) + '</b>' + (eng.configured ? '' : ' · <span class="warn">' + esc(eng.provider_label || '') + ' 还没有密钥，搜索不了</span> <a href="/tools#settings">去填写</a>' +
      (alt ? ' 或 <button class="link" id="useAlt" data-eng="' + esc(alt.id) + '">改用' + esc(alt.label) + '</button>' : '')) +
    (S.profile_ready ? '' : ' · <span class="warn">还没填主简历，匹配度会不准</span> <a href="/resume">去填写</a>');
}

$('aiLine').addEventListener('click', e => {
  const b = e.target.closest('#useAlt'); if(!b) return;
  work(async () => { await saveSettings({engine: b.dataset.eng}); S = await api('/api/finder/state', {}); renderHead(); renderSettingsBox(); status('搜索引擎已改为 ' + (S.engines.find(x => x.id === b.dataset.eng) || {}).label + '。'); });
});

function countItems(){
  const c = {new: 0, filtered: 0, dismissed: 0, imported: 0, stale: 0}, t = today();
  let fresh = 0;
  items.forEach(x => { c[x.status] = (c[x.status] || 0) + 1; if(x.status === 'new' && x.found === t) fresh++; });
  if(S) S.stats.today_new = fresh;
  return c;
}

// ---------------------------------------------------------------- 简历分析（画像 + 路径）
function renderTarget(){ if(document.activeElement !== $('target')) $('target').value = settings().target || ''; }
async function saveTarget(){
  const v = $('target').value.trim();
  if(v !== (settings().target || '')) await saveSettings({target: v});
}
$('target').oninput = () => { $('tgMsg').textContent = '还没保存'; };
$('tgSave').onclick = () => work(async () => { await saveTarget(); $('tgMsg').textContent = '已保存'; status('求职目标已保存。生成方向、打分、评估都会按它判断。'); });
function renderPortrait(){
  const p = settings().portrait;
  $('ptMeta').textContent = p ? (p.updated ? '分析于 ' + p.updated : '') + (p.model ? ' · ' + p.model : '') : '';
  if(!p){
    $('ptCards').innerHTML = '<div class="td-tip" style="grid-column:1/-1">' + (settings().paths.length ? '已有 ' + settings().paths.length + ' 个求职方向，可以直接开始找。改了简历或目标，再点一次右上角的按钮重新生成。' : '还没有求职方向。写好上面的求职目标，点“让 AI 按简历生成方向”，它会读你的主简历，列出几个适合你的方向和对应的搜索词，你勾选后就能开始找。也可以点下面的“管理路径”自己写。') + '</div>';
    return;
  }
  const cards = [{title: '求职画像', text: p.summary}].concat(p.cards || []);
  if(p.recommend) cards.push({title: '推荐', text: p.recommend});
  $('ptCards').innerHTML = cards.slice(0, 6).map((c, i) => '<div class="pcard"><span class="no">' + String(i + 1).padStart(2, '0') + '</span><div><b>' + esc(c.title) + '</b><span>' + esc(c.text) + '</span></div></div>').join('') +
    ((p.grad || p.degree || (p.majors || []).length) ? '<p class="muted" style="grid-column:1/-1">届别：' + esc(p.grad || '—') + ' · 学历：' + esc(p.degree || '—') + ' · 专业：' + esc((p.majors || []).join('、') || '—') + '</p>' : '');
}
$('ptGo').onclick = () => runJob(async () => {
  const id = lid('a');
  liveWatch([id], '分析简历');
  await saveTarget(); $('tgMsg').textContent = '';
  $('livePanel').scrollIntoView({behavior: 'smooth', block: 'center'});
  prog('AI 正在分析简历' + (ptImages.length ? '和截图' : '') + '，通常要一两分钟。');
  status('AI 正在分析，下面能看到它的思考过程。');
  proposal = await api('/api/finder/analyze', {text: $('ptText').value, images: ptImages.flatMap(m => m.parts), live: id});
  renderProposal(); $('ptProposal').scrollIntoView({behavior: 'smooth', block: 'center'});
  status('分析完成，请在下面核对：采用后才会替换画像和路径。' + (proposal.usage ? '（' + usageText(proposal.usage) + '）' : ''));
}, false);
function renderProposal(){
  const box = $('ptProposal');
  if(!proposal){ box.hidden = true; box.replaceChildren(); return; }
  const p = proposal.portrait || {};
  box.hidden = false;
  box.innerHTML = '<div class="proposal"><b>AI 的分析（还没采用）</b><p>' + esc(p.summary || '') + '</p>' +
    (p.cards || []).map(c => '<p class="small"><b>' + esc(c.title) + '</b>：' + esc(c.text) + '</p>').join('') +
    (p.recommend ? '<p class="small"><b>推荐</b>：' + esc(p.recommend) + '</p>' : '') +
    '<p><b>建议的求职路径</b>（勾选要采用的）</p><ul style="padding-left:18px">' + proposal.paths.map((x, i) =>
      '<li><label class="inline"><input type="checkbox" data-pp="' + i + '" checked> <b>' + esc(x.name) + '</b> <span class="muted">' + esc(x.desc) + '</span></label><div class="muted">' + x.queries.map(esc).join(' ｜ ') + '</div></li>').join('') + '</ul>' +
    '<div class="row"><label class="inline"><input type="checkbox" id="ppKeep" checked> 保留我自己添加或改过的路径</label></div>' +
    '<div class="row" style="margin-top:8px"><button class="primary" id="ppAdopt">采用画像和勾选的路径</button><button id="ppPortrait">只采用画像</button><button id="ppDrop">放弃</button></div></div>';
  $('ppAdopt').onclick = () => work(async () => {
    const paths = proposal.paths.filter((x, i) => box.querySelector('[data-pp="' + i + '"]').checked);
    if(!paths.length) throw Error('请至少勾选一条路径，或点“只采用画像”。');
    const j = await api('/api/finder/adopt', {portrait: proposal.portrait, paths, keep_user: $('ppKeep').checked});
    S.settings = j.settings; proposal = null; curPath = 'all'; save('td-finder-path', curPath);
    renderProposal(); renderPortrait(); renderTabs();
    status('已采用 ' + paths.length + ' 条求职路径。现在可以点“开始找新岗位”，第一次建议先只选一条路径试试。');
  });
  $('ppPortrait').onclick = () => work(async () => {
    await saveSettings({portrait: proposal.portrait}, '已采用画像，求职路径没有改。');
    proposal = null; renderProposal(); renderPortrait();
  });
  $('ppDrop').onclick = () => { proposal = null; renderProposal(); status('已放弃这次分析结果。'); };
}
// 简历截图：长图切块（同“招聘信息识别”的做法），最多 6 块
async function fileToImage(file){
  const url = URL.createObjectURL(file);
  try{
    const im = new Image();
    await new Promise((ok, no) => { im.onload = ok; im.onerror = () => no(Error('图片打不开：' + (file.name || ''))); im.src = url; });
    return im;
  }finally{ setTimeout(() => URL.revokeObjectURL(url), 5000); }
}
function canvasOf(im, sx, sy, sw, sh, scale){
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(sw * scale)); c.height = Math.max(1, Math.round(sh * scale));
  const ctx = c.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
  ctx.drawImage(im, sx, sy, sw, sh, 0, 0, c.width, c.height);
  return c;
}
async function prepareImage(file, maxParts){
  if(!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) throw Error((file.name || '图片') + '：只支持 PNG / JPEG / WebP。');
  if(file.size > 25 * 1024 * 1024) throw Error((file.name || '图片') + '：超过 25 MB。');
  const im = await fileToImage(file);
  const scale = Math.min(1, 1600 / im.width), tileH = 2200, overlap = 280, parts = [];
  if(im.height * scale <= tileH * 1.25) parts.push(canvasOf(im, 0, 0, im.width, im.height, scale).toDataURL('image/jpeg', 0.88));
  else{
    const srcTile = tileH / scale, step = (tileH - overlap) / scale;
    for(let y = 0; y < im.height; y += step){
      const h = Math.min(srcTile, im.height - y);
      if(h < 60 && parts.length) break;
      parts.push(canvasOf(im, 0, y, im.width, h, scale).toDataURL('image/jpeg', 0.88));
      if(y + h >= im.height) break;
    }
  }
  if(parts.length > maxParts) throw Error((file.name || '图片') + '：切成了 ' + parts.length + ' 块，超过上限。请裁短一些。');
  return {name: file.name || '粘贴的截图', parts, thumb: canvasOf(im, 0, 0, im.width, Math.min(im.height, im.width * 1.6), Math.min(1, 200 / im.width)).toDataURL('image/jpeg', 0.7)};
}
function renderThumbs(){
  $('ptThumbs').innerHTML = ptImages.map((m, i) => '<figure><img src="' + m.thumb + '" alt="' + esc(m.name) + '"><button class="small" data-rm="' + i + '" aria-label="移除 ' + esc(m.name) + '">×</button></figure>').join('');
}
async function addImages(files){
  files = files.filter(f => f && f.type && f.type.startsWith('image/'));
  if(!files.length) return;
  await work(async () => {
    for(const f of files){
      const used = ptImages.reduce((n, m) => n + m.parts.length, 0);
      if(used >= 6) throw Error('简历截图最多 6 块。');
      ptImages.push(await prepareImage(f, 6 - used));
    }
    renderThumbs(); $('ptExtra').open = true; status('简历截图已就绪。点“分析简历”时一起交给 AI。');
  });
}
$('ptThumbs').addEventListener('click', e => { const b = e.target.closest('[data-rm]'); if(b && !busy){ ptImages.splice(+b.dataset.rm, 1); renderThumbs(); } });
$('ptDrop').onclick = () => $('ptFile').click();
$('ptDrop').onkeydown = e => { if(e.key === 'Enter' || e.key === ' '){ e.preventDefault(); $('ptFile').click(); } };
$('ptFile').onchange = e => { addImages([...e.target.files]); $('ptFile').value = ''; };
$('ptDrop').ondragover = e => { e.preventDefault(); $('ptDrop').classList.add('over'); };
$('ptDrop').ondragleave = () => $('ptDrop').classList.remove('over');
$('ptDrop').ondrop = e => { e.preventDefault(); $('ptDrop').classList.remove('over'); addImages([...e.dataTransfer.files]); };
document.addEventListener('paste', e => {
  if(!$('ptExtra').open) return;
  const fs = [...(e.clipboardData?.items || [])].filter(i => i.type.startsWith('image/')).map(i => i.getAsFile());
  if(fs.length){ e.preventDefault(); addImages(fs); }
});

// ---------------------------------------------------------------- 求职路径（页签）
function pathCount(pid){ return items.filter(x => x.status === 'new' && (pid === 'all' || (x.paths || []).includes(pid))).length; }
function renderTabs(){
  const ps = settings().paths;
  if(curPath !== 'all' && !ps.some(p => p.id === curPath)) curPath = 'all';
  const tab = (id, name, sub) => { const n = pathCount(id); return '<button class="tab' + (curPath === id ? ' on' : '') + '" role="tab" aria-selected="' + (curPath === id) + '" data-path="' + esc(id) + '">' + esc(name) + (n ? '<span class="badge">' + n + '</span>' : '') + '<small>' + esc(sub) + '</small></button>'; };
  $('pathTabs').innerHTML = '<button class="tab" id="pathGear" title="管理求职路径和搜索词" aria-label="管理求职路径">⚙<small>管理路径</small></button>' +
    tab('all', '全部路径', ps.length ? '一起找' : '还没有路径') + ps.map(p => tab(p.id, p.name, (p.enabled ? '' : '已关闭 · ') + p.desc)).join('');
  $('runGo').textContent = curPath === 'all' ? '开始找新岗位（全部路径）' : '开始找新岗位（' + (ps.find(p => p.id === curPath) || {}).name + '）';
}
$('pathTabs').addEventListener('click', e => {
  const b = e.target.closest('button'); if(!b) return;
  if(b.id === 'pathGear'){ togglePathEditor(); return; }
  curPath = b.dataset.path; save('td-finder-path', curPath); shown = 200; renderTabs(); renderResults();
});
let pathDraft = null;
function togglePathEditor(force){
  const box = $('pathEditor');
  const open = force !== undefined ? force : box.hidden;
  if(!open){ box.hidden = true; pathDraft = null; return; }
  pathDraft = JSON.parse(JSON.stringify(settings().paths));
  box.hidden = false; renderPathEditor();
}
function renderPathEditor(){
  const kinds = S.kinds || ['专业', '不限专业', '央国企', '岗位', '行业', '地区', '其他'];
  $('pathEditor').innerHTML = '<p class="muted" style="margin-top:12px">每条路径的搜索词一行一个（不要写 site: 之类的运算符，渠道会自动加上）。搜索词越具体，搜到的越准；改过的路径重新分析简历时会保留。</p>' +
    pathDraft.map((p, i) => '<div class="pathed" data-pi="' + i + '"><div class="grid"><label class="inline"><input type="checkbox" data-f="enabled"' + (p.enabled ? ' checked' : '') + '> 启用</label>' +
      '<input type="text" data-f="name" value="' + esc(p.name) + '" aria-label="路径名称" maxlength="12">' +
      '<select data-f="kind" aria-label="路径类型">' + kinds.map(k => '<option' + (k === p.kind ? ' selected' : '') + '>' + k + '</option>').join('') + '</select>' +
      '<input type="text" data-f="desc" value="' + esc(p.desc) + '" aria-label="一句话说明" maxlength="8">' +
      '<textarea data-f="queries" aria-label="搜索词，一行一个" spellcheck="false">' + esc(p.queries.join('\n')) + '</textarea></div>' +
      '<div class="row" style="margin-top:6px"><span class="muted">' + ({ai: 'AI 生成', user: '自己添加或改过', 'default': ''}[p.source] || '') + '</span><span class="grow"></span><button class="small" data-act="ai">让 AI 再写几条搜索词</button><button class="small" data-act="del">删除这条路径</button></div></div>').join('') +
    '<div class="row" style="margin-top:8px"><button class="small" id="peAdd">+ 添加路径</button><span class="grow"></span><button class="primary" id="peSave">保存路径</button><button id="peCancel">取消</button></div>';
  syncButtons();
}
$('pathEditor').addEventListener('input', e => {
  const box = e.target.closest('[data-pi]'); if(!box) return;
  const p = pathDraft[+box.dataset.pi], f = e.target.dataset.f;
  if(f === 'enabled') p.enabled = e.target.checked;
  else if(f === 'queries') p.queries = e.target.value.split('\n').map(s => s.trim()).filter(Boolean);
  else p[f] = e.target.value;
  p.source = 'user';
});
$('pathEditor').addEventListener('click', e => {
  const b = e.target.closest('button'); if(!b) return;
  if(b.id === 'peAdd'){ pathDraft.push({id: '', name: '新路径', kind: '其他', desc: '自定义', queries: [], enabled: true, source: 'user'}); renderPathEditor(); return; }
  if(b.id === 'peCancel'){ togglePathEditor(false); status('没有保存，路径保持原样。'); return; }
  if(b.id === 'peSave'){
    work(async () => {
      const empty = pathDraft.filter(p => p.enabled && !p.queries.length).map(p => p.name);
      await saveSettings({paths: pathDraft}, '路径已保存。' + (empty.length ? '提醒：' + empty.join('、') + ' 还没有搜索词，搜索时会跳过。' : ''));
      togglePathEditor(false); renderTabs();
    });
    return;
  }
  const box = b.closest('[data-pi]'); if(!box) return;
  const i = +box.dataset.pi;
  if(b.dataset.act === 'del'){ if(confirm('删除路径“' + pathDraft[i].name + '”？已找到的岗位不受影响。')){ pathDraft.splice(i, 1); renderPathEditor(); } return; }
  if(b.dataset.act === 'ai') runJob(async () => {
    const id = lid('q');
    liveWatch([id], '写搜索词');
    status('AI 正在为“' + pathDraft[i].name + '”写搜索词…');
    const j = await api('/api/finder/queries', {path: pathDraft[i], focus: curFocus(), extra: $('extra').value, live: id});
    const add = j.queries.filter(q => !pathDraft[i].queries.includes(q));
    pathDraft[i].queries = pathDraft[i].queries.concat(add).slice(0, 8); pathDraft[i].source = 'user';
    renderPathEditor();
    status('加了 ' + add.length + ' 条搜索词（每条路径最多 8 条），看过没问题再点“保存路径”。' + (j.usage ? '（' + usageText(j.usage) + '）' : ''));
  }, false);
});

// ---------------------------------------------------------------- 侧重点
function activeFocus(){ const s = settings(); return s.focus.find(f => f.id === s.focus_active) || s.focus[0]; }
function curFocus(){ return focusDirty || activeFocus(); }
function focusSummary(f){
  return (f.min_salary_k ? '月薪参考 ≥' + f.min_salary_k + 'K' : '不判断薪资') + ' · ' + f.max_age_days + ' 天内发布' +
    (f.exclude_words.length ? ' · 排除：' + f.exclude_words.join('、') : '') + (f.keep_unknown_date ? '' : ' · 不要没日期的') + (focusDirty ? ' · （有改动还没保存，这次运行按改动后的来）' : '');
}
function renderFocus(){
  const s = settings();
  $('focusSel').innerHTML = s.focus.map(f => '<option value="' + esc(f.id) + '"' + (f.id === s.focus_active ? ' selected' : '') + '>' + esc(f.name) + '</option>').join('');
  $('focusSum').textContent = focusSummary(curFocus());
  if(!$('focusBox').hidden) fillFocusBox();
}
function fillFocusBox(){
  const f = curFocus();
  $('fName').value = f.name; $('fSalary').value = f.min_salary_k || ''; $('fAge').value = f.max_age_days;
  $('fExclude').value = f.exclude_words.join('、'); $('fText').value = f.text; $('fUnknown').checked = !!f.keep_unknown_date;
  $('fDelete').disabled = settings().focus.length < 2;
}
function readFocusBox(){
  return {id: curFocus().id, name: $('fName').value.trim() || '侧重点', text: $('fText').value, min_salary_k: $('fSalary').value ? +$('fSalary').value : null,
          max_age_days: +$('fAge').value || 60, exclude_words: $('fExclude').value.split(/[、,，;；\s]+/).map(s => s.trim()).filter(Boolean),
          keep_unknown_date: $('fUnknown').checked};
}
$('focusEditBtn').onclick = () => { $('focusBox').hidden = !$('focusBox').hidden; if(!$('focusBox').hidden) fillFocusBox(); };
['fName', 'fSalary', 'fAge', 'fExclude', 'fText', 'fUnknown'].forEach(id => $(id).addEventListener('input', () => {
  focusDirty = readFocusBox(); $('focusSum').textContent = focusSummary(focusDirty); $('fMsg').textContent = '有改动还没保存';
}));
$('focusSel').onchange = () => work(async () => {
  if(focusDirty && !confirm('当前方案的改动还没保存，切换后会丢掉。继续？')){ renderFocus(); return; }
  focusDirty = null;
  await saveSettings({focus_active: $('focusSel').value}, '已切换侧重点方案。');
  renderFocus(); await loadItems();
});
$('fSave').onclick = () => work(async () => {
  const f = readFocusBox(), list = settings().focus.map(x => x.id === f.id ? f : x);
  await saveSettings({focus: list, focus_active: f.id}, '侧重点已保存。');
  focusDirty = null; $('fMsg').textContent = '已保存'; renderFocus(); await loadItems();
});
$('fSaveAs').onclick = () => work(async () => {
  const name = prompt('新方案的名称：', readFocusBox().name + '（副本）'); if(!name) return;
  const f = Object.assign(readFocusBox(), {id: '', name});
  const s = await saveSettings({focus: settings().focus.concat([f])});
  await saveSettings({focus_active: s.focus[s.focus.length - 1].id}, '已另存为新方案“' + name + '”。');
  focusDirty = null; renderFocus(); fillFocusBox(); await loadItems();
});
$('fDelete').onclick = () => work(async () => {
  const s = settings(); if(s.focus.length < 2) return;
  if(!confirm('删除方案“' + activeFocus().name + '”？')) return;
  const left = s.focus.filter(f => f.id !== s.focus_active);
  await saveSettings({focus: left, focus_active: left[0].id}, '方案已删除。');
  focusDirty = null; renderFocus(); fillFocusBox(); await loadItems();
});
$('fCancel').onclick = () => { focusDirty = null; fillFocusBox(); renderFocus(); $('fMsg').textContent = '已放弃改动'; };

// ---------------------------------------------------------------- 渠道开关
function renderChannels(){
  $('chanList').innerHTML = settings().channels.map(c => '<div class="chan"><div><b>' + esc(c.label) + '</b><small>' + esc(c.sub || (c.sites.join(' / ') || '不限网站')) + '</small></div>' +
    '<label class="switch sw" title="' + (c.on ? '已打开' : '已关闭') + '"><input type="checkbox" data-ch="' + esc(c.id) + '"' + (c.on ? ' checked' : '') + ' aria-label="' + esc(c.label) + '"><span></span></label></div>').join('');
}
$('chanList').addEventListener('change', e => {
  const id = e.target.dataset.ch; if(!id) return;
  const on = e.target.checked;
  work(async () => {
    const list = settings().channels.map(c => c.id === id ? Object.assign({}, c, {on}) : c);
    if(!list.some(c => c.on)){ e.target.checked = true; throw Error('至少要打开一个渠道。'); }
    await saveSettings({channels: list}, (on ? '已打开' : '已关闭') + '渠道：' + (list.find(c => c.id === id) || {}).label);
    renderChannels(); renderSettingsBox();
  });
});

// ---------------------------------------------------------------- 高校就业网深挖（campus_sites.py）
function renderCampus(){
  const c = settings().campus || {sites: []};
  $('cpOn').checked = !!c.on;
  $('cpSites').value = (c.sites || []).map(x => (x.on === false ? '# ' : '') + x.url + (x.label && x.label !== hostOf(x.url) ? ' ' + x.label : '')).join('\n');
  $('cpLists').value = c.max_lists || 3; $('cpPages').value = c.max_pages || 5;
  $('cpEvents').checked = !!c.include_events; $('cpRead').checked = c.browser_read !== false;
  if(!(c.sites || []).length) $('cpHelp').open = true;
  advise();
}
// 边填边看：每一行是不是正规的就业网入口
let adviseT = null, adviseN = 0; const adviseSeen = {};
$('cpSites').addEventListener('input', () => { clearTimeout(adviseT); adviseT = setTimeout(advise, 700); });
async function advise(){
  const n = ++adviseN, urls = readCampus().sites.filter(s => s.on).map(s => s.url).slice(0, 20), out = [];
  for(const u of urls){
    try{ out.push([u, adviseSeen[u] || (adviseSeen[u] = await api('/api/finder/campus-advise', {url: u}))]); }catch(e){}
    if(n !== adviseN) return;
  }
  $('cpAdvice').innerHTML = out.map(([u, a]) => '<li class="' + esc(a.level) + '"><b>' + esc(hostOf(u) || u) + '</b>：' + esc(a.message) + '</li>').join('');
}
function hostOf(u){ try{ return new URL(/^https?:/i.test(u) ? u : 'https://' + u).hostname; }catch(e){ return ''; } }
function readCampus(){
  const sites = $('cpSites').value.split('\n').map(l => l.trim()).filter(Boolean).map(l => {
    const off = /^#/.test(l); l = l.replace(/^#\s*/, '');
    const m = l.match(/^(\S+)\s*(.*)$/);
    return {url: m[1], label: m[2].trim(), on: !off};
  });
  return {on: $('cpOn').checked, sites, max_lists: +$('cpLists').value, max_pages: +$('cpPages').value,
          include_events: $('cpEvents').checked, browser_read: $('cpRead').checked};
}
async function saveCampus(note){
  const want = readCampus();
  const s = await saveSettings({campus: want});
  const lost = want.sites.length - (s.campus.sites || []).length;
  renderCampus();
  $('cpMsg').textContent = '已保存' + (lost > 0 ? '（' + lost + ' 行看不懂的网址没保存）' : '');
  if(note) status(note);
  return s;
}
$('cpSave').onclick = () => work(() => saveCampus('高校就业网深挖的设置已保存。'));
$('cpOn').onchange = () => work(() => saveCampus($('cpOn').checked ? '已打开高校就业网深挖。' : '已关闭高校就业网深挖。'));
$('cpGo').onclick = async () => { if(running || busy) return status('上一个操作还没结束。', true); await work(() => saveCampus()); startRun(false, true); };
async function runCampusTask(t, run, focus, extra){
  const id = lid('c');
  liveWatch([id], '高校就业网深挖');
  try{
    const r = await api('/api/finder/search', {run, task: t, focus, extra, live: id});
    log('✓ 就业网 · ' + t.channel_label + '：' + r.hits + ' 条，新 ' + r.new + ' 条' + (r.skipped_text ? '；' + r.skipped_text : '') + (r.lists ? '\n   ' + r.lists : ''));
    (r.notes || []).forEach(n => log('  提示：' + n));
    return r;
  }catch(e){
    log('✗ 就业网 · ' + t.channel_label + '：' + e.message + (/浏览器|Chrome/.test(e.message) ? '（就业网深挖要用网申专用浏览器：请确认装了 Chrome）' : ''), true);
    return null;
  }
}

// ---------------------------------------------------------------- 运行：搜索 → AI 初筛 →（可选）自动深读
function log(line, err){
  const box = $('runLog'); box.hidden = false;
  const d = document.createElement('div'); if(err) d.className = 'e'; d.textContent = line; box.appendChild(d); box.scrollTop = box.scrollHeight;
}
// 转圈 + 进度条。知道总数时传 frac（0 到 1），不知道就只转圈
function prog(s, frac){
  const box = $('runProg'); box.hidden = !s; if(!s) return;
  if(!box.firstChild) box.innerHTML = '<i class="td-spin"></i><span></span><div class="td-bar"><i></i></div>';
  box.querySelector('span').textContent = s;
  const bar = box.querySelector('.td-bar'); bar.hidden = frac == null;
  if(frac != null) bar.firstChild.style.width = Math.max(2, Math.min(100, frac * 100)).toFixed(1) + '%';
}
function setRunning(on, stoppable){
  running = on;
  $('runStop').hidden = !on || stoppable === false; $('runStop').disabled = false; $('runGo').hidden = on;
  syncButtons();
}
// 长任务：期间页面其他部分照常能用；stoppable=false 的（一次调用就完的分析）不显示“停止”
async function runJob(fn, stoppable){
  if(running || busy){ status('上一个操作还没结束，请等它做完（或点“停止”）再点。', true); return; }
  stopReq = false; setRunning(true, stoppable);
  try{ await fn(); }
  catch(e){ status(e.message, true); log(e.message, true); }
  finally{ prog(''); setRunning(false); liveFinish(); }
}
$('runStop').onclick = () => { stopReq = true; $('runStop').disabled = true; prog('正在停止：等手上这几条做完（已经发给 AI 的那几条会做完并记下来）…'); };
$('runGo').onclick = () => startRun(false);
$('pendGo').onclick = () => startRun(true);
const RUN = {phase: '', done: 0, kept: 0, pending: 0, workers: 0};
function startRun(onlyTriage, campusOnly){
  return runJob(async () => {
    const focus = curFocus(), extra = $('extra').value.trim(), run = 'r' + Date.now().toString(36);
    $('runLog').replaceChildren();
    const tally = {searches: 0, fresh: 0, cost: 0, deep: 0};
    if(!onlyTriage){
      if(!campusOnly && !settings().paths.some(p => p.enabled && p.queries.length)) throw Error('还没有求职方向。请先写求职目标，点“让 AI 按简历生成方向”；或者点“管理路径”自己写搜索词。');
      const pl = await api('/api/finder/plan', {paths: curPath === 'all' || campusOnly ? null : [curPath], focus, extra, force: $('runForce').checked || !!campusOnly,
                                                append: $('append').value.trim(), campus_only: !!campusOnly});
      const est = pl.estimate;
      log('计划：' + (est.campus ? '深挖高校就业网 ' + est.campus + ' 个；' : '') + (campusOnly ? '' : '搜索 ' + est.searches + ' 次（' + est.engine + '，约 ¥' + est.cost + '），') + '只要 ' + est.floor + ' 之后发布的。' +
        (est.recent ? ' ' + est.recent + ' 个搜索 ' + settings().budget.min_gap_hours + ' 小时内刚搜过，跳过。' : '') + (est.more ? ' 另有 ' + est.more + ' 个超出每次上限，留到下次。' : '') +
        (est.pending ? ' 上次还有 ' + est.pending + ' 条没交给 AI，这次一起处理。' : ''));
      if(!pl.tasks.length && !est.pending) log('没有需要搜索的：都刚搜过。要重搜请勾选“刚搜过的也重搜”。');
      for(let i = 0; i < pl.tasks.length && !stopReq; i++){
        const t = pl.tasks[i];
        if(t.kind === 'campus'){
          prog('深挖就业网 ' + (i + 1) + ' / ' + pl.tasks.length + '：' + t.channel_label + '（专用浏览器里会开一个标签页，翻完自动关）', i / pl.tasks.length);
          status('正在深挖高校就业网：' + t.channel_label + '（打开网页、找招聘列表、翻页，一个网站约半分钟到两分钟）');
          const r = await runCampusTask(t, run, focus, extra);
          if(r){ tally.fresh += r.new; }
          continue;
        }
        prog('搜索 ' + (i + 1) + ' / ' + pl.tasks.length + '：' + t.path_name + ' · ' + t.channel_label + ' ·「' + t.query + '」', i / pl.tasks.length);
        status('联网搜索中：第 ' + (i + 1) + ' / ' + pl.tasks.length + ' 次（搜索不用 AI，很快）');
        try{
          const r = await api('/api/finder/search', {run, task: t, focus, extra});
          tally.searches++; tally.fresh += r.new; tally.cost += r.cost || 0;
          log('✓ ' + t.path_name + ' · ' + t.channel_label + '「' + t.query + '」' + (t.incremental ? '（只要 ' + t.after + ' 之后的）' : '') + '：' + r.hits + ' 条，新 ' + r.new + ' 条' + (r.skipped_text ? '；' + r.skipped_text : ''));
        }catch(e){
          log('✗ ' + t.channel_label + '「' + t.query + '」：' + e.message, true);
          if(/API Key|密钥|余额|权限|未知的搜索引擎/.test(e.message)){ status(e.message, true); break; }
        }
      }
    }
    await triageAll(run, focus, extra);
    const auto = settings().deep.auto_n;
    if(!stopReq && auto > 0){
      const picks = items.filter(x => x.status === 'new' && !x.deep && !x.expired && x.run === run && x.score >= settings().deep.auto_min).sort((a, b) => b.score - a.score).slice(0, auto);
      tally.deep = await deepLoop(picks.map(x => x.id), run, focus, extra);
    }
    status((stopReq ? '已停止。' : '完成。') + (onlyTriage ? '' : '搜索 ' + tally.searches + ' 次（约 ¥' + tally.cost.toFixed(3) + '），新结果 ' + tally.fresh + ' 条；') +
      'AI 初筛 ' + RUN.done + ' 条，留下 ' + RUN.kept + ' 条' + (tally.deep ? '，深读 ' + tally.deep + ' 条' : '') + (RUN.pending ? '；还有 ' + RUN.pending + ' 条没交给 AI' : '') + '。');
    try{ await refresh(); }catch(e){}
    if($('runsBox').open) loadRuns();
  });
}
// AI 初筛：每条结果单独一次对话；同时开几个“工作位”，各自取下一条（服务器端认领，不会重复处理）
async function triageAll(run, focus, extra){
  const cap = settings().budget.ai_items, W = Math.max(1, Math.min(5, settings().budget.workers || 3));
  Object.assign(RUN, {phase: 'triage', done: 0, kept: 0, pending: pending, workers: W});
  const step = () => prog('AI 初筛：已处理 ' + RUN.done + ' 条' + (RUN.pending ? '，还剩 ' + Math.min(RUN.pending, cap - RUN.done) + ' 条' : '') + '，留下 ' + RUN.kept + ' 条', RUN.done / Math.max(1, Math.min(cap, RUN.done + RUN.pending)));
  step();
  let started = 0, fails = 0, fatal = '';
  const ids = Array.from({length: W}, (_, i) => run + '-w' + (i + 1));
  liveWatch(ids, 'AI 初筛');
  const worker = async w => {
    let waits = 0;
    while(!stopReq && !fatal && started < cap){
      started++;
      let r;
      try{ r = await api('/api/finder/triage-one', {run, focus, extra, live: ids[w]}); }
      catch(e){
        started--;
        const m = e.message;
        if(/API Key|密钥|余额|没有权限|还没有配置|连不上本机程序/.test(m)){ fatal = m; break; }  // 换哪条都一样会失败：整体停下
        if(/频繁|429|并发/.test(m) && waits < 3){ waits++; log('… 工作位 ' + (w + 1) + '：' + m + ' 等 10 秒再试。（经常出现请在设置里减少“同时处理几条”）'); await sleep(10000); continue; }
        log('✗ ' + m, true);
        if(++fails >= 6){ fatal = '连续出错 6 次，先停下来：' + m; break; }
        await sleep(1500); continue;
      }
      if(r.done){ started--; break; }
      if(r.skipped){ started--; continue; }
      fails = 0; RUN.done++; RUN.pending = r.pending; if(r.kept) RUN.kept++;
      if(!stopReq) step();
      if(r.item) mergeItems([r.item]);
      log((r.kept ? '✓ ' : r.merged ? '↺ ' : '– ') + r.result + (r.title ? '　〔' + r.title.slice(0, 40) + '〕' : '') + ' · ' + usageText(r.usage));
    }
  };
  await Promise.all(ids.map((_, w) => worker(w)));
  RUN.phase = '';
  if(fatal){ status(fatal, true); log(fatal, true); }
  else if(started >= cap && RUN.pending) log('已达到每次最多交给 AI 的条数（' + cap + '），剩下 ' + RUN.pending + ' 条留到下次，或点“现在交给 AI 初筛”。');
}
// 深读：一条一次对话（读原文，图片交给图像识别模型）
async function deepLoop(ids, run, focus, extra){
  let ok = 0;
  for(let i = 0; i < ids.length && !stopReq; i++){
    const x = items.find(y => y.id === ids[i]) || {}, id = lid('d');
    liveWatch([id], '深读');
    prog('深读 ' + (i + 1) + ' / ' + ids.length + '：' + (x.company || x.title || ids[i]), i / ids.length);
    status('深读中：第 ' + (i + 1) + ' / ' + ids.length + ' 条（读原文；图片多的公众号文章会先看图）');
    try{
      const r = await api('/api/finder/deep', {run, id: ids[i], focus, extra, live: id});
      mergeItems([r.item]); ok++;
      log('深读 ' + (r.item.company || r.item.title) + '：匹配度 ' + r.item.score + (r.issues.length ? '；' + r.issues.join('；') : '') + ' · ' + usageText(r.usage));
      (r.warnings || []).forEach(w => log('  提示：' + w));
    }catch(e){ log('深读失败（' + (x.company || x.title || ids[i]) + '）：' + e.message, true); if(/API Key|密钥|余额/.test(e.message)) break; }
  }
  return ok;
}

// ---------------------------------------------------------------- AI 实时反馈（每秒取一次；能看出是在思考、在写回答，还是卡住了）
const LIVE = {ids: [], data: {}, timer: null, inflight: false, title: '', gen: 0};
function liveWatch(ids, title){
  LIVE.gen++; LIVE.ids = ids.slice(); LIVE.data = {}; LIVE.title = title || '';
  $('livePanel').hidden = false; $('liveTitle').textContent = 'AI 正在处理：' + LIVE.title;
  renderLive();
  if(!LIVE.timer) LIVE.timer = setInterval(livePoll, 1000);
  livePoll();
}
async function livePoll(){
  if(LIVE.inflight || !LIVE.ids.length) return;
  LIVE.inflight = true;
  try{ const j = await api('/api/finder/live', {ids: LIVE.ids}); LIVE.data = j.live || {}; renderLive(); }
  catch(e){}
  finally{ LIVE.inflight = false; }
}
// 任务结束：停止轮询，再取一次最终状态（完成 / 出错）。期间如果又开始了新任务，不去改新任务的面板。
async function liveFinish(){
  if(!LIVE.timer) return;
  clearInterval(LIVE.timer); LIVE.timer = null;
  const gen = LIVE.gen;
  await sleep(300);
  if(gen !== LIVE.gen) return;
  while(LIVE.inflight) await sleep(100);
  await livePoll();
  $('liveSpin').hidden = true;
  if(gen === LIVE.gen) $('liveTitle').textContent = 'AI 最近一次处理：' + LIVE.title + '（已结束）';
}
const NUM = ['①', '②', '③', '④', '⑤', '⑥'];
function renderLive(){
  const show = $('liveShow').checked, rows = LIVE.ids.map(k => LIVE.data[k]).filter(Boolean);
  const runningN = rows.filter(e => e.state === 'running').length;
  const idle = rows.filter(e => e.state === 'running').reduce((m, e) => Math.min(m, e.idle), 1e9);
  $('liveSpin').hidden = !LIVE.timer;
  $('liveSum').textContent = rows.length ? (runningN ? runningN + ' 个在进行 · 最近 ' + (idle >= 1e9 ? 0 : idle) + ' 秒前收到新内容' : '都已结束') : '等待开始…';
  if(RUN.phase === 'triage' && running) status('AI 初筛中：已处理 ' + RUN.done + ' 条，留下 ' + RUN.kept + ' 条 · ' + runningN + ' 条同时在处理' +
    (runningN ? '，最近 ' + (idle >= 1e9 ? 0 : idle) + ' 秒前收到 AI 的新内容' : '') + (RUN.pending ? ' · 还有 ' + RUN.pending + ' 条排队' : '') + '。处理中也可以勾选、导入已经出来的结果。');
  const scrolls = [...$('liveCards').querySelectorAll('pre')].map(p => p.scrollHeight - p.scrollTop - p.clientHeight < 8);
  $('liveCards').innerHTML = LIVE.ids.map((k, i) => {
    const e = LIVE.data[k];
    if(!e) return '<div class="lcard"><div class="lhead">' + (LIVE.ids.length > 1 ? NUM[i] + ' ' : '') + '<span class="muted">等待开始…</span></div></div>';
    const stuck = e.state === 'running' && e.idle >= 20;
    return '<div class="lcard ' + e.state + '"><div class="lhead">' + (LIVE.ids.length > 1 ? NUM[i] + ' ' : '') + '<b>' + esc(e.label) + '</b></div>' +
      '<div class="lmeta">' + esc(e.model || '准备中') + ' · <span class="' + (e.state === 'error' ? 'bad' : e.state === 'done' ? 'good' : '') + '">' + esc(e.phase) + '</span> · ' + e.elapsed + ' 秒' +
      (e.think_n ? ' · 思考 ' + e.think_n + ' 字' : '') + (e.answer_n ? ' · 回答 ' + e.answer_n + ' 字' : '') + '</div>' +
      (stuck ? '<div class="warn small">已经 ' + e.idle + ' 秒没有新内容：可能在排队或网络慢；长时间没有动静会自动报“卡住了”。</div>' : '') +
      (e.note ? '<div class="muted small">' + esc(e.note) + '</div>' : '') +
      (show && e.think ? '<pre class="think" aria-label="思考过程">' + (e.think_n > e.think.length ? '…' : '') + esc(e.think) + '</pre>' : '') +
      (e.answer ? '<pre class="ans" aria-label="回答">' + (e.answer_n > e.answer.length ? '…' : '') + esc(e.answer) + '</pre>' : '') +
      (e.state === 'done' && e.result ? '<div class="good small">✓ ' + esc(e.result) + '</div>' : '') +
      (e.state === 'error' ? '<div class="bad small">✗ ' + esc(e.error) + '</div>' : '') + '</div>';
  }).join('');
  [...$('liveCards').querySelectorAll('pre')].forEach((p, i) => { if(scrolls[i] !== false) p.scrollTop = p.scrollHeight; });
}
$('liveShow').checked = ls('td-finder-think', true);
$('liveShow').onchange = () => { save('td-finder-think', $('liveShow').checked); renderLive(); };

// ---------------------------------------------------------------- 结果表
function mergeItems(list){
  (list || []).forEach(it => { const i = items.findIndex(x => x.id === it.id); if(i >= 0) items[i] = it; else items.push(it); });
  if(running && RUN.phase === 'triage') S.stats.pending = RUN.pending;
  renderResults(); renderTabs(); renderHead();
}
const STATUSES = [['new', '待筛选'], ['imported', '已导入'], ['dismissed', '已忽略'], ['stale', '过期归档'], ['filtered', 'AI 已过滤'], ['', '全部']];
// 常用开关：点一下打开，再点一下关掉
const QUICK = [['score', 60, '匹配 60+'], ['score', 75, '高匹配 75+'], ['loc', 'part', '地点符合'], ['salary', 'okunk', '薪资达标或未知'], ['dl', 'soon', '7 天内截止'], ['dl', 'check', '截止待核对']];
const FILTERS = [
  ['nature', '单位', [['', '不限'], ['央国企', '央国企'], ['事业单位', '事业单位'], ['中资银行', '中资银行'], ['big', '大厂/上市'], ['私企', '私企'], ['外企', '外企']]],
  ['kind', '类型', [['', '不限'], ['校招', '校招'], ['实习', '实习'], ['社招', '社招']]],
  ['loc', '地点', [['', '不限'], ['ok', '符合侧重点'], ['part', '符合或部分符合']]],
  ['salary', '薪资', [['', '不限'], ['okunk', '达标或未知'], ['ok', '达标']]],
  ['score', '匹配度', [[0, '不限'], [60, '60 以上'], [75, '高匹配（75+）']]],
  ['fresh', '发布时间', [[false, '不限（发布早但刚找到的也看）'], [true, '只看时限内发布的']]],
  ['deep', '深读', [['', '不限'], ['yes', '已深读'], ['no', '未深读']]],
];
function inPath(x){ return curPath === 'all' || (x.paths || []).includes(curPath); }
function batchKey(x){ return x.run || ('d:' + (x.found || '')); }
function renderStatusBar(){
  // 数字 = 按当前其他条件（路径、批次、“只看”、更多条件、搜索）筛完后，各状态还剩几条
  const base = filtered('status'), n = {}; base.forEach(x => { n[x.status] = (n[x.status] || 0) + 1; });
  $('statusBar').innerHTML = STATUSES.map(([v, t]) => '<button class="' + (view.status === v ? 'on' : '') + '" data-st=\'' + JSON.stringify(v) + '\' role="tab" aria-selected="' + (view.status === v) + '">' + t +
    '<b>' + (v ? (n[v] || 0) : base.length) + '</b></button>').join('');
}
function renderBatchBar(){
  // 每个批次 = 哪天哪一次运行找到的。数字是当前状态下的条数（默认待筛选）
  const cnt = {}; filtered('batch').forEach(x => { cnt[batchKey(x)] = (cnt[batchKey(x)] || 0) + 1; });
  const list = batchList.filter(b => cnt[b.key] || b.key === view.batch);
  const show = list.slice(0, 8), more = list.slice(8);
  const btn = b => '<button class="bchip' + (view.batch === b.key ? ' on' : '') + (b.date === S.today ? ' today' : '') + '" data-batch="' + esc(b.key) + '" title="' + esc(b.date + ' 找到，共 ' + b.total + ' 条') + '">' + esc(b.label) + '<small>' + (cnt[b.key] || 0) + ' 条</small></button>';
  $('batchBar').innerHTML = '<span class="lbl">批次</span><button class="bchip' + (view.batch ? '' : ' on') + '" data-batch="">全部<small>' + Object.values(cnt).reduce((a, b) => a + b, 0) + ' 条</small></button>' +
    show.map(btn).join('') + (more.length ? '<select id="batchMore" aria-label="更早的批次"><option value="">更早的 ' + more.length + ' 批…</option>' +
      more.map(b => '<option value="' + esc(b.key) + '"' + (view.batch === b.key ? ' selected' : '') + '>' + esc(b.label) + '（' + (cnt[b.key] || 0) + ' 条）</option>').join('') + '</select>' : '');
}
function renderQuick(){
  $('quickBar').innerHTML = '<span class="lbl">只看</span>' + QUICK.map(([k, v, t]) => '<button class="qchip' + (view[k] === v ? ' on' : '') + '" data-qk="' + k + '" data-qv=\'' + JSON.stringify(v) + '\'>' + t + '</button>').join('');
  const nOn = FILTERS.filter(([k]) => k !== 'score' && k !== 'loc' && k !== 'salary').filter(([k, , opts]) => view[k] !== opts[0][0]).length;
  $('moreF').querySelector('summary').textContent = '更多条件' + (nOn ? '（已选 ' + nOn + ' 项）' : '');
  $('reviewNote').textContent = '待筛选的岗位找到 ' + reviewDays + ' 天还没处理，会自动移到“过期归档”；明确过了截止日期的也会移过去。归档的可以随时改回待筛选，天数在下面“设置 → 每次的量”里改。';
}
$('statusBar').addEventListener('click', e => { const b = e.target.closest('[data-st]'); if(!b) return; view.status = JSON.parse(b.dataset.st); save('td-finder-view', view); shown = 200; renderResults(); });
$('batchBar').addEventListener('click', e => { const b = e.target.closest('[data-batch]'); if(!b) return; view.batch = b.dataset.batch; save('td-finder-view', view); shown = 200; renderResults(); });
$('batchBar').addEventListener('change', e => { if(e.target.id !== 'batchMore') return; view.batch = e.target.value; save('td-finder-view', view); shown = 200; renderResults(); });
$('quickBar').addEventListener('click', e => {
  const b = e.target.closest('[data-qk]'); if(!b) return;
  const k = b.dataset.qk, v = JSON.parse(b.dataset.qv);
  view[k] = view[k] === v ? (k === 'score' ? 0 : '') : v; save('td-finder-view', view); shown = 200; renderResults();
});
function renderFilters(){
  renderStatusBar(); renderBatchBar(); renderQuick();
  $('filters').innerHTML = FILTERS.map(([k, label, opts]) => '<div class="row"><span class="lbl">' + label + '</span><div class="chips">' +
    opts.map(([v, t]) => '<button class="chip' + (view[k] === v ? ' on' : '') + '" data-fk="' + k + '" data-fv=\'' + JSON.stringify(v) + '\'>' + t + '</button>').join('') + '</div></div>').join('');
}
$('filters').addEventListener('click', e => {
  const b = e.target.closest('[data-fk]'); if(!b) return;
  view[b.dataset.fk] = JSON.parse(b.dataset.fv); save('td-finder-view', view); shown = 200; renderResults();
});
$('q').value = view.q || ''; $('sortSel').value = view.sort || 'found';
$('q').addEventListener('input', () => { view.q = $('q').value; save('td-finder-view', view); shown = 200; renderResults(); });
$('sortSel').onchange = () => { view.sort = $('sortSel').value; save('td-finder-view', view); renderResults(); };
function salaryK(x){ return x.salary_k || 0; }
function filtered(skip){
  const q = (view.q || '').trim().toLowerCase();
  let out = items.filter(x => {
    if(!inPath(x)) return false;
    if(skip !== 'status' && view.status && x.status !== view.status) return false;
    if(skip !== 'batch' && view.batch && batchKey(x) !== view.batch) return false;
    if(view.dl === 'soon' && !(x.dl_state === 'soon')) return false;
    if(view.dl === 'check' && x.dl_state !== 'check') return false;
    if(view.score && (x.score || 0) < view.score) return false;
    if(view.nature === 'big'){ if(!(x.tags || []).some(t => /大厂|上市|500强/.test(t))) return false; }
    else if(view.nature && x.nature !== view.nature) return false;
    if(view.kind && x.kind !== view.kind) return false;
    if(view.loc === 'ok' && x.loc_fit !== '符合') return false;
    if(view.loc === 'part' && !['符合', '部分符合'].includes(x.loc_fit)) return false;
    if(view.salary === 'ok' && x.salary_ok !== 'ok') return false;
    if(view.salary === 'okunk' && x.salary_ok === 'low') return false;
    if(view.fresh && x.expired && x.status === 'new') return false;
    if(view.deep === 'yes' && !x.deep) return false;
    if(view.deep === 'no' && x.deep) return false;
    if(q && ![x.company, x.position, x.city, x.title, x.site].join(' ').toLowerCase().includes(q)) return false;
    return true;
  });
  // found：新找到的在前（同一天按匹配度）；urgent：7 天内截止 → 有明确截止日期 → 截止待核对 → 尽快投递 → 已过期
  const URG = {soon: 0, ok: 1, check: 2, asap: 3, passed: 4};
  const by = {found: x => [x.found || '', x.score || 0], score: x => [x.score || 0, x.found || ''], publish: x => [x.publish || '', x.score || 0],
    urgent: x => [(URG[x.dl_state] ?? 5) * 1000 + (x.dl_days == null ? 999 : Math.max(0, x.dl_days)), x.score || 0], salary: x => [salaryK(x), x.score || 0]}[view.sort] || (x => [x.found || '', x.score || 0]);
  out.sort((a, b) => { const A = by(a), B = by(b); const s = view.sort === 'urgent' ? 1 : -1; return A[0] < B[0] ? -s : A[0] > B[0] ? s : (A[1] < B[1] ? 1 : A[1] > B[1] ? -1 : 0); });
  return out;
}
const SRC = {gov: '国家', corp: '官网', wechat: '公众号', iguopin: '国聘', campus: '高校', campusweb: '就业网', boards: '平台'};
function daysText(x){ return x.age == null ? '' : (x.age <= 0 ? '今天' : x.age + ' 天前'); }
// 追源头的结果：投递网址从哪来、追到的原始页面、搜索找到的官方候选（待核对）
function traceHtml(x){
  const t = x.trace; if(!t) return '';
  const link = (u, s) => '<a class="small" href="' + esc(u) + '" target="_blank" rel="noopener noreferrer">' + esc(s || hostOf(u) || u) + '</a>';
  let h = '';
  if(x.apply_url && x.apply_url !== x.url) h += '<span class="ttl good">投递入口：' + link(x.apply_url, hostOf(x.apply_url)) + (t.src === 'trace' ? '（程序顺着原文链接追到，请核对）' : '（原文里的）') + '</span>';
  else if(x.deep) h += '<span class="ttl warn">没追到投递入口，“前往”打开的是转载页</span>';
  const more = (t.chain || []).map(c => '原始页面：' + link(c.url, c.title)).concat((t.apply || []).filter(c => c.url !== x.apply_url).map(c => '其他入口：' + link(c.url, (c.text ? c.text + ' · ' : '') + hostOf(c.url))));
  if(more.length) h += '<details><summary class="small">源头线索 ' + more.length + ' 条</summary>' + more.join('<br>') + '</details>';
  if((t.official || []).length) h += '<details><summary class="small warn">搜索到的官方入口（不在原文里，待核对）</summary>' + t.official.map(o => esc(o.why) + '：' + link(o.url, o.title)).join('<br>') + '</details>';
  return h;
}
function rowHtml(x){
  const tags = (x.nature ? '<span class="tag t-' + esc(x.nature) + '">' + esc(x.nature) + '</span>' : '<span class="tag" title="AI 不确定单位性质">性质未知</span>') +
    (x.tags || []).filter(t => t !== x.nature).map(t => '<span class="tag">' + esc(t) + '</span>').join('') +
    (x.in_library ? '<span class="tag t-lib" title="岗位表里可能已有这个岗位">表里有 ' + esc(x.in_library) + '</span>' : '');
  const qcc = x.company ? '<a class="btn small" href="https://www.qcc.com/web/search?key=' + encodeURIComponent(x.company) + '" target="_blank" rel="noopener noreferrer" title="在企查查核对单位性质和资质（需要你自己看）">查</a>' : '';
  const sal = x.salary ? '<span class="salcell ' + (x.salary_src === '估算' ? 'sal-est' : '') + '" title="' + esc(x.salary) + '">' + esc(x.salary.replace(/^(披露|估算)：/, '')) + '</span><span class="ttl">' + esc(x.salary_src) +
    ({ok: ' · <span class="good">达到参考线</span>', low: ' · <span class="bad">低于参考线</span>', unknown: ''}[x.salary_ok] || '') + (x.salary_ok !== 'unknown' && x.salary_est ? '（按估算）' : '') + '</span>' : '<span class="muted">—</span>';
  const DLT = {passed: '已截止 ' + esc(String(x.deadline || '').slice(5, 10)), soon: (x.dl_days === 0 ? '今天截止' : '还剩 ' + x.dl_days + ' 天'), ok: '截止 ' + esc(String(x.deadline || '').slice(5, 10)),
    asap: '尽快投递', check: '截止待核对'};
  const dlTip = x.dl_state === 'check' ? (x.deadline ? '原文只写了“' + x.deadline + '”' : '没读到截止时间') + (x.age != null ? '，发布于 ' + x.age + ' 天前' : '') + '，可能已经结束，投之前打开核对' : (x.deadline || '');
  const batch = (batchList.find(b => b.key === batchKey(x)) || {}).label || (x.found || '');
  const time = '<span class="dl ' + esc(x.dl_state || 'check') + '" title="' + esc(dlTip) + '">' + (DLT[x.dl_state] || '截止待核对') + '</span>' +
    '<span class="ttl">' + (x.publish ? '发布 ' + esc(x.publish.slice(5)) + ' · ' + daysText(x) + (x.publish_src === 'text' ? '（摘要里写的）' : '') : '发布日期未知') + '</span>' +
    '<span class="ttl">' + (x.fresh ? '<span class="newdot">新</span>' : '') + '找到 ' + esc(batch) + (x.seen_again ? ' · ' + esc(x.seen_again.slice(5)) + ' 又搜到' : '') + '</span>' +
    (x.status === 'new' && x.archive_in != null && x.archive_in <= 3 ? '<span class="ttl warn">' + (x.archive_in ? x.archive_in + ' 天后' : '明天') + '自动归档</span>' : '');
  const note = (x.reason ? esc(x.reason) : '') + (x.check ? '<span class="ttl">投前核实：' + esc(x.check) + '</span>' : '') +
    (x.status !== 'new' && x.drop ? '<span class="ttl bad">' + esc(x.status_label) + '：' + esc(x.drop) + '</span>' : '') +
    (x.status === 'imported' && x.job_id ? '<span class="ttl good">已导入 ' + esc(x.job_id) + '</span>' : '') +
    (x.deep ? '<span class="ttl">已深读（' + esc(x.deep.date) + '，' + esc(x.deep.state) + '）</span>' : '') + traceHtml(x) +
    ((x.alts || []).length ? '<details><summary class="small">另见 ' + x.alts.length + ' 个来源</summary>' + x.alts.map(a => '<a class="small" href="' + esc(a.url) + '" target="_blank" rel="noopener noreferrer">' + esc(a.site || a.title) + '</a>').join('<br>') + '</details>' : '');
  const dis = busy ? ' disabled' : '', ddis = busy || running ? ' disabled title="正在运行，等这次做完（或点“停止”）再深读"' : '';
  const acts = '<a class="btn small" href="' + esc(x.apply_url || x.url) + '" target="_blank" rel="noopener noreferrer">前往</a>' +
    '<button class="small" data-act="deep" data-id="' + esc(x.id) + '"' + ddis + '>' + (x.deep ? '重读' : '深读') + '</button>' +
    (x.status === 'new' ? '<button class="small" data-act="dismiss" data-id="' + esc(x.id) + '"' + dis + '>忽略</button>' : (x.status !== 'imported' ? '<button class="small" data-act="restore" data-id="' + esc(x.id) + '"' + dis + ' title="改回待筛选（重新计时）">恢复</button>' : '')) + qcc;
  return '<tr class="' + (x.status !== 'new' || x.expired || x.dl_state === 'passed' ? 'dim' : '') + '"><td><input type="checkbox" data-sel="' + esc(x.id) + '"' + (sel.has(x.id) ? ' checked' : '') + ' aria-label="选择 ' + esc(x.company || x.title) + '"></td>' +
    '<td style="min-width:90px">' + tags + '</td><td style="min-width:120px"><b>' + esc(x.company || '（单位未识别）') + '</b><span class="ttl">' + esc(x.site || '') + '</span></td>' +
    '<td style="min-width:200px"><span class="src">' + esc(SRC[x.channel] || '搜索') + '</span><a href="' + esc(x.url) + '" target="_blank" rel="noopener noreferrer" title="' + esc(x.snippet || '') + '">' + esc(x.position || '详见公告') + '</a><span class="ttl">' + esc(x.title) + '</span>' + (x.grad ? '<span class="ttl">' + esc(x.grad) + (x.kind && x.kind !== '校招' ? ' · ' + esc(x.kind) : '') + '</span>' : (x.kind && x.kind !== '校招' && x.kind !== '其他' ? '<span class="ttl">' + esc(x.kind) + '</span>' : '')) + '</td>' +
    '<td style="min-width:110px">' + esc(x.city || '—') + '<span class="ttl fit-' + esc(x.loc_fit) + '">' + esc(x.loc_fit) + (x.loc_note ? '：' + esc(x.loc_note) : '') + '</span></td>' +
    '<td style="min-width:130px">' + sal + '</td><td><div class="score"><span class="bar"><i style="width:' + (x.score || 0) + '%"></i></span><b>' + (x.score || 0) + '</b></div></td>' +
    '<td style="min-width:130px">' + time + '</td><td style="min-width:220px;max-width:340px">' + note + '</td><td class="acts">' + acts + '</td></tr>';
}
function renderResults(){
  renderFilters();
  const list = filtered();
  $('resCount').textContent = '当前条件下 ' + list.length + ' 条' + (curPath !== 'all' ? '（路径：' + ((settings().paths.find(p => p.id === curPath) || {}).name || '') + '）' : '') + ' · 库里共 ' + items.length + ' 条';
  $('resRows').innerHTML = list.slice(0, shown).map(rowHtml).join('') || '<tr><td colspan="10" class="muted" style="padding:18px">没有符合条件的岗位。' +
    (items.length ? '可以换个批次，或关掉上面“只看”里的开关。' : '点上面的“开始找新岗位”。') + '</td></tr>';
  $('moreRows').hidden = list.length <= shown;
  $('selAll').checked = list.length > 0 && list.slice(0, shown).every(x => sel.has(x.id));
  syncButtons();
}
$('moreRows').onclick = () => { shown += 200; renderResults(); };
$('resRows').addEventListener('change', e => { const id = e.target.dataset.sel; if(!id) return; if(e.target.checked) sel.add(id); else sel.delete(id); syncButtons(); });
$('selAll').onchange = e => { filtered().slice(0, shown).forEach(x => e.target.checked ? sel.add(x.id) : sel.delete(x.id)); renderResults(); };
$('resRows').addEventListener('click', e => {
  const b = e.target.closest('button[data-act]'); if(!b) return;
  const id = b.dataset.id;
  if(b.dataset.act === 'deep') deepRead([id]);
  else work(async () => {
    await api('/api/finder/status', {ids: [id], status: b.dataset.act === 'dismiss' ? 'dismissed' : 'new'});
    await loadItems(); status(b.dataset.act === 'dismiss' ? '已忽略。可以在“状态：已忽略”里找回。' : '已改回待筛选。');
  });
});
function syncButtons(){
  const n = sel.size;
  $('selCount').textContent = n ? '已选 ' + n + ' 条' : '先勾选岗位';
  $('footer').hidden = !draft.length;
  $('fSummary').textContent = draft.length ? '导入草稿里有 ' + draft.length + ' 行，还没写入岗位表' : '';
  if(busy) return;  // 短操作进行中：按钮都锁着，结束时会再同步一次
  ['bDraft', 'bDismiss', 'bRestore'].forEach(id => { $(id).disabled = !n; });
  $('bDeep').disabled = running || !n;
  $('bDeep').title = running ? '正在运行，等这次做完（或点“停止”）再深读' : '';
  ['runGo', 'pendGo', 'pendClear', 'ptGo'].forEach(id => { $(id).disabled = running; });
  document.querySelectorAll('#resRows button[data-act="deep"], #pathEditor button[data-act="ai"]').forEach(b => { b.disabled = running; });
}
function deepRead(ids){
  return runJob(async () => {
    $('runLog').replaceChildren();
    const ok = await deepLoop(ids, 'd' + Date.now().toString(36), curFocus(), $('extra').value.trim());
    status((stopReq ? '已停止。' : '深读完成。') + '成功 ' + ok + ' / ' + ids.length + ' 条，结果已更新到表格里。');
    try{ await refresh(); }catch(e){}
  });
}
$('bDeep').onclick = () => { const ids = [...sel]; if(ids.length > 20 && !confirm('一次深读 ' + ids.length + ' 条会花不少 token，确定吗？')) return; deepRead(ids); };
$('bDismiss').onclick = () => work(async () => { const j = await api('/api/finder/status', {ids: [...sel], status: 'dismissed'}); sel.clear(); await loadItems(); status('已忽略 ' + j.changed + ' 条。'); });
$('bRestore').onclick = () => work(async () => { const j = await api('/api/finder/status', {ids: [...sel], status: 'new'}); sel.clear(); await loadItems(); status('已改回待筛选 ' + j.changed + ' 条。'); });
function renderPending(){
  $('pendBox').hidden = !pending;
  $('pendText').textContent = '还有 ' + pending + ' 条搜到但还没交给 AI 的结果（上次中途停止，或超出了每次的上限）。';
}
$('pendClear').onclick = () => work(async () => {
  if(!confirm('放弃这 ' + pending + ' 条？它们会记为“见过”，以后不会再交给 AI。')) return;
  const j = await api('/api/finder/clear-pending', {}); await refresh(); status('已放弃 ' + j.cleared + ' 条。');
});
function renderSkips(){
  $('skipList').innerHTML = skips.length ? '<p class="muted">最近 ' + skips.length + ' 条。这些没有交给 AI；要看哪条，点链接自己打开。</p><table><tbody>' + skips.slice(0, 300).map(s =>
    '<tr><td class="muted" style="white-space:nowrap">' + esc(s.time) + '</td><td>' + esc(s.why) + '</td><td><a href="' + esc(s.url) + '" target="_blank" rel="noopener noreferrer">' + esc(s.title || s.url) + '</a></td><td class="muted">' + esc(s.date || '') + '</td></tr>').join('') + '</tbody></table>' : '<p class="muted">还没有。</p>';
}

// ---------------------------------------------------------------- 导入草稿 → 岗位表
function saveDraft(){ save('td-finder-draft', draft); syncButtons(); }
function invalidate(){ token = null; $('dApply').hidden = true; $('dPreview').hidden = true; $('dPreview').replaceChildren(); }
$('bDraft').onclick = () => work(async () => {
  const j = await api('/api/finder/draft', {ids: [...sel]});
  const have = new Set(draft.map(r => r._finder));
  const add = j.rows.filter(r => !have.has(r._finder));
  draft = draft.concat(add); saveDraft(); invalidate(); renderDraft();
  status('已加入导入草稿 ' + add.length + ' 行' + (j.rows.length > add.length ? '（' + (j.rows.length - add.length) + ' 行本来就在草稿里）' : '') + '。核对后点“查看与岗位表的差异”。');
  $('draftCard').scrollIntoView({behavior: 'smooth'});
});
$('fGoDraft').onclick = () => $('draftCard').scrollIntoView({behavior: 'smooth'});
function renderDraft(){
  $('draftCard').hidden = !draft.length;
  $('dCount').textContent = '共 ' + draft.length + ' 行，已勾选 ' + draft.filter(r => r._selected !== false).length + ' 行';
  $('dRows').innerHTML = draft.map((r, i) => '<tr><td><input type="checkbox" data-i="' + i + '" data-k="_selected"' + (r._selected !== false ? ' checked' : '') + ' aria-label="选择第 ' + (i + 1) + ' 行"></td>' +
    '<td style="min-width:150px">' + (r._issues || []).map(x => '<span class="issue">' + esc(x) + '</span>').join('') + '</td>' +
    FIELDS.map(k => k === '单位性质'
      ? '<td><select data-i="' + i + '" data-k="单位性质" aria-label="第 ' + (i + 1) + ' 行单位性质">' + NATURE_OPTS.map(o => '<option value="' + o + '"' + (o === (r[k] || '') ? ' selected' : '') + '>' + (o || '不填') + '</option>').join('') + '</select></td>'
      : '<td class="' + (k === '投递网址' ? 'w3' : (['可投递岗位', '备注', '单位名称'].includes(k) ? 'w2' : '')) + '"><input type="text" data-i="' + i + '" data-k="' + k + '" value="' + esc(r[k]) + '" aria-label="第 ' + (i + 1) + ' 行' + k + '"' + (k === '投递网址' ? ' spellcheck="false"' : '') + '></td>').join('') + '</tr>').join('');
  $('dAll').checked = draft.length > 0 && draft.every(r => r._selected !== false);
  syncButtons();
}
$('dRows').addEventListener('input', e => {
  const t = e.target; if(!t.dataset.k) return;
  const r = draft[+t.dataset.i];
  r[t.dataset.k] = t.type === 'checkbox' ? t.checked : t.value;
  if(TD_PREVIEW.KEY_FIELDS.includes(t.dataset.k)) delete r._target;
  if(token) status('内容已修改，刚才的差异已作废。改完后请再点“查看与岗位表的差异”。');
  invalidate(); saveDraft();
  $('dCount').textContent = '共 ' + draft.length + ' 行，已勾选 ' + draft.filter(x => x._selected !== false).length + ' 行';
});
$('dAll').onchange = e => { draft.forEach(r => r._selected = e.target.checked); invalidate(); saveDraft(); renderDraft(); };
$('dFillOnly').onchange = () => invalidate();
$('dClear').onclick = () => { if(confirm('清空导入草稿？岗位表和找到的岗位都不受影响。')){ draft = []; invalidate(); saveDraft(); renderDraft(); status('草稿已清空。'); } };
function precheck(rows){
  const out = [];
  rows.forEach((r, i) => {
    const name = r['单位名称'] || ('第 ' + (i + 1) + ' 个勾选行');
    if(!String(r['单位名称'] || '').trim() || !String(r['可投递岗位'] || '').trim()) out.push(name + '：缺少单位名称或岗位');
    const u = String(r['投递网址'] || '').trim();
    if(u && (!/^https?:\/\/[^/\s]+/.test(u) || /\s|…|\.\.\./.test(u))) out.push(name + '：网址不完整');
  });
  return out;
}
async function runPreview(focus){
  const selected = draft.filter(r => r._selected !== false);
  if(!selected.length) throw Error('请至少勾选一行。');
  const problems = precheck(selected);
  if(problems.length) throw Error('这些行还不能导入，请补全或取消勾选：\n' + problems.slice(0, 8).join('\n'));
  status('正在比对岗位表…');
  const fillOnly = $('dFillOnly').checked;
  const rows = selected.map(r => { const o = {}; FIELDS.forEach(k => o[k] = String(r[k] || '').trim()); if(r._target) o._target = r._target; if(fillOnly) o._fillOnly = true; return o; });
  const j = await api('/api/import/preview', {rows, source: 'AI找工作'});
  token = j.token;
  const c = TD_PREVIEW.counts(j.items), box = $('dPreview');
  box.hidden = false;
  box.innerHTML = TD_PREVIEW.html(j.items, {fillOnly, note: '人工填写的星标、投递状态、备注和已有的 AI 解读不会被改动。单位相同或相近的，请在“匹配方式”里选：新增，还是' + (fillOnly ? '补入' : '更新') + '哪一条。'});
  TD_PREVIEW.bind(box, {
    onMatch: (i, v) => { const r = selected[i]; if(v) r._target = v; else delete r._target; saveDraft(); rerun(i); },
    onEdit: i => { TD_PREVIEW.focusRow($('dRows'), draft.indexOf(selected[i])); status('已回到草稿里的这一行。改完后再点“查看与岗位表的差异”。'); },
    onSkip: i => { selected[i]._selected = false; invalidate(); saveDraft(); renderDraft(); if(draft.some(r => r._selected !== false)) rerun(-1); else status('已取消全部勾选。'); },
    onBack: () => { $('draftCard').scrollIntoView({behavior: 'smooth'}); status('已回到草稿。'); }});
  $('dApply').hidden = !c.writes || !!c.pending;
  $('dApply').textContent = '确认写入 ' + c.writes + ' 条变化';
  status(c.pending ? '还有 ' + c.pending + ' 行需要选择匹配方式（橙色卡片）。' : (c.writes ? '差异已生成。核对后点“确认写入”。' : '没有需要写入的变化：这些岗位已经在岗位表里了。可以点下面的“标记为已导入”。'));
  if(!c.writes && !c.pending){
    box.insertAdjacentHTML('beforeend', '<div class="row" style="margin-top:10px"><button id="dMarkOnly">把勾选的标记为“已导入”（不写岗位表）</button></div>');
    $('dMarkOnly').onclick = () => work(async () => { const m = await markImported([], selected); status('已标记 ' + m.done + ' 条为“已导入”。'); });
  }
  if(focus >= 0) TD_PREVIEW.showCard(box, focus); else if(focus === -2) box.scrollIntoView({behavior: 'smooth'});
}
function rerun(focus){ work(async () => { token = null; $('dApply').hidden = true; await runPreview(focus); }); }
$('dCompare').onclick = () => rerun(-2);
async function markImported(created, rows){
  const j = await api('/api/finder/imported', {rows: rows.map(r => Object.assign({_finder: r._finder}, Object.fromEntries(FIELDS.map(k => [k, r[k] || ''])))), created, write_ai: $('dWriteAi').checked});
  const done = new Set(j.linked.filter(x => x.ok).map(x => x.id));
  draft = draft.filter(r => !done.has(r._finder)); saveDraft(); renderDraft();
  const miss = j.linked.filter(x => !x.ok);
  await loadItems();
  return {done: done.size, miss, ai: j.ai_written.length};
}
$('dApply').onclick = () => work(async () => {
  if(!token) throw Error('请重新查看差异。');
  status('正在备份、写入并回读核验…');
  const rows = draft.filter(r => r._selected !== false);
  const j = await api('/api/import/apply', {token});
  token = null; $('dApply').hidden = true;
  const m = await markImported(j.created, rows);
  $('dPreview').hidden = false;
  $('dPreview').innerHTML = '<h2>已写入并核验</h2><p>新增 ' + j.created.length + ' 条' + (j.created.length ? '（' + esc(j.created.slice(0, 12).join('、')) + (j.created.length > 12 ? ' 等' : '') + '）' : '') + '，更新 ' + j.updated.length + ' 条，岗位表共 ' + j.total + ' 条。' +
    (m.ai ? '另把 AI 的判断写进了 ' + m.ai + ' 条新建行的 AI 列。' : '') + '</p>' + (m.miss.length ? '<p class="notice">' + m.miss.map(x => esc(x.message)).join('<br>') + '</p>' : '') +
    '<p class="muted">备份：' + esc(j.backup) + '</p><a href="/">去岗位库查看</a>';
  status('完成。找到的岗位里已标为“已导入”' + m.done + ' 条；原有的投递状态和人工备注没有改动。');
});

// ---------------------------------------------------------------- 运行记录
async function loadRuns(){
  const j = await api('/api/finder/runs', {});
  $('runsList').innerHTML = j.runs.length ? '<div class="scroll" style="max-height:360px"><table><thead><tr><th>时间</th><th>搜索</th><th>结果</th><th>新结果</th><th>规则挡掉</th><th>AI 初筛</th><th>留下</th><th>深读</th><th>token（入 / 出 / 缓存命中）</th><th>搜索费用≈</th><th>模型</th><th>出错</th></tr></thead><tbody>' +
    j.runs.map(r => '<tr><td>' + esc(r.time) + '</td><td>' + r.searches + '</td><td>' + r.hits + '</td><td>' + r.new + '</td><td>' + r.skipped + '</td><td>' + r.triaged + '</td><td>' + r.kept + '</td><td>' + r.deep + '</td><td>' + r.tin + ' / ' + r.tout + (r.cached ? ' / ' + r.cached : '') + '</td><td>¥' + r.cost + '</td><td class="small">' + esc(r.models.join('；')) + '</td><td>' + (r.errors || '') + '</td></tr>').join('') + '</tbody></table></div>' : '<p class="muted">还没有运行过。</p>';
}
$('runsBox').addEventListener('toggle', () => { if($('runsBox').open) work(loadRuns); });

// ---------------------------------------------------------------- 设置
function renderSettingsBox(){
  const s = settings();
  $('engList').innerHTML = S.engines.map(e => '<label class="inline" style="margin:6px 0"><input type="radio" name="engine" value="' + e.id + '"' + (e.id === s.engine ? ' checked' : '') + '> <b>' + esc(e.label) + '</b>' +
    '<span class="' + (e.configured ? 'good' : 'warn') + '" style="font-size:12px">（' + esc(e.provider_label) + (!e.provider ? ' · 不要密钥、不花搜索费' : e.configured ? ' 密钥已配置' : ' 还没有密钥') + '）</span><span class="muted">' + esc(e.hint) + '</span></label>').join('');
  $('bSearches').value = s.budget.searches; $('bPer').value = s.budget.per_query; $('bAi').value = s.budget.ai_items; $('bWorkers').value = s.budget.workers; $('bGap').value = s.budget.min_gap_hours; $('bReview').value = s.review_days || 10;
  $('dAuto').value = s.deep.auto_n; $('dMin').value = s.deep.auto_min; $('dFetch').checked = s.deep.fetch_fallback;
  $('dTrace').checked = s.deep.trace !== false; $('dTraceSearch').checked = s.deep.trace_search !== false;
  $('blockList').value = s.blocklist.join('\n');
  renderChanEdit(JSON.parse(JSON.stringify(s.channels)));
  renderAiBox();
}
let chanDraft = [];
function renderChanEdit(list){
  chanDraft = list;
  $('chanEdit').innerHTML = chanDraft.map((c, i) => '<div class="pathed" data-ci="' + i + '"><div class="grid" style="grid-template-columns:70px 130px 1fr 1fr 160px 1fr 50px">' +
    '<label class="inline"><input type="checkbox" data-f="on"' + (c.on ? ' checked' : '') + '> 打开</label><input type="text" data-f="label" value="' + esc(c.label) + '" aria-label="渠道名称" maxlength="12">' +
    '<input type="text" data-f="sub" value="' + esc(c.sub) + '" aria-label="说明" placeholder="说明">' +
    '<input type="text" data-f="sites" value="' + esc(c.sites.join(' ')) + '" aria-label="限定网站" placeholder="限定网站（空格分隔，空着 = 不限）" spellcheck="false">' +
    '<input type="text" data-f="zhipu_domain" value="' + esc(c.zhipu_domain) + '" aria-label="智谱限定域名" placeholder="智谱：限定域名" spellcheck="false">' +
    '<input type="text" data-f="words" value="' + esc(c.words) + '" aria-label="智谱追加关键词" placeholder="智谱：追加关键词">' +
    '<button class="small" data-del="' + i + '" aria-label="删除渠道">删</button></div></div>').join('');
}
$('chanEdit').addEventListener('input', e => {
  const box = e.target.closest('[data-ci]'); if(!box) return;
  const c = chanDraft[+box.dataset.ci], f = e.target.dataset.f;
  if(f === 'on') c.on = e.target.checked; else if(f === 'sites') c.sites = e.target.value.split(/[\s,，、]+/).filter(Boolean); else c[f] = e.target.value;
});
$('chanEdit').addEventListener('click', e => { const b = e.target.closest('[data-del]'); if(b){ chanDraft.splice(+b.dataset.del, 1); renderChanEdit(chanDraft); } });
$('chanAdd').onclick = () => { chanDraft.push({id: '', label: '新渠道', sub: '', sites: [], zhipu_domain: '', words: '', exclude: [], on: true}); renderChanEdit(chanDraft); };
$('setSave').onclick = () => work(async () => {
  const eng = document.querySelector('input[name="engine"]:checked');
  const patch = {engine: eng ? eng.value : settings().engine,
    budget: {searches: +$('bSearches').value, per_query: +$('bPer').value, ai_items: +$('bAi').value, workers: +$('bWorkers').value, min_gap_hours: +$('bGap').value},
    deep: {auto_n: +$('dAuto').value, auto_min: +$('dMin').value, fetch_fallback: $('dFetch').checked, trace: $('dTrace').checked,
           trace_search: $('dTraceSearch').checked, trace_fetch: settings().deep.trace_fetch},
    channels: chanDraft, blocklist: $('blockList').value.split(/\s+/).filter(Boolean), review_days: +$('bReview').value || 10};
  await saveSettings(patch);
  S = await api('/api/finder/state', {}); renderHead(); renderChannels(); renderSettingsBox();
  $('setMsg').textContent = '已保存'; status('设置已保存。数值超出范围的已自动调整到允许的范围。');
});
// ---- 这个功能用的 AI（跟随全局 / 单独设置；单独设置时图像识别与信息处理可分可合）
async function loadAiStatus(){ AIS = await api('/api/ai/status', {}); }
function provOptions(cur){ return AIS.providers.map(p => '<option value="' + p.id + '"' + (p.id === cur ? ' selected' : '') + '>' + esc(p.label) + (p.configured ? '' : '（未配置密钥）') + '</option>').join(''); }
function canList(p){ return p.model_list === 'builtin' || (p.configured && (p.id !== 'custom' || AIS.custom.base)); }
function loadModels(pid){
  if(modelLists[pid]) return Promise.resolve(modelLists[pid]);
  return api('/api/ai/models', {provider: pid}).then(j => (modelLists[pid] = j));
}
function fillPicker(sel, input, list, forVision){
  if(!list || !(list.models || []).length){ sel.hidden = true; input.hidden = false; return; }
  const cur = input.value.trim(), rank = m => m.vision === true ? 0 : m.vision === false ? 2 : 1;
  const ms = list.models.slice(); if(forVision) ms.sort((a, b) => rank(a) - rank(b) || a.id.localeCompare(b.id));
  const tag = m => forVision ? (m.vision === true ? '（支持图片）' : m.vision === false ? '（不支持图片，不能用来看图）' : '') : (m.vision === true ? '（多模态）' : '');
  let html = ms.map(m => '<option value="' + esc(m.id) + '"' + (m.id === cur ? ' selected' : '') + '>' + esc(m.id) + (m.name ? ' · ' + esc(m.name) : '') + tag(m) + '</option>').join('');
  if(cur && !ms.some(m => m.id === cur)) html = '<option value="' + esc(cur) + '" selected>' + esc(cur) + '（当前设置）</option>' + html;
  sel.innerHTML = html + '<option value="' + MANUAL + '"' + (cur ? '' : ' selected') + '>手动输入…</option>';
  sel.hidden = false; input.hidden = sel.value !== MANUAL;
}
function pickerFor(provSel, pick, input, forVision){
  const p = AIS.providers.find(x => x.id === provSel.value);
  pick.hidden = true; input.hidden = false;
  if(p && canList(p) && $('setBox').open) loadModels(p.id).then(j => { if(provSel.value === p.id) fillPicker(pick, input, j, forVision); }).catch(() => {});
}
function renderAiBox(){
  const a = S.ai;
  document.querySelectorAll('input[name="aiFollow"]').forEach(r => { r.checked = (r.value === 'follow') === a.follow; });
  $('aiNow').textContent = '现在：' + a.name;
  $('aiOwn').hidden = a.follow;
  if(a.follow || !AIS) return;
  $('vProv').innerHTML = provOptions(a.active); $('vModel').value = a.models[a.active] || '';
  document.querySelectorAll('input[name="tMode"]').forEach(r => { r.checked = (r.value === 'separate') === a.text.separate; });
  $('tBox').hidden = !a.text.separate;
  $('tProv').innerHTML = provOptions(a.text.provider); $('tModel').value = a.text.models[a.text.provider] || '';
  pickerFor($('vProv'), $('vPick'), $('vModel'), true); pickerFor($('tProv'), $('tPick'), $('tModel'), false);
  keyWarn();
}
function keyWarn(){
  if(!AIS) return;
  const need = [$('vProv').value].concat(document.querySelector('input[name="tMode"]:checked')?.value === 'separate' ? [$('tProv').value] : []);
  const miss = [...new Set(need)].map(id => AIS.providers.find(p => p.id === id)).filter(p => p && !p.configured).map(p => p.label);
  $('aiKeyWarn').hidden = !miss.length;
  $('aiKeyWarn').innerHTML = miss.length ? esc(miss.join('、')) + ' 还没有配置 API Key：请到 <a href="/tools#settings">AI 设置</a> 选中这家、填好密钥并保存。' : '';
}
$('setBox').addEventListener('toggle', () => { if($('setBox').open && !S.ai.follow) work(async () => { await loadAiStatus(); renderAiBox(); }); });
document.querySelectorAll('input[name="aiFollow"]').forEach(r => r.addEventListener('change', e => work(async () => {
  const follow = e.target.value === 'follow';
  await api('/api/ai/settings', {scope: 'finder', follow});
  await loadAiStatus(); S = await api('/api/finder/state', {}); renderHead(); renderAiBox();
  status(follow ? 'AI找工作改为跟随全局 AI 设置。' : 'AI找工作改为单独设置：先以全局设置为起点，改好后点“保存模型设置”。');
})));
document.querySelectorAll('input[name="tMode"]').forEach(r => r.addEventListener('change', e => { $('tBox').hidden = e.target.value !== 'separate'; keyWarn(); }));
$('vProv').onchange = () => { const p = AIS.providers.find(x => x.id === $('vProv').value); $('vModel').value = (S.ai.models || {})[p.id] || p.model || ''; pickerFor($('vProv'), $('vPick'), $('vModel'), true); keyWarn(); };
$('tProv').onchange = () => { const p = AIS.providers.find(x => x.id === $('tProv').value); $('tModel').value = (S.ai.text.models || {})[p.id] || p.text_model || ''; pickerFor($('tProv'), $('tPick'), $('tModel'), false); keyWarn(); };
[['vPick', 'vModel'], ['tPick', 'tModel']].forEach(([s, i]) => $(s).addEventListener('change', () => {
  if($(s).value === MANUAL){ $(i).hidden = false; $(i).focus(); } else { $(i).value = $(s).value; $(i).hidden = true; }
}));
async function aiSave(){
  const separate = document.querySelector('input[name="tMode"]:checked')?.value === 'separate';
  const body = {scope: 'finder', follow: false, active: $('vProv').value, provider: $('vProv').value, model: $('vModel').value.trim(), text_separate: separate};
  if(separate){ body.text_provider = $('tProv').value; body.text_model = $('tModel').value.trim(); }
  await api('/api/ai/settings', body);
  S = await api('/api/finder/state', {}); renderHead(); $('aiNow').textContent = '现在：' + S.ai.name;
}
$('aiSave').onclick = () => work(async () => { await aiSave(); $('aiMsg').textContent = '已保存'; status('AI找工作的模型已保存：' + S.ai.name); });
$('aiTestV').onclick = () => work(async () => { await aiSave(); $('aiMsg').textContent = '正在测试…'; const j = await api('/api/ai/test', {scope: 'finder', role: 'vision', provider: $('vProv').value}); $('aiMsg').textContent = j.message; status(j.message); });
$('aiTestT').onclick = () => work(async () => {
  await aiSave(); $('aiMsg').textContent = '正在测试…';
  const separate = S.ai.text.separate;
  const j = await api('/api/ai/test', separate ? {scope: 'finder', role: 'text', provider: $('tProv').value} : {scope: 'finder', role: 'vision', provider: $('vProv').value});
  $('aiMsg').textContent = j.message + (separate ? '' : '（信息处理与图像识别同一个模型）'); status(j.message);
});

// ---------------------------------------------------------------- 启动
(async function init(){
  try{
    await loadState();
    await loadItems();
    renderDraft();
    const c = S.stats.counts;
    status(items.length ? '已读取：待筛选 ' + (c.new || 0) + ' 条。选好路径和侧重点后点“开始找新岗位”，只会搜新的。' : (settings().paths.length ? '准备就绪。看看侧重点和渠道，然后点“开始找新岗位”。第一次建议先只选一条路径试试。' : '先完成第一步：写下求职目标，让 AI 按简历生成方向。'));
  }catch(e){ status(e.message, true); }
})();
window.addEventListener('beforeunload', e => { if(running){ e.preventDefault(); e.returnValue = ''; } });
