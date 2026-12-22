// 招聘信息识别 / 笔面试→日历 / AI 设置。密钥不进入浏览器存储。
'use strict';
const $ = id => document.getElementById(id);
const FIELDS = ['更新日期', '单位性质', '单位名称', '可投递岗位', '工作地点', '投递截止时间', '投递网址', '备注'];
const TABS = ['recruit', 'exam', 'settings'];
const SOURCE = {recruit: '招聘信息识别'};
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
let tab = 'recruit', busy = false, token = null, aiStatus = null, jobs = [];
const drafts = {recruit: []};
const images = {recruit: [], exam: []};   // {name, thumb, parts:[dataURL], qr:[text]}
let events = [];

function status(s, error = false){ $('status').textContent = s; $('status').className = error ? 'error' : ''; }
const api = (path, body) => TD.post(path, body);
async function work(fn){
  if(busy) return;
  busy = true;
  document.querySelectorAll('button').forEach(b => b.disabled = true);
  try{ await fn(); }catch(e){ status(e.message, true); }
  finally{
    busy = false;
    document.querySelectorAll('button').forEach(b => b.disabled = false);
    syncDraftButtons();
  }
}
function today(){ const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); }

// ---------------------------------------------------------------- 标签页
function showTab(){
  const h = location.hash.replace('#', '');
  tab = TABS.includes(h) ? h : 'recruit';
  document.querySelectorAll('[data-tab]').forEach(el => el.hidden = el.dataset.tab !== tab);
  const hasDraft = tab in drafts;
  $('draftArea').hidden = !hasDraft || !drafts[tab].length;
  $('footer').hidden = !hasDraft;
  invalidate();
  if(hasDraft) renderDraft();
  if(tab === 'settings') loadSettings();
  if(tab === 'exam') renderEvents();
  document.title = ({recruit: '招聘信息识别', exam: '笔面试→日历', settings: 'AI 设置'})[tab] + ' · 投递台';
}
window.addEventListener('hashchange', showTab);

// ---------------------------------------------------------------- 草稿表
function rows(){ return drafts[tab] || []; }
function saveDraft(){ try{ localStorage.setItem('td-draft-' + tab, JSON.stringify(rows())); }catch(e){} }
function invalidate(){ token = null; $('dApply').hidden = true; $('dPreview').hidden = true; $('dPreview').replaceChildren(); }
function syncDraftButtons(){ $('dCompare').disabled = busy || !(tab in drafts) || !rows().some(r => r._selected !== false); }
function renderDraft(){
  const rs = rows();
  $('draftArea').hidden = !rs.length;
  $('dCount').textContent = '共 ' + rs.length + ' 行，已勾选 ' + rs.filter(r => r._selected !== false).length + ' 行';
  $('dSummary').textContent = rs.length ? rs.length + ' 行待核对' : '还没有草稿';
  $('dRows').innerHTML = rs.map((r, i) => '<tr><td><input type="checkbox" data-i="' + i + '" data-k="_selected" ' + (r._selected !== false ? 'checked' : '') + ' aria-label="选择第 ' + (i + 1) + ' 行"></td>' +
    '<td style="min-width:150px">' + (r._issues || []).map(x => '<span class="issue">' + esc(x) + '</span>').join('') +
    (r._rawLink && !r['投递网址'] ? '<details><summary class="muted">原链接</summary><span class="qr">' + esc(r._rawLink) + '</span></details>' : '') + '</td>' +
    FIELDS.map(k => '<td class="' + (k === '投递网址' ? 'w3' : (k === '可投递岗位' || k === '备注' || k === '单位名称') ? 'w2' : '') + '"><input type="text" aria-label="第 ' + (i + 1) + ' 行' + k + '" data-i="' + i + '" data-k="' + k + '" value="' + esc(r[k]) + '"' + (k === '投递网址' ? ' spellcheck="false"' : '') + '></td>').join('') + '</tr>').join('');
  $('dAll').checked = rs.length > 0 && rs.every(r => r._selected !== false);
  syncDraftButtons();
}
$('dRows').addEventListener('input', e => {
  const t = e.target; if(!t.dataset.k) return;
  const r = rows()[+t.dataset.i];
  r[t.dataset.k] = t.type === 'checkbox' ? t.checked : t.value;
  if(TD_PREVIEW.KEY_FIELDS.includes(t.dataset.k)) delete r._target;
  if(token) status('内容已修改，刚才的差异已作废。改完后请再点“查看与岗位表的差异”。');
  invalidate(); saveDraft(); syncDraftButtons();
  $('dCount').textContent = '共 ' + rows().length + ' 行，已勾选 ' + rows().filter(x => x._selected !== false).length + ' 行';
});
$('dAll').onchange = e => { rows().forEach(r => r._selected = e.target.checked); invalidate(); saveDraft(); renderDraft(); };
$('dAdd').onclick = () => { rows().push({_selected: true, '更新日期': today(), '投递截止时间': '未披露', _issues: []}); invalidate(); saveDraft(); renderDraft(); };
$('dClear').onclick = () => { if(confirm('清空这一页的导入草稿？岗位表不受影响。')){ drafts[tab] = []; invalidate(); saveDraft(); renderDraft(); status('草稿已清空。'); } };
$('dFill').onclick = () => { rows().filter(r => r._selected !== false).forEach(r => { if(!r['更新日期']) r['更新日期'] = $('dDate').value; if(!r['单位性质']) r['单位性质'] = $('dType').value; }); invalidate(); saveDraft(); renderDraft(); };
$('dFillOnly').onchange = () => { invalidate(); };
$('dExport').onclick = () => {
  const text = [FIELDS.join('\t'), ...rows().map(r => FIELDS.map(k => String(r[k] || '').replace(/[\t\r\n]/g, ' ')).join('\t'))].join('\n');
  const url = URL.createObjectURL(new Blob(['﻿' + text], {type: 'text/tab-separated-values;charset=utf-8'}));
  const a = document.createElement('a'); a.href = url; a.download = SOURCE[tab] + '草稿.tsv'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
};
function precheck(selected){
  const problems = [];
  selected.forEach((r, i) => {
    const name = r['单位名称'] || ('第 ' + (i + 1) + ' 个勾选行');
    if(!String(r['单位名称'] || '').trim() || !String(r['可投递岗位'] || '').trim()) problems.push(name + '：缺少单位名称或岗位');
    const u = String(r['投递网址'] || '').trim();
    if(u && (!/^https?:\/\/[^/\s]+/.test(u) || /\s|…|\.\.\./.test(u))) problems.push(name + '：网址不完整');
  });
  return problems;
}
// 比对岗位表。匹配方式选错了可以在卡片上直接重选（立即重新比对），也可以回到草稿改内容，或单独排除某一行。
async function runPreview(focus){
  const selected = rows().filter(r => r._selected !== false);
  if(!selected.length) throw Error('请至少勾选一行。');
  const problems = precheck(selected);
  if(problems.length) throw Error('这些行还不能导入，请补全或取消勾选：\n' + problems.slice(0, 8).join('\n') + (problems.length > 8 ? '\n……共 ' + problems.length + ' 处' : ''));
  status('正在比对岗位表…');
  const fillOnly = $('dFillOnly').checked;
  const payload = selected.map(r => { const o = {}; FIELDS.forEach(k => o[k] = String(r[k] || '').trim()); if(r._target) o._target = r._target; if(fillOnly) o._fillOnly = true; return o; });
  const j = await api('/api/import/preview', {rows: payload, source: SOURCE[tab]});
  token = j.token;
  const c = TD_PREVIEW.counts(j.items), box = $('dPreview');
  box.hidden = false;
  box.innerHTML = TD_PREVIEW.html(j.items, {fillOnly, note: '人工填写的星标、投递状态、备注和已有的 AI 解读不会被改动。单位相同或相近的，请在“匹配方式”里选：新增，还是' + (fillOnly ? '补入' : '更新') + '哪一条。'});
  TD_PREVIEW.bind(box, {
    onMatch: (i, v) => { const r = selected[i]; if(v) r._target = v; else delete r._target; saveDraft(); rerun(i); },
    onEdit: i => { TD_PREVIEW.focusRow($('dRows'), rows().indexOf(selected[i])); status('已回到草稿里的这一行。改完后再点“查看与岗位表的差异”；其他行的匹配选择会保留。'); },
    onSkip: i => { selected[i]._selected = false; invalidate(); saveDraft(); renderDraft(); if(rows().some(r => r._selected !== false)) rerun(-1); else status('已取消全部勾选。需要时在草稿里重新勾选。'); },
    onBack: () => { $('draftArea').scrollIntoView({behavior: 'smooth'}); status('已回到草稿。修改后再点“查看与岗位表的差异”；没改动的话下面的差异仍然有效。'); }});
  $('dApply').hidden = !c.writes || !!c.pending;
  $('dApply').textContent = '确认写入 ' + c.writes + ' 条变化';
  $('dSummary').textContent = '岗位表 ' + j.count + ' 条 · ' + ['新增', '更新', '待选择', '无变化', '重复行'].filter(k => c[k]).map(k => k + ' ' + c[k]).join('，');
  status(c.pending ? '还有 ' + c.pending + ' 行需要选择匹配方式（橙色卡片）。选完会自动重新比对。' : (c.writes ? '差异已生成。核对后点击“确认写入”；选错了可以直接改匹配方式。' : '没有需要写入的变化：这些岗位已经在岗位表里了。'));
  if(focus >= 0) TD_PREVIEW.showCard(box, focus); else if(focus === -2) box.scrollIntoView({behavior: 'smooth'});
}
function rerun(focus){ work(async () => { token = null; $('dApply').hidden = true; await runPreview(focus); }); }
$('dCompare').onclick = () => rerun(-2);
$('dApply').onclick = () => work(async () => {
  if(!token) throw Error('请重新查看差异。');
  status('正在备份、写入并回读核验…');
  const j = await api('/api/import/apply', {token});
  drafts[tab] = drafts[tab].filter(r => r._selected === false);
  saveDraft(); renderDraft(); token = null; $('dApply').hidden = true;
  $('dPreview').hidden = false;
  $('dPreview').innerHTML = '<h2>已写入并核验</h2><p>新增 ' + j.created.length + ' 条' + (j.created.length ? '（' + esc(j.created.slice(0, 12).join('、')) + (j.created.length > 12 ? ' 等' : '') + '）' : '') + '，更新 ' + j.updated.length + ' 条' + (j.restored && j.restored.length ? '（其中 ' + j.restored.length + ' 条从“已清退”恢复）' : '') + '，岗位表共 ' + j.total + ' 条。</p><p class="muted">备份：' + esc(j.backup) + '</p><a href="/">去岗位库查看</a>';
  status('完成。原有的投递状态和人工备注没有改动。');
});

function bindDrop(drop, input, handler){
  drop.onclick = () => input.click();
  drop.onkeydown = e => { if(e.key === 'Enter' || e.key === ' '){ e.preventDefault(); input.click(); } };
  input.onchange = e => handler([...e.target.files]);
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); handler([...e.dataTransfer.files]); };
}

// ---------------------------------------------------------------- 图片：切块 + 浏览器二维码识别
async function fileToImage(file){
  const url = URL.createObjectURL(file);
  try{
    const im = new Image();
    await new Promise((ok, no) => { im.onload = ok; im.onerror = () => no(Error('图片打不开：' + file.name)); im.src = url; });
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
async function browserQR(im){
  if(!('BarcodeDetector' in window)) return [];
  let det;
  try{ det = new BarcodeDetector({formats: ['qr_code']}); }catch(e){ return []; }
  const found = new Set();
  const tryCanvas = async c => { try{ (await det.detect(c)).forEach(b => b.rawValue && found.add(b.rawValue)); }catch(e){} };
  await tryCanvas(canvasOf(im, 0, 0, im.width, im.height, Math.min(1, 4000 / Math.max(im.width, im.height))));
  const side = Math.min(im.width, im.height, 1400);
  if(Math.max(im.width, im.height) > 1.3 * side){
    let n = 0;
    for(let y = 0; y < im.height && n < 60; y += side / 2){
      for(let x = 0; x < im.width && n < 60; x += side / 2){
        const w = Math.min(side, im.width - x), h = Math.min(side, im.height - y);
        if(w < side / 3 || h < side / 3) continue;
        await tryCanvas(canvasOf(im, x, y, w, h, Math.max(1, Math.min(2, 1000 / Math.min(w, h))))); n++;
      }
    }
  }
  return [...found];
}
async function prepareImage(file, maxParts){
  if(!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) throw Error(file.name + '：只支持 PNG / JPEG / WebP。');
  if(file.size > 25 * 1024 * 1024) throw Error(file.name + '：图片超过 25 MB。');
  const im = await fileToImage(file);
  const qr = await browserQR(im);
  const maxW = 1600, tileH = 2200, overlap = 320;
  const scale = Math.min(1, maxW / im.width);
  const parts = [];
  const scaledH = im.height * scale;
  if(scaledH <= tileH * 1.25){
    parts.push(canvasOf(im, 0, 0, im.width, im.height, scale).toDataURL('image/jpeg', 0.9));
  }else{
    const srcTile = tileH / scale, srcStep = (tileH - overlap) / scale;
    for(let y = 0; y < im.height; y += srcStep){
      const h = Math.min(srcTile, im.height - y);
      if(h < 60 && parts.length) break;
      parts.push(canvasOf(im, 0, y, im.width, h, scale).toDataURL('image/jpeg', 0.9));
      if(y + h >= im.height) break;
    }
  }
  if(parts.length > maxParts) throw Error(file.name + '：这张图太长，切成了 ' + parts.length + ' 块，超过单次上限 ' + maxParts + ' 块。请裁成两三段后分别放入。');
  const thumb = canvasOf(im, 0, 0, im.width, Math.min(im.height, im.width * 1.6), Math.min(1, 200 / im.width)).toDataURL('image/jpeg', 0.7);
  return {name: file.name || '粘贴的截图', thumb, parts, qr};
}
function renderThumbs(kind){
  const box = $(kind === 'recruit' ? 'rcThumbs' : 'exThumbs');
  box.innerHTML = images[kind].map((m, i) => '<figure><img src="' + m.thumb + '" alt="' + esc(m.name) + '"><button class="small" data-rm="' + i + '" aria-label="移除 ' + esc(m.name) + '">×</button><figcaption class="muted">' + (m.parts.length > 1 ? '切成 ' + m.parts.length + ' 块' : '1 张') + (m.qr.length ? ' · 二维码 ' + m.qr.length : '') + '</figcaption></figure>').join('');
}
async function addImages(kind, files, limit){
  files = files.filter(f => f && f.type && f.type.startsWith('image/'));
  if(!files.length) return;
  await work(async () => {
    for(const f of files){
      const used = images[kind].reduce((n, m) => n + m.parts.length, 0);
      if(used >= limit) throw Error('图片已达到单次上限（' + limit + ' 块），请先识别这一批。');
      status('正在处理图片 ' + (f.name || '') + ' …');
      images[kind].push(await prepareImage(f, limit - used));
    }
    renderThumbs(kind);
    status('图片已就绪，共 ' + images[kind].reduce((n, m) => n + m.parts.length, 0) + ' 块。');
  });
  renderThumbs(kind);
}
['rcThumbs', 'exThumbs'].forEach(id => $(id).addEventListener('click', e => {
  const b = e.target.closest('[data-rm]'); if(!b || busy) return;
  const kind = id === 'rcThumbs' ? 'recruit' : 'exam';
  images[kind].splice(+b.dataset.rm, 1); renderThumbs(kind);
}));
bindDrop($('rcDrop'), $('rcFile'), files => { addImages('recruit', files, 10); $('rcFile').value = ''; });
const isEml = f => /\.eml$/i.test(f.name || '') || f.type === 'message/rfc822';
bindDrop($('exDrop'), $('exFile'), async files => {
  const emls = files.filter(isEml), imgs = files.filter(f => !isEml(f));
  $('exFile').value = '';
  if(emls.length) await work(async () => { for(const f of emls) await loadEml(f); });
  if(imgs.length) await addImages('exam', imgs, 8);
});
document.addEventListener('paste', e => {
  if(tab !== 'recruit' && tab !== 'exam') return;
  const fs = [...(e.clipboardData?.items || [])].filter(i => i.type.startsWith('image/')).map(i => i.getAsFile());
  if(fs.length){ e.preventDefault(); addImages(tab, fs, tab === 'recruit' ? 10 : 8); }
});

// ---------------------------------------------------------------- 招聘信息识别
function renderSources(j){
  const qr = (j.qrs || []).map(q => '<div class="src"><b>二维码</b>（' + esc(q.kind) + '，' + esc(q.from) + '）<div class="qr">' + esc(q.payload) + (q.final ? '<br>跳转到：' + esc(q.final) : '') + '</div>' +
    (/^https?:\/\//i.test(q.final || q.payload) ? '<button class="small" data-use-url="' + esc(q.final || q.payload) + '">填入勾选行的空白网址</button>' : '') + '</div>').join('');
  const src = (j.sources || []).map(s => '<details class="src"><summary><b>' + esc(s.type) + '</b> ' + esc(s.label) + (s.note ? ' <span class="' + (s.failed ? 'bad' : 'warn') + '">' + esc(s.note) + '</span>' : '') + ' <span class="muted">' + (s.text || '').length + ' 字</span></summary><pre>' + esc(s.text || '（没有读到文字）') + '</pre></details>').join('');
  const warn = (j.warnings || []).map(w => '<p class="notice">' + esc(w) + '</p>').join('');
  $('rcSources').innerHTML = '<h3>读到的材料</h3>' + warn + (qr || '<p class="muted">没有识别到二维码。</p>') + src +
    (j.ai ? '<p class="muted">' + esc(aiUsage(j.ai)) + ' · 输入 ' + j.ai.input + ' / 输出 ' + j.ai.output + ' tokens' + (j.notes ? ' · 模型说明：' + esc(j.notes) : '') + '</p>' : '');
}
$('rcSources').addEventListener('click', e => {
  const b = e.target.closest('[data-use-url]'); if(!b) return;
  let n = 0;
  drafts.recruit.filter(r => r._selected !== false && !String(r['投递网址'] || '').trim()).forEach(r => { r['投递网址'] = b.dataset.useUrl; n++; });
  invalidate(); saveDraft(); renderDraft();
  status(n ? '已填入 ' + n + ' 行。' : '勾选的行都已经有网址了；要替换请直接在表格里改。');
});
function collectRecruit(){
  const urls = $('rcUrls').value.split(/\s+/).map(s => s.trim()).filter(Boolean);
  const parts = images.recruit.flatMap(m => m.parts), qr = [...new Set(images.recruit.flatMap(m => m.qr))];
  return {text: $('rcText').value, urls, images: parts, client_qr: qr};
}
$('rcGo').onclick = () => work(async () => {
  const body = collectRecruit();
  if(!body.text.trim() && !body.urls.length && !body.images.length) throw Error('请先粘贴文字、贴链接或放入截图。');
  body.use_ai = $('rcAi').checked;
  status('正在读取链接、识别图片' + (body.use_ai ? '，并交给 AI 整理（可能需要一两分钟）…' : '…'));
  const j = await api('/api/intake/recruit', body);
  renderSources(j);
  drafts.recruit = drafts.recruit.concat(j.rows);
  invalidate(); saveDraft(); renderDraft();
  status('整理出 ' + j.rows.length + ' 行草稿' + (j.warnings.length ? '，有 ' + j.warnings.length + ' 条提示（见“读到的材料”）' : '') + '。请逐行核对后再查看差异。', j.rows.length === 0);
  if(j.rows.length) $('draftArea').scrollIntoView({behavior: 'smooth'});
});
$('rcQr').onclick = () => work(async () => {
  const parts = images.recruit.flatMap(m => m.parts), local = [...new Set(images.recruit.flatMap(m => m.qr))];
  if(!parts.length) throw Error('请先放入带二维码的图片。');
  status('正在识别二维码…');
  let j = {qrs: [], warnings: []};
  try{ j = await api('/api/intake/qr', {images: parts}); }
  catch(e){ j.warnings.push(e.message); }
  local.forEach(p => { if(!j.qrs.some(q => q.payload === p)) j.qrs.push({payload: p, kind: /^https?:\/\//i.test(p) ? '网址' : '非网址内容', from: '浏览器识别', final: ''}); });
  renderSources({qrs: j.qrs, sources: [], warnings: j.warnings});
  status(j.qrs.length ? '识别到 ' + j.qrs.length + ' 个二维码。' : '没有识别到二维码。小程序码（圆形的）无法解析成网址；也可以把二维码单独截大一点再试。', !j.qrs.length);
});
$('rcClear').onclick = () => { $('rcText').value = ''; $('rcUrls').value = ''; images.recruit = []; renderThumbs('recruit'); $('rcSources').replaceChildren(); status('材料已清空，草稿保留。'); };

// ---------------------------------------------------------------- 笔面试 → 日历
const EV_TEXT = [['单位', '单位 *'], ['岗位', '岗位'], ['轮次', '轮次'], ['日期', '日期 *', 'date'], ['开始', '开始时间', 'time'], ['结束', '结束时间', 'time'], ['星期', '通知写的星期'], ['平台', '平台']];
const EV_TYPES = ['笔试', '测评', 'AI面试', '面试', '宣讲会', '材料提交', '其他'];
function blankEvent(){ return {单位: '', 岗位: '', 类型: '面试', 轮次: '', 日期: '', 开始: '', 结束: '', 星期: '', 形式: '', '地点或链接': '', 平台: '', 携带材料: '', 备注: '', 原文依据: '', 全天: false, 限时任务: false, 年份推断: false, _issues: [], _blocking: [], _alarms: ''}; }
function saveEvents(){ try{ localStorage.setItem('td-exam-events', JSON.stringify(events)); }catch(e){} }
function renderEvents(){
  $('exResult').hidden = !events.length;
  renderProgress();
  $('exEvents').innerHTML = events.map((e, i) => '<div class="ev" data-ev="' + i + '"><div class="row"><b style="flex:1">第 ' + (i + 1) + ' 条</b><button class="small" data-ev-rm="' + i + '">删除这条</button></div>' +
    (e._blocking || []).map(x => '<p class="bad">' + esc(x) + '</p>').join('') + (e._issues || []).map(x => '<p class="warn">' + esc(x) + '</p>').join('') +
    '<div class="grid">' + EV_TEXT.map(([k, label, type]) => '<label>' + label + '<input type="' + (type || 'text') + '" data-k="' + k + '" value="' + esc(e[k]) + '"></label>').join('') +
    '<label>类型<select data-k="类型">' + EV_TYPES.map(t => '<option' + (e['类型'] === t ? ' selected' : '') + '>' + t + '</option>').join('') + '</select></label>' +
    '<label>形式<select data-k="形式">' + ['', '线上', '线下', '电话'].map(t => '<option value="' + t + '"' + (e['形式'] === t ? ' selected' : '') + '>' + (t || '未写明') + '</option>').join('') + '</select></label>' +
    '<label class="wide">地点或链接<input type="text" data-k="地点或链接" spellcheck="false" value="' + esc(e['地点或链接']) + '"></label>' +
    '<label class="wide">携带材料 / 设备要求<input type="text" data-k="携带材料" value="' + esc(e['携带材料']) + '"></label>' +
    '<label class="wide">备注<input type="text" data-k="备注" value="' + esc(e['备注']) + '"></label>' +
    '<label>提醒（提前分钟，逗号分隔；留空用默认）<input type="text" data-k="_alarms" placeholder="如 1440,120,30" value="' + esc(e._alarms) + '"></label>' +
    '</div><div class="row" style="margin-top:8px"><label><input type="checkbox" data-k="全天"' + (e['全天'] ? ' checked' : '') + '> 全天事件</label><label><input type="checkbox" data-k="限时任务"' + (e['限时任务'] ? ' checked' : '') + '> 限时任务（只有截止时间）</label></div>' +
    (e['原文依据'] ? '<p class="muted">通知原文：' + esc(e['原文依据']) + '</p>' : '') + '</div>').join('');
}
$('exEvents').addEventListener('input', e => {
  const box = e.target.closest('[data-ev]'), k = e.target.dataset.k; if(!box || !k) return;
  events[+box.dataset.ev][k] = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
  saveEvents();
});
$('exEvents').addEventListener('click', e => { const b = e.target.closest('[data-ev-rm]'); if(b && !busy){ events.splice(+b.dataset.evRm, 1); saveEvents(); renderEvents(); } });
function mergeChecked(checked){ events = events.map((e, i) => Object.assign({}, e, checked[i], {_alarms: e._alarms || ''})); saveEvents(); renderEvents(); }
function eventPayload(){
  // 投递进度改由“要不要同步更新投递进度”统一处理，导入日历不再回写岗位（避免同一行备注写两遍）
  return events.map(e => { const o = Object.assign({}, e); delete o._job; delete o._status; delete o._issues; delete o._blocking; return o; });
}
$('exGo').onclick = () => work(async () => {
  const body = {text: $('exText').value, images: images.exam.flatMap(m => m.parts), use_ai: $('exAi').checked};
  if(!body.text.trim() && !body.images.length) throw Error('请先粘贴通知文字，或放入通知截图。');
  status('正在识别' + (body.use_ai ? '（AI 阅读通知，可能需要几十秒）…' : '…'));
  const j = await api('/api/exam/extract', body);
  events = events.concat(j.events.map(e => Object.assign(blankEvent(), e)));
  lastNotice = {text: body.text, ocr: j.ocr_text || ''};
  progress = null;
  saveEvents(); saveProgress(); renderEvents();
  $('exNotes').innerHTML = (j.warnings || []).map(w => '<p class="notice">' + esc(w) + '</p>').join('') + (j.ai ? '<p class="muted">' + esc(aiUsage(j.ai)) + (j.notes ? ' · 模型说明：' + esc(j.notes) : '') + '</p>' : '') +
    (j.ocr_text ? '<details class="src"><summary>截图的本机识别文字</summary><pre>' + esc(j.ocr_text) + '</pre></details>' : '');
  let matched = true;
  try{ await suggestProgress(); }
  catch(e){ matched = false; $('exPgNotes').innerHTML = '<p class="notice">没能匹配岗位：' + esc(e.message) + '。核对日程后可以点“按当前日程重新匹配”。</p>'; }
  status('识别出 ' + j.events.length + ' 条日程。' + (matched ? '先看“要不要同步更新投递进度”，' : '') + '再对照原通知核对日程，确认后导入日历。');
  $('exProgress').scrollIntoView({behavior: 'smooth'});
});
$('exAdd').onclick = () => { events.push(blankEvent()); saveEvents(); renderEvents(); $('exResult').scrollIntoView({behavior: 'smooth'}); };
$('exClear').onclick = () => { if(!events.length || confirm('清空通知和下面的日程草稿？已写入日历的不受影响。')){ $('exText').value = ''; images.exam = []; renderThumbs('exam'); events = []; progress = null; lastNotice = {text: '', ocr: ''}; saveEvents(); saveProgress(); renderEvents(); $('exNotes').replaceChildren(); $('exDone').replaceChildren(); $('exPgDone').replaceChildren(); status('已清空。'); } };
async function recheck(){
  if(!events.length) throw Error('还没有日程。');
  const j = await api('/api/exam/check', {events: eventPayload()});
  mergeChecked(j.events);
  const blocked = j.events.filter(e => e._blocking.length).length;
  if(blocked) throw Error('有 ' + blocked + ' 条日程缺少必填项（红色提示），请补全后再导入。');
  return j;
}
$('exRecheck').onclick = () => work(async () => { await recheck(); status('检查通过。橙色提示请再看一眼。'); });
$('exToCal').onclick = () => work(async () => {
  await recheck();
  if(!confirm('把这 ' + events.length + ' 条日程写入 iCloud 日历“' + ($('exCal').value.trim() || '求职') + '”？\n\n' + events.map(e => e['日期'] + ' ' + (e['开始'] || '全天') + '  ' + e['单位'] + ' ' + e['类型']).join('\n'))) return;
  status('正在写入 iCloud 日历… 第一次使用时系统会询问是否允许“终端”访问日历，请选“允许完全访问”。');
  const j = await api('/api/exam/calendar', {events: eventPayload(), calendar: $('exCal').value, replace: $('exReplace').checked});
  const ok = j.results.filter(r => r.ok).length;
  $('exDone').innerHTML = '<h3>写入结果</h3>' + j.results.map(r => '<p class="' + (r.ok ? 'good' : 'bad') + '">' + (r.ok ? '成功' : '失败') + ' · ' + esc(r.title) + ' · ' + esc(r.message) + '</p>').join('') +
    (j.notes || []).map(n => '<p class="warn">' + esc(n) + '</p>').join('') +
    (j.linked || []).map(l => '<p class="' + (l.ok ? 'good' : 'warn') + '">岗位 ' + esc(l.id) + '：' + esc(l.message) + '</p>').join('');
  status(ok === j.results.length ? '全部 ' + ok + ' 条已写入 iCloud 日历。' : '写入 ' + ok + ' 条，失败 ' + (j.results.length - ok) + ' 条，原因见下方。', ok !== j.results.length);
  $('exDone').scrollIntoView({behavior: 'smooth'});
});
$('exCalCheck').onclick = () => work(async () => {
  status('正在检查 iCloud 日历… 第一次使用时系统会询问是否允许“终端”访问日历，请选“允许完全访问”。');
  const j = await api('/api/exam/calendar-status', {calendar: $('exCal').value});
  status(j.message);
});
$('exIcs').onclick = () => work(async () => {
  await recheck();
  const j = await api('/api/exam/ics', {events: eventPayload()});
  const url = URL.createObjectURL(new Blob([j.ics], {type: 'text/calendar;charset=utf-8'}));
  const a = document.createElement('a'); a.href = url; a.download = j.filename; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  status('已下载 ' + j.filename + '。双击它加入日历时，请在弹出的选择里挑 iCloud 下的日历；也可以发到手机上打开。');
});

// ---------------------------------------------------------------- 笔面试 → 投递进度（识别之后先问要不要更新）
// 建议来自 /api/exam/progress-suggest（规则候选 + 大模型匹配）；岗位、状态都能用下拉框改；点“确认更新”才写。
let progress = null;          // {groups, statuses, warnings, ai, done}
let lastNotice = {text: '', ocr: ''};
let archivedJobs = [];
const P_ORDER = ['', '填写中', '已填完', '等待笔试', '笔试完', '等待面试', '面试完', '已拿Offer'];
function saveProgress(){ try{ localStorage.setItem('td-exam-progress', JSON.stringify(progress)); localStorage.setItem('td-exam-notice', JSON.stringify(lastNotice)); }catch(e){} }
function allJobs(){ return jobs.concat(archivedJobs); }
function jobById(id){ return allJobs().find(r => r['岗位ID'] === id); }
function jobAllOptions(){ return allJobs().map(r => '<option value="' + esc(r['岗位ID'] + ' ' + r['单位名称'] + '｜' + String(r['可投递岗位'] || '').slice(0, 30) + '（' + (r['投递状态'] || '未投递') + (r._archive ? '，已清退' : '') + '）') + '">').join(''); }
// 与 progress_match.status_default 一致：会让进度倒退的建议默认“不改”
function statusDefault(proposed, cur){
  cur = cur || '';
  if(!proposed) return ['', ''];
  if(proposed === cur) return ['', '投递状态已经是“' + cur + '”'];
  if(cur === '已拿Offer') return ['', '当前已是“已拿Offer”，默认不改'];
  if(cur === '未通过' || cur === '已放弃') return [proposed, '当前是“' + cur + '”，确认是同一个岗位的新进展再改'];
  const rp = P_ORDER.indexOf(proposed), rc = P_ORDER.indexOf(cur);
  if(rp >= 0 && rc >= 0 && rp < rc && !((proposed === '等待面试' && cur === '面试完') || (proposed === '等待笔试' && cur === '笔试完'))) return ['', '识别为“' + proposed + '”，但当前已是“' + cur + '”，默认不改'];
  return [proposed, ''];
}
function candFromJob(r, g){
  const cur = r['投递状态'] || '', d = statusDefault(g.proposed_status, cur);
  return {id: r['岗位ID'], label: r['岗位ID'] + '｜' + r['单位名称'] + '｜' + String(r['可投递岗位'] || '').slice(0, 30), why: '手动选择', archived: !!r._archive,
    base_ts: +r['更新戳'] || 0, current: {'意向': r['意向'] || '', '投递状态': cur, '投递岗位': r['投递岗位'] || '', '投递日期': r['投递日期'] || '', '关键日期': r['关键日期'] || ''},
    default_status: d[0], status_hint: d[1], fill_position: !!g.position && !r['投递岗位']};
}
function selCand(g){
  const id = g.sel.job;
  if(!id || id.startsWith('__')) return null;
  return g.candidates.find(c => c.id === id) || (jobById(id) ? candFromJob(jobById(id), g) : null);
}
function candDefaults(g){
  const s = g.sel, c = selCand(g);
  if(s.job === '__new'){ s.status = g.proposed_status || ''; s.usePos = false; s.useDate = !!g.key_date; return; }
  if(!c){ s.status = ''; return; }
  s.status = c.default_status || '';
  s.usePos = !!c.fill_position;
  s.useDate = !!g.key_date && g.key_date !== (c.current['关键日期'] || '');
}
function initSel(g){
  g.sel = {job: g.job || '', status: '', useDate: false, date: g.key_date || '', useNote: !!g.note, note: g.note || '', usePos: false, pos: g.position || '', newName: g.company || '', newPos: g.position || ''};
  candDefaults(g);
}
function pgChanges(g){
  const s = g.sel, c = selCand(g), out = [];
  if(s.job !== '__new' && !c) return out;
  const cur = c ? c.current : {};
  if(s.job === '__new') out.push(['岗位库', '没有这条', '新建：' + s.newName.trim() + (s.newPos.trim() ? '｜' + s.newPos.trim() : '')]);
  if(s.status && s.status !== (cur['投递状态'] || '')) out.push(['投递状态', cur['投递状态'] || '未投递', s.status]);
  if(s.useDate && s.date && s.date !== (cur['关键日期'] || '')) out.push(['关键日期', cur['关键日期'] || '空', s.date]);
  if(s.useNote && s.note.trim()) out.push(['备注', '', '追加一行：' + s.note.trim()]);
  if(s.usePos && s.pos.trim() && s.pos.trim() !== (cur['投递岗位'] || '')) out.push(['实际投的岗位', cur['投递岗位'] || '空', s.pos.trim()]);
  if(c && c.archived && out.length) out.push(['所在位置', '已清退', '恢复到岗位库']);
  return out;
}
function pgPreview(g){
  const s = g.sel;
  if(s.job === '__none') return '<p class="muted">这一家不更新。</p>';
  if(s.job !== '__new' && !selCand(g)) return '<p class="muted">先在上面选对应的岗位，这里会列出将要改动的内容。</p>';
  const ch = pgChanges(g);
  if(!ch.length) return '<p class="muted">没有需要改的地方。</p>';
  return '<div class="diff">' + ch.map(x => '<div><small>' + esc(x[0]) + '</small> ' + (x[1] ? '<span class="before">' + esc(x[1]) + '</span> → ' : '') + '<span class="after">' + esc(x[2]) + '</span></div>').join('') + '</div>';
}
function pgHtml(g, gi){
  const s = g.sel, c = selCand(g), statuses = progress.statuses || [];
  const manual = s.job && !s.job.startsWith('__') && !g.candidates.some(x => x.id === s.job) && c;
  const opts = ['<option value=""' + (!s.job ? ' selected' : '') + '>请选择对应的岗位…</option>']
    .concat(g.candidates.map(x => '<option value="' + esc(x.id) + '"' + (s.job === x.id ? ' selected' : '') + '>' + esc(x.label) + '（' + esc(x.current['投递状态'] || '未投递') + (x.archived ? '，已清退' : '') + '）' + (x.id === g.job ? ' ★建议' : '') + '</option>'))
    .concat(manual ? ['<option value="' + esc(s.job) + '" selected>' + esc(c.label) + '（' + esc(c.current['投递状态'] || '未投递') + '，手动选的）</option>'] : [])
    .concat(['<option value="__search"' + (s.job === '__search' ? ' selected' : '') + '>在全部岗位里搜索…</option>'])
    .concat(g.can_create ? ['<option value="__new"' + (s.job === '__new' ? ' selected' : '') + '>岗位库里没有：新建一条</option>'] : [])
    .concat(['<option value="__none"' + (s.job === '__none' ? ' selected' : '') + '>这一家不更新</option>']);
  let h = '<div class="ev pg" data-g="' + gi + '"><div class="row"><b style="flex:1">' + esc(g.company || '没识别出单位') + ' <span class="muted">· ' + esc(g.stage || '') + '</span></b>' +
    (g.source === 'ai' ? '<span class="good">AI 匹配' + (g.confidence ? '（把握' + esc(g.confidence) + '）' : '') + '</span>' : '<span class="muted">按名称规则匹配</span>') + '</div>' +
    (g.why ? '<p class="muted">' + esc(g.why) + '</p>' : '') +
    '<div class="grid"><label class="wide">对应岗位<select data-p="job">' + opts.join('') + '</select></label>';
  if(s.job === '__search') h += '<label class="wide">搜索岗位（输入单位名，从提示里选一条）<input type="text" list="jobListAll" data-p="search" placeholder="例如：某某科技"></label>';
  if(s.job === '__new') h += '<label>新建：单位名称<input type="text" data-p="newName" value="' + esc(s.newName) + '"></label><label>新建：可投递岗位<input type="text" data-p="newPos" value="' + esc(s.newPos) + '" placeholder="通知里没写就留空"></label>';
  if(c || s.job === '__new'){
    const cur = c ? c.current : {};
    h += '<label>投递状态<select data-p="status"><option value=""' + (!s.status ? ' selected' : '') + '>不改（当前：' + esc(cur['投递状态'] || '未投递') + '）</option>' +
      statuses.map(x => '<option' + (s.status === x ? ' selected' : '') + '>' + esc(x) + '</option>').join('') + '</select>' +
      (c && c.status_hint ? '<small class="warn">' + esc(c.status_hint) + '</small>' : (g.proposed_status ? '<small class="muted">识别建议：' + esc(g.proposed_status) + '</small>' : '<small class="muted">这份通知看不出要改状态</small>')) + '</label>' +
      '<label><span><input type="checkbox" data-p="useDate"' + (s.useDate ? ' checked' : '') + '> 写入关键日期（当前：' + esc(cur['关键日期'] || '空') + '）</span><input type="date" data-p="date" value="' + esc(s.date) + '"></label>' +
      '<label class="wide"><span><input type="checkbox" data-p="useNote"' + (s.useNote ? ' checked' : '') + '> 在备注末尾追加一行</span><input type="text" data-p="note" value="' + esc(s.note) + '"></label>' +
      '<label class="wide"><span><input type="checkbox" data-p="usePos"' + (s.usePos ? ' checked' : '') + '> 写入实际投的岗位（当前：' + esc(cur['投递岗位'] || '空') + '）</span><input type="text" data-p="pos" value="' + esc(s.pos) + '"></label>';
  }
  return h + '</div><div class="pgprev">' + pgPreview(g) + '</div></div>';
}
function renderProgress(){
  const box = $('exProgress');
  box.hidden = !progress && !events.length;
  if(box.hidden) return;
  $('exPgNotes').innerHTML = progress ? (progress.warnings || []).map(w => '<p class="notice">' + esc(w) + '</p>').join('') +
    (progress.ai ? '<p class="muted">' + esc(aiUsage(progress.ai)) + ' · 输入 ' + progress.ai.input + ' / 输出 ' + progress.ai.output + ' tokens</p>' : '') : '';
  if(!progress){
    $('exGroups').innerHTML = '<p class="muted">还没有匹配。核对好下面识别出的单位后，点“按当前日程重新匹配”。</p>';
  }else if(progress.done){
    $('exGroups').innerHTML = '<p class="good">这份通知的投递进度已经更新过了（结果见下方）。再改请到岗位库，或点“按当前日程重新匹配”。</p>';
  }else{
    $('exGroups').innerHTML = '<datalist id="jobListAll">' + jobAllOptions() + '</datalist>' + progress.groups.map(pgHtml).join('');
  }
  $('exPgApply').hidden = !progress || progress.done;
  $('exPgSkip').hidden = !progress || progress.done;
}
const PG_FLAG = {date: 'useDate', note: 'useNote', pos: 'usePos'};
function pgEdit(e, committed){
  const box = e.target.closest('[data-g]'), k = e.target.dataset.p;
  if(!box || !k || !progress || progress.done) return;
  const g = progress.groups[+box.dataset.g], s = g.sel, t = e.target;
  if(k === 'job'){ if(!committed) return; s.job = t.value; candDefaults(g); saveProgress(); return renderProgress(); }
  if(k === 'search'){
    const id = String(t.value || '').trim().split(/\s+/)[0];
    if(committed && jobById(id)){ s.job = id; candDefaults(g); saveProgress(); renderProgress(); }
    return;
  }
  if(t.type === 'checkbox' && !committed) return;
  s[k] = t.type === 'checkbox' ? t.checked : t.value;
  const flag = PG_FLAG[k];
  if(flag && !s[flag] && String(t.value).trim()){ s[flag] = true; const cb = box.querySelector('[data-p="' + flag + '"]'); if(cb) cb.checked = true; }
  saveProgress();
  box.querySelector('.pgprev').innerHTML = pgPreview(g);
}
$('exGroups').addEventListener('change', e => pgEdit(e, true));
$('exGroups').addEventListener('input', e => pgEdit(e, false));
async function reloadJobs(){
  try{
    const j = await (await fetch('/api/jobs')).json();
    jobs = j.records || []; archivedJobs = j.archived || [];
    if(aiStatus) aiStatus._statuses = (j.config && j.config.statuses) || [];
  }catch(e){}
}
async function suggestProgress(){
  const evs = eventPayload(), text = [lastNotice.text, lastNotice.ocr].filter(Boolean).join('\n\n');
  if(!evs.length && !text.trim()) throw Error('还没有通知或日程。');
  const useAi = $('exAi').checked;
  status('正在岗位库里找对应的岗位' + (useAi ? '（AI 判断，可能需要十几秒）' : '') + '…');
  await reloadJobs();
  const j = await api('/api/exam/progress-suggest', {events: evs, text, use_ai: useAi});
  progress = {groups: j.groups, statuses: j.statuses, warnings: j.warnings || [], ai: j.ai, done: false};
  progress.groups.forEach(initSel);
  $('exPgDone').replaceChildren();
  saveProgress(); renderProgress();
}
$('exPgRedo').onclick = () => work(async () => { await suggestProgress(); status('已重新匹配。请核对“要不要同步更新投递进度”里的每一项。'); $('exProgress').scrollIntoView({behavior: 'smooth'}); });
$('exPgSkip').onclick = () => { progress = null; saveProgress(); renderProgress(); status('好的，这次不更新投递进度，岗位库没有改动。'); };
$('exPgApply').onclick = () => work(async () => {
  if(!progress) throw Error('还没有匹配结果。');
  const items = [], lines = [];
  progress.groups.forEach(g => {
    const s = g.sel, c = selCand(g), ch = pgChanges(g);
    if(!ch.length) return;
    const it = {status: s.status || '', key_date: s.useDate ? s.date : '', note: s.useNote ? s.note.trim() : '', position: s.usePos ? s.pos.trim() : ''};
    if(s.job === '__new'){
      if(!s.newName.trim()) throw Error('新建岗位需要填写单位名称。');
      it.create = {'单位名称': s.newName.trim(), '可投递岗位': s.newPos.trim()};
    }else{ it.id = c.id; it.base_ts = c.base_ts; }
    items.push(it);
    lines.push((s.job === '__new' ? '新建 ' + s.newName.trim() : c.label) + '\n  ' + ch.map(x => x[0] + ' → ' + x[2]).join('\n  '));
  });
  if(!items.length) throw Error('没有需要更新的内容：请先选好对应的岗位，或勾选要写入的项。不想更新就点“这次不更新”。');
  if(!confirm('确认更新下面这些投递进度？\n\n' + lines.join('\n\n'))) return;
  status('正在更新投递进度…');
  const j = await api('/api/exam/progress-apply', {items});
  const ok = j.results.filter(r => r.ok).length;
  $('exPgDone').innerHTML = '<h3>更新结果</h3>' + j.results.map(r => '<p class="' + (r.ok ? 'good' : 'bad') + '">' + esc(r.id || '') + ' ' + esc(r.label || '') + '：' + esc(r.message) + '</p>').join('') + '<a href="/">去岗位库查看</a>';
  if(ok === j.results.length) progress.done = true;
  saveProgress(); await reloadJobs(); renderProgress();
  status(ok === j.results.length ? '投递进度已更新（' + ok + ' 条）。日程核对好后可以继续导入日历。' : '有 ' + (j.results.length - ok) + ' 条没有更新，原因见“更新结果”。', ok !== j.results.length);
  $('exPgDone').scrollIntoView({behavior: 'smooth'});
});
async function loadEml(file){
  if(file.size > 15 * 1024 * 1024) throw Error(file.name + '：邮件文件超过 15 MB。');
  status('正在读取邮件 ' + file.name + ' …');
  const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(Error('文件读取失败。')); r.readAsDataURL(file); });
  const j = await api('/api/exam/eml', {data});
  const t = $('exText');
  t.value = (t.value.trim() ? t.value.trim() + '\n\n' : '') + j.text;
  status('已读入邮件“' + (j.subject || file.name) + '”' + (j.attachments.length ? '（附件不读取：' + j.attachments.join('、') + '）' : '') + '。确认无误后点“识别日程”。');
}

// ---------------------------------------------------------------- AI 设置
function storageText(p){ return p.configured ? ({keychain: '密钥已保存在钥匙串', session: '密钥仅本次运行有效', env: '密钥来自环境变量'}[p.storage] || '已配置') : (p.storage === 'unavailable' ? '未配置（钥匙串不可用，可选“仅本次运行”）' : '未配置'); }
// 页面上显示“这次用的是哪个模型”：分离时两段都写出来。
function aiName(st){
  const v = st.providers.find(x => x.id === st.active), t = (st.text && st.text.effective) || v;
  const same = !st.text || (t.id === v.id && t.model === v.model);
  if(!st.ready) return '还没有配置';
  if(same) return v.label + ' · ' + v.model + (v.configured ? '' : ' · 未配置密钥');
  return '看图 ' + v.label + ' · ' + v.model + (v.configured ? '' : '（未配置密钥）') + ' ＋ 分析 ' + t.label + ' · ' + t.model + (t.configured ? '' : '（未配置密钥）');
}
function aiUsage(ai){ return ai ? (ai.display || (ai.label + ' · ' + ai.model)) : ''; }
// ---- 模型下拉：按 API Key 读取账户里现在能用的模型（没有列表接口的用内置候选）。选“手动输入…”才显示输入框。
const MANUAL = '__manual__', modelLists = {}, modelLoading = {};
function canList(p){ return p.model_list === 'builtin' || (p.configured && (p.id !== 'custom' || aiStatus.custom.base)); }
function loadModels(pid, refresh){
  if(!refresh && modelLists[pid]) return Promise.resolve(modelLists[pid]);
  if(!refresh && modelLoading[pid]) return modelLoading[pid];
  const p = api('/api/ai/models', {provider: pid, refresh: !!refresh}).then(j => { modelLists[pid] = j; return j; }).finally(() => { delete modelLoading[pid]; });
  modelLoading[pid] = p; return p;
}
function modelOptions(list, current, forVision){
  const rank = m => m.vision === true ? 0 : m.vision === false ? 2 : 1;
  let ms = (list.models || []).slice();
  if(forVision) ms.sort((a, b) => rank(a) - rank(b) || a.id.localeCompare(b.id));
  const tag = m => forVision ? (m.vision === true ? '（支持图片）' : m.vision === false ? '（不支持图片，不能用来看图）' : '') : (m.vision === true ? '（多模态）' : '');
  let html = ms.map(m => '<option value="' + esc(m.id) + '"' + (m.id === current ? ' selected' : '') + '>' + esc(m.id) + (m.name ? ' · ' + esc(m.name) : '') + tag(m) + '</option>').join('');
  if(current && !ms.some(m => m.id === current)) html = '<option value="' + esc(current) + '" selected>' + esc(current) + '（当前设置' + (list.source === 'api' ? '，账户可用列表里没有' : '') + '）</option>' + html;
  return html + '<option value="' + MANUAL + '"' + (current ? '' : ' selected') + '>手动输入…</option>';
}
// 把读到的列表放进下拉框；input 是真正保存的值（下拉只是帮着填）
function fillPicker(sel, input, list, forVision){
  if(!list || !(list.models || []).length){ sel.hidden = true; input.hidden = false; return; }
  sel.innerHTML = modelOptions(list, input.value.trim(), forVision);
  sel.hidden = false; input.hidden = sel.value !== MANUAL;
}
function pickerChanged(sel, input){
  if(sel.value === MANUAL){ input.hidden = false; input.focus(); input.select(); }
  else{ input.value = sel.value; input.hidden = true; }
}
function cardModels(pid, refresh){
  const box = () => document.querySelector('.prov[data-p="' + pid + '"]');
  const b = box(); if(!b) return Promise.resolve();
  const msg = b.querySelector('[data-msg]');
  if(refresh) msg.textContent = '正在读取…';
  return loadModels(pid, refresh).then(j => {
    const b2 = box(); if(!b2) return j;
    fillPicker(b2.querySelector('[data-f="pick"]'), b2.querySelector('[data-f="model"]'), j, true);
    const m2 = b2.querySelector('[data-msg]');
    if(refresh || j.source === 'builtin') m2.textContent = j.models.length ? (j.source === 'api' ? '账户里可用 ' + j.models.length + ' 个模型，已放进下拉框。' : j.note) : j.note;
    return j;
  }).catch(err => { const b2 = box(); if(b2){ b2.querySelector('[data-f="model"]').hidden = false; b2.querySelector('[data-msg]').textContent = '读取模型列表失败：' + err.message + ' 可以手动输入。'; } });
}
// ---- 服务商：先选一家，再选“标准 API / 套餐”，下面只显示这一家要填的东西
const FAMILY = {glm: ['智谱 GLM', '国内直连，便宜'], kimi: ['Kimi', '国内直连'], deepseek: ['DeepSeek', '国内直连，便宜'], openai: ['OpenAI', '看所在地能不能用'], anthropic: ['Anthropic Claude', '看所在地能不能用'], custom: ['自定义接口', '中转站、网关、本机模型']};
let viewPid = null;
const prov = pid => aiStatus.providers.find(p => p.id === pid);
function link(url, text){ return url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(text) + '</a>' : ''; }
function keyFields(p){
  const save = '<label>密钥存在哪<select data-f="storage"><option value="keychain"' + (aiStatus.mac ? '' : ' disabled') + '>macOS 钥匙串，下次不用再填</option><option value="session"' + (p.storage === 'session' || !aiStatus.mac ? ' selected' : '') + '>只在这次运行里用，关掉就没了</option></select></label>';
  if(p.family !== 'glm') return '<label>API Key（保存后不再显示）<input type="password" data-f="key" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="' + (p.configured ? '已保存，留空就不修改' : '粘贴 API Key') + '"></label>' + save;
  const ks = p.key_shape;
  return '<label>API Key ID（密钥里点号前面那段）<input type="text" data-f="keyid" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="' + (p.configured ? (ks && ks.id_hint ? '已保存（' + esc(ks.id_hint) + '），留空就不修改' : '留空就不修改') : '粘贴完整密钥时可以不填') + '"></label>' +
    '<label>Secret（点号后面那段，也可以直接粘贴完整密钥）<input type="password" data-f="key" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="' + (p.configured ? '已保存，留空就不修改' : '粘贴完整密钥或 Secret') + '"></label>' + save +
    (p.configured && ks && !ks.complete ? '<p class="bad" style="grid-column:1/-1;margin:0">存下来的密钥缺 ID 那一段，智谱会拒绝。请把完整密钥重新粘贴保存。</p>' : '');
}
const json = v => v && Object.keys(v).length ? JSON.stringify(v, null, 1) : '';
function customFields(){
  const c = aiStatus.custom, sel = (k, items) => '<select data-c="' + k + '">' + items.map(x => '<option value="' + esc(x[0]) + '"' + (String(c[k]) === String(x[0]) ? ' selected' : '') + '>' + esc(x[1]) + '</option>').join('') + '</select>';
  const inp = (k, ph) => '<input type="text" data-c="' + k + '" spellcheck="false" autocomplete="off" value="' + esc(c[k] || '') + '" placeholder="' + esc(ph) + '">';
  return '<div class="grid"><label>接口地址（Base URL）' + inp('base', 'https://example.com/v1') + '<small class="muted">一般以 /v1 结尾。本机模型可以用 http://127.0.0.1:端口/v1</small></label>' +
    '<label>接口协议' + sel('protocol', Object.entries(aiStatus.protocols)) + '<small class="muted">不确定就选第一个，多数中转站和本机模型都用它</small></label></div>' +
    '<details class="adv"' + (c.path || json(c.headers) || json(c.extra) || json(c.thinking) || c.auth_header !== 'Authorization' ? ' open' : '') + '><summary>更多选项（对方有特别说明时才要改）</summary><div class="grid">' +
    '<label>请求路径' + inp('path', '留空：按协议自动补') + '</label>' +
    '<label>放密钥的请求头' + inp('auth_header', 'Authorization') + '</label>' +
    '<label>密钥前缀' + inp('auth_prefix', '例如 Bearer 加一个空格；不要前缀就留空') + '</label>' +
    '<label>模型能不能看图' + sel('vision', [['auto', '不确定，先试'], ['yes', '能'], ['no', '不能，只处理文字']]) + '</label>' +
    '<label>流式返回（能边想边显示）' + sel('stream', [['true', '开'], ['false', '关']]) + '</label>' +
    '<label>要求返回 JSON 的参数' + sel('json_mode', [['true', '发送'], ['false', '不发送（对方报错时选这个）']]) + '</label>' +
    '<label>单次最多输出多少 token<input type="number" min="0" data-c="max_output" value="' + esc(c.max_output || '') + '" placeholder="留空：自动"></label>' +
    '<label>超时（秒）<input type="number" min="0" data-c="timeout" value="' + esc(c.timeout || '') + '" placeholder="留空：自动"></label>' +
    '<label class="wide">额外请求头（JSON）<textarea rows="2" data-c="headers" spellcheck="false" placeholder=\'{"X-Example": "1"}\'>' + esc(json(c.headers)) + '</textarea><small class="muted">这里会明文存在本机的设置文件里，不要填密钥。</small></label>' +
    '<label class="wide">思考相关的参数（JSON，原样并进请求）<textarea rows="2" data-c="thinking" spellcheck="false" placeholder=\'{"reasoning_effort": "high"}\'>' + esc(json(c.thinking)) + '</textarea></label>' +
    '<label class="wide">其他请求参数（JSON，原样并进请求）<textarea rows="2" data-c="extra" spellcheck="false" placeholder=\'{"temperature": 0.2}\'>' + esc(json(c.extra)) + '</textarea></label></div></details>';
}
function readCustom(box){
  const c = Object.assign({}, aiStatus.custom);
  box.querySelectorAll('[data-c]').forEach(el => {
    const k = el.dataset.c, v = el.value;
    if(k === 'stream' || k === 'json_mode') c[k] = v === 'true';
    else if(k === 'max_output' || k === 'timeout') c[k] = +v || 0;
    else if(k === 'headers' || k === 'thinking' || k === 'extra'){
      try{ c[k] = v.trim() ? JSON.parse(v) : {}; }catch(e){ throw Error('“' + el.parentNode.firstChild.textContent + '”不是合法的 JSON，请检查引号和逗号。'); }
    }else c[k] = k === 'auth_prefix' ? v : v.trim();
  });
  return c;
}
function renderProviders(){
  const st = aiStatus, textUser = st.text && st.text.separate && st.text.effective;
  if(!viewPid || !prov(viewPid)) viewPid = st.active;
  const p = prov(viewPid), sibs = st.providers.filter(x => x.family === p.family);
  const used = x => (x.id === st.active && x.configured ? '使用中' : '') || (textUser && textUser.id === x.id && x.configured ? '分析用' : '') || (x.configured ? '已填密钥' : '');
  $('aiUsing').innerHTML = st.ready ? '现在用的是：<b>' + esc(aiName(st)) + '</b>' : '还没有启用任何一家。选一家，填好密钥就会启用。';
  $('famList').innerHTML = st.families.map(f => {
    const ps = st.providers.filter(x => x.family === f), u = ps.map(used), tag = u.find(x => x === '使用中') || u.find(Boolean) || '';
    return '<button type="button" class="fam' + (f === p.family ? ' on' : '') + '" data-fam="' + f + '" aria-pressed="' + (f === p.family) + '"><b>' + esc(FAMILY[f][0]) + '</b><small>' + esc(FAMILY[f][1]) + '</small>' + (tag ? '<i class="' + (tag === '使用中' ? 'cur' : '') + '">' + tag + '</i>' : '') + '</button>';
  }).join('');
  $('provList').innerHTML = '<div class="prov" data-p="' + p.id + '">' +
    (sibs.length > 1 ? '<div class="plans">' + sibs.map(x => '<button type="button" class="' + (x.id === p.id ? 'on' : '') + '" data-plan="' + x.id + '" aria-pressed="' + (x.id === p.id) + '">' + esc(x.plan_label) + (x.plan === 'standard' ? ' · 推荐' : '') + (used(x) ? ' · ' + used(x) : '') + '</button>').join('') + '</div>' : '') +
    (p.warn ? '<p class="fine">' + esc(p.warn_short) + '<span class="td-why" tabindex="0" role="note" aria-label="' + esc(p.warn) + '">?<span class="pop" aria-hidden="true">' + esc(p.warn) + '</span></span></p>' : '') +
    '<div class="buy"><b>要买什么</b><p>' + esc(p.buy) + ' ' + link(p.key_url, '打开密钥页面') + '</p>' + (p.note ? '<p class="muted">' + esc(p.note) + '</p>' : '') + '</div>' +
    (p.family === 'custom' ? customFields() : '') +
    '<div class="grid">' + keyFields(p) +
    '<label>模型<select data-f="pick" hidden></select><input type="text" data-f="model" spellcheck="false" placeholder="输入模型名" value="' + esc(p.model) + '"><small class="muted">' + esc(p.hint) + '</small></label></div>' +
    (p.family === 'custom' ? '' : '<p class="muted">接口：' + esc(p.base) + ' · ' + esc(st.protocols[p.protocol]) + '</p>') +
    '<div class="row" style="margin-top:12px"><button class="primary" data-act="use">' + (!st.ready ? '保存、检测并启用' : p.id === st.active ? '保存并检测能不能用' : '保存、检测，并改用这家') + '</button><button data-act="save">只保存</button><button data-act="models">刷新模型列表</button>' + (p.configured && p.storage !== 'env' ? '<button data-act="delete">删除密钥</button>' : '') + '<span class="' + (p.configured ? 'good' : 'warn') + '">' + esc(storageText(p)) + '</span></div><p class="res" data-msg role="status"></p></div>';
  ['rcAiName', 'exAiName'].forEach(id => { $(id).textContent = aiName(st); });
  if(tab === 'settings' && canList(p)) cardModels(p.id, false);   // 只在打开“AI 设置”时读列表
  const px = st.proxy || '';
  $('pxMode').value = px === '' || px === 'system' ? px : 'url'; $('pxUrl').value = px === 'system' ? '' : px; $('pxUrl').hidden = $('pxMode').value !== 'url';
  renderTextCard();
}
// ---- 信息处理模型（可与图像识别分离）
function renderTextCard(){
  const st = aiStatus, t = st.text;
  if(!t || !$('textCard')) return;
  document.querySelectorAll('input[name="textMode"]').forEach(r => { r.checked = (r.value === 'separate') === !!t.separate; });
  $('textBox').hidden = !t.separate;
  const eff = t.effective;
  $('textNow').textContent = t.separate ? '当前：' + eff.label + ' · ' + eff.model : '当前与图像识别相同：' + eff.label + ' · ' + eff.model;
  const sel = $('textProv');
  if(!sel.dataset.pick) sel.dataset.pick = t.provider;
  sel.innerHTML = st.providers.map(p => '<option value="' + p.id + '"' + (p.id === sel.dataset.pick ? ' selected' : '') + '>' + esc(p.label) + (p.configured ? '' : '（未配置密钥）') + '</option>').join('');
  textFill(false);
}
function textFill(resetModel){
  const st = aiStatus, pid = $('textProv').value, p = st.providers.find(x => x.id === pid);
  if(!p) return;
  const m = $('textModel'), pick = $('textPick');
  if(resetModel || !m.dataset.edited || m.dataset.for !== pid){ m.value = p.text_model; m.dataset.for = pid; m.dataset.edited = ''; }
  pick.hidden = true; m.hidden = false;
  if(tab === 'settings' && canList(p)) loadModels(pid, false).then(j => { if($('textProv').value === pid) fillPicker(pick, m, j, false); if(j.source === 'builtin' && $('textProv').value === pid) $('textMsg').textContent = j.note; })
    .catch(err => { if($('textProv').value === pid) $('textMsg').textContent = '读取模型列表失败：' + err.message + ' 可以手动输入。'; });
  $('textHint').textContent = p.text_hint + (p.default_text_model ? '（默认 ' + p.default_text_model + '）' : '');
  const warn = $('textKeyWarn');
  warn.hidden = p.configured;
  warn.textContent = p.configured ? '' : p.label + ' 还没有配置 API Key：请在上面选“' + p.label + '”，粘贴密钥，点“只保存”，再回来检测。';
}
document.querySelectorAll('input[name="textMode"]').forEach(r => r.addEventListener('change', e => {
  const separate = e.target.value === 'separate';
  work(async () => {
    const body = {text_separate: separate};
    if(separate){ body.text_provider = $('textProv').value || aiStatus.text.provider; if($('textModel').value.trim()) body.text_model = $('textModel').value.trim(); }
    const j = await api('/api/ai/settings', body); j._statuses = aiStatus._statuses; aiStatus = j; renderProviders();
    status(separate ? '信息处理已改为单独指定：' + j.text.effective.label + ' · ' + j.text.effective.model + '。带截图的识别会先看图转写、再交给它分析。' : '信息处理已改回与图像识别相同。');
  });
}));
$('textProv').addEventListener('change', () => { $('textProv').dataset.pick = $('textProv').value; $('textMsg').textContent = ''; textFill(true); });
$('textModel').addEventListener('input', () => { $('textModel').dataset.edited = '1'; });
$('textPick').addEventListener('change', () => { pickerChanged($('textPick'), $('textModel')); $('textModel').dataset.edited = '1'; $('textMsg').textContent = '已选 ' + $('textModel').value + '，点“保存”后生效。'; });
async function textSave(){
  const pid = $('textProv').value, model = $('textModel').value.trim();
  const j = await api('/api/ai/settings', {text_separate: true, text_provider: pid, text_model: model});
  j._statuses = aiStatus._statuses; aiStatus = j; $('textModel').dataset.edited = ''; renderProviders();
  return j;
}
$('textSave').onclick = () => work(async () => { const j = await textSave(); status('信息处理模型已保存：' + j.text.effective.label + ' · ' + j.text.effective.model + '。'); });
$('textTest').onclick = () => work(async () => {
  const msg = $('textMsg');
  try{ await textSave(); msg.textContent = '正在测试…'; const j = await api('/api/ai/test', {provider: $('textProv').value, role: 'text'}); msg.textContent = j.message; status(j.message); }
  catch(err){ msg.textContent = err.message; throw err; }
});
$('textModelsBtn').onclick = () => work(async () => {
  const msg = $('textMsg'), pid = $('textProv').value;
  try{
    msg.textContent = '正在读取…';
    const j = await loadModels(pid, true);
    fillPicker($('textPick'), $('textModel'), j, false);
    msg.textContent = j.models.length ? (j.source === 'api' ? '账户里可用 ' + j.models.length + ' 个模型，已放进下拉框。' : j.note) : j.note;
  }catch(err){ msg.textContent = err.message; throw err; }
});
async function loadStatus(){
  const j = await api('/api/ai/status', {});
  j._statuses = (aiStatus && aiStatus._statuses) || [];
  aiStatus = j; renderProviders();
}
let privReady = false;
async function loadSettings(){
  try{
    await loadStatus();
    if(!privReady){ privReady = true; TD.privacy.card($('privCard')); }
    const p = await api('/api/ai/profile', {});
    $('profile').value = p.text;
    $('profileMsg').textContent = {written: '用的是你在这里写的', resume: '现在自动用脱敏后的主简历'}[p.source] || '还没有内容，先去“我的简历”填好主简历';
  }catch(e){ status(e.message, true); }
}
$('provList').addEventListener('change', e => {
  if(e.target.dataset.f !== 'pick') return;
  const box = e.target.closest('[data-p]'), input = box.querySelector('[data-f="model"]');
  pickerChanged(e.target, input);
  box.querySelector('[data-msg]').textContent = e.target.value === MANUAL ? '请输入模型名，再点保存。' : '已选 ' + input.value + '，保存后生效。';
});
$('famList').addEventListener('click', e => {
  const b = e.target.closest('[data-fam]'); if(!b || busy) return;
  const ps = aiStatus.providers.filter(p => p.family === b.dataset.fam);
  viewPid = (ps.find(p => p.id === aiStatus.active) || ps.find(p => p.plan === 'standard') || ps[0]).id;
  renderProviders();
});
$('provList').addEventListener('click', e => {
  const plan = e.target.closest('[data-plan]');
  if(plan && !busy){ viewPid = plan.dataset.plan; return renderProviders(); }
  const b = e.target.closest('[data-act]'); if(!b) return;
  const box = b.closest('[data-p]'), pid = box.dataset.p, act = b.dataset.act;
  const say = (s, cls) => { const m = document.querySelector('.prov[data-p="' + pid + '"] [data-msg]'); if(m){ m.textContent = s; m.className = 'res ' + (cls || ''); } };
  work(async () => {
    try{
      if(act === 'save' || act === 'use') await saveProvider(box, pid);
      if(act === 'save') say('已保存。', 'good');
      if(act === 'use'){
        say('正在发一条很短的消息试一试…');
        const j = await api('/api/ai/test', {provider: pid});
        if(aiStatus.active !== pid) keep(await api('/api/ai/settings', {active: pid}));
        say(j.message + '。可以用了。', 'good');
        status(j.message + '。现在用的就是它。');
      }
      if(act === 'models'){
        if(!canList(prov(pid))) throw Error('请先填好密钥并保存，才能读取可用的模型。');
        await cardModels(pid, true);
      }
      if(act === 'delete'){
        if(!confirm('删除本机保存的这把密钥？服务商网站上的密钥不受影响。')) return;
        await api('/api/ai/key/delete', {provider: pid}); await loadStatus(); status('密钥已删除。');
      }
    }catch(err){ say(err.message, 'bad'); throw err; }
  });
});
function keep(j){ j._statuses = aiStatus._statuses; aiStatus = j; renderProviders(); return j; }
async function saveProvider(box, pid){
  const get = f => box.querySelector('[data-f="' + f + '"]'), key = get('key').value.trim(), kid = get('keyid') ? get('keyid').value.trim() : '', storage = get('storage').value;
  const body = {provider: pid, model: get('model').value.trim()};
  if(pid === 'custom') body.custom = readCustom(box);
  if(kid && !key) throw Error('只填了 ID。请把 Secret 也粘贴进来，两段要一起保存。');
  await api('/api/ai/settings', body);
  get('key').value = ''; if(get('keyid')) get('keyid').value = '';
  if(key) await api('/api/ai/key/save', Object.assign({provider: pid, key, storage}, kid ? {key_id: kid} : {}));
  delete modelLists[pid];
  await loadStatus();
}
$('pxMode').onchange = () => { $('pxUrl').hidden = $('pxMode').value !== 'url'; };
$('pxSave').onclick = () => work(async () => {
  const m = $('pxMode').value, v = m === 'url' ? $('pxUrl').value.trim() : m;
  if(m === 'url' && !v) throw Error('请填代理地址，例如 http://127.0.0.1:端口');
  keep(await api('/api/ai/settings', {proxy: v})); status('代理设置已保存。');
});
$('profileSave').onclick = () => work(async () => { const j = await api('/api/ai/profile', {text: $('profile').value}); $('profileMsg').textContent = $('profile').value.trim() ? '已保存，共 ' + j.length + ' 字' : '已清空，改回自动用主简历'; status('个人情况已保存。'); });

// ---------------------------------------------------------------- 启动
(async function init(){
  for(const k of Object.keys(drafts)){ try{ const v = JSON.parse(localStorage.getItem('td-draft-' + k) || '[]'); if(Array.isArray(v)) drafts[k] = v; }catch(e){} }
  try{ const v = JSON.parse(localStorage.getItem('td-exam-events') || '[]'); if(Array.isArray(v)) events = v.map(e => { const o = Object.assign(blankEvent(), e); delete o._job; delete o._status; return o; }); }catch(e){}
  try{ const v = JSON.parse(localStorage.getItem('td-exam-progress') || 'null'); if(v && Array.isArray(v.groups)) progress = v; }catch(e){}
  try{ const v = JSON.parse(localStorage.getItem('td-exam-notice') || 'null'); if(v && typeof v === 'object') lastNotice = {text: String(v.text || ''), ocr: String(v.ocr || '')}; }catch(e){}
  $('dDate').value = today();
  showTab();
  try{ await loadStatus(); }catch(e){ status(e.message, true); }
  try{
    const j = await (await fetch('/api/jobs')).json();
    jobs = j.records || [];
    archivedJobs = j.archived || [];
    if(aiStatus) aiStatus._statuses = (j.config && j.config.statuses) || [];
    if(tab === 'exam') renderEvents();
  }catch(e){}
})();
