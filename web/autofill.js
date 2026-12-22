// 网申助手页面：选岗位 → 打开专用浏览器 → 开始填写 → 看过程、回答求助 → 填完确认投递进度。逻辑在 autofill.py，这里只负责页面。
// 密钥、简历内容不存进浏览器存储；只记住“上次选的岗位”。
'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const MANUAL = '__manual__';
const ACTIVE = ['starting', 'running', 'paused', 'waiting'];
const STATE_CN = {idle: '未开始', starting: '准备中', running: '正在填写', paused: '已暂停', waiting: '等你帮忙', finished: '填完了，等你确认', stopped: '已停止', error: '出错了'};
const KIND_CN = {stuck: '卡住了', choice: '请你选择', confirm: '请你确认', input: '需要你提供信息', upload: '要上传文件', captcha: '验证码', login: '需要登录', paused: '已暂停', budget: '步数用完了', error: '出错了'};
let INIT = null, ST = {state: 'idle'}, BR = null, AIS = null, AF = null;
let jobs = [], job = null, target = '', curSid = '';  // curSid：同时填几份时，页面正在看 / 操作的是哪一份
let pollTimer = null, slowTimer = null, busy = false, lastLogLen = 0, lastPendingSince = 0;
const modelLists = {};

function ls(k, d){ try{ const v = JSON.parse(localStorage.getItem(k) || 'null'); return v == null ? d : v; }catch(e){ return d; } }
function save(k, v){ try{ localStorage.setItem(k, JSON.stringify(v)); }catch(e){} }
function status(s, error = false){ $('status').textContent = s; $('status').className = error ? 'error' : ''; }
const api = (path, body) => TD.post(path, body);
async function work(fn){
  if(busy) return;
  busy = true; document.body.style.cursor = 'progress';
  try{ await fn(); }catch(e){ status(e.message, true); }
  finally{ busy = false; document.body.style.cursor = ''; }
}

// ---------------------------------------------------------------- 岗位
async function loadJobs(){
  const r = await fetch('/api/jobs'); const j = await r.json();
  jobs = (j.records || []).map(x => ({id: x['岗位ID'], unit: x['单位名称'] || '', pos: x['可投递岗位'] || '', url: x['投递网址'] || '', st: x['投递状态'] || '', intent: x['意向'] || '', stamp: x['数据戳'] || ''}));
}
function stTag(s){ return s ? '<span class="st ' + (s === '填写中' ? 'filling' : s === '已填完' ? 'done' : '') + '">' + esc(s) + '</span>' : '<span class="st">未投递</span>'; }
function renderJobList(){
  const q = $('jobQ').value.trim().toLowerCase();
  if(!q){ $('jobList').hidden = true; return; }
  const hits = jobs.filter(x => (x.id + ' ' + x.unit + ' ' + x.pos + ' ' + x.url).toLowerCase().includes(q)).slice(0, 40);
  $('jobList').hidden = false;
  $('jobList').innerHTML = hits.length ? hits.map(x => '<div class="it" data-id="' + esc(x.id) + '"><b>' + esc(x.unit) + '</b>' + stTag(x.st) + '<div class="muted small">' + esc(x.id) + ' · ' + esc(x.pos).slice(0, 60) + '</div></div>').join('')
    : '<div class="it muted">没有找到</div>';
}
function renderJob(){
  const box = $('jobBox');
  if(!job){ box.hidden = true; $('brUrl').hidden = true; return; }
  box.hidden = false;
  const url = job.url || '';
  box.innerHTML = '<div class="row"><b>' + esc(job.unit) + '</b>' + stTag(job.st) + '<span class="grow"></span><button class="link" id="jobClear">不关联岗位</button></div>' +
    '<div class="muted small">' + esc(job.id) + ' · ' + esc(job.pos) + '</div>' +
    '<div class="url" id="jobUrlView" style="margin-top:6px">投递网址：' + (url ? (/^https?:\/\//.test(url) ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(url) + '</a>' : esc(url)) : '<span class="warn">（空）</span>') + '</div>' +
    '<div class="row" style="margin-top:6px"><button class="small" id="urlEdit">修改网址</button>' + (url ? '<button class="small" id="urlCopy">复制</button>' : '') + '</div>' +
    '<div id="urlEditor" hidden style="margin-top:6px"><input type="text" id="urlInput" style="width:100%" placeholder="https://…（AI 识别的若是转载页，改成单位自己的投递入口）"><div class="row" style="margin-top:6px"><button class="primary small" id="urlSave">保存网址</button><button class="small" id="urlCancel">取消</button></div></div>';
  $('brUrl').hidden = !/^https?:\/\//.test(url) || !(BR && BR.running);
}
$('jobQ').addEventListener('input', renderJobList);
$('jobList').addEventListener('click', e => {
  const it = e.target.closest('.it[data-id]'); if(!it) return;
  pickJob(it.dataset.id);
  $('jobQ').value = ''; $('jobList').hidden = true;
});
function pickJob(id){
  job = jobs.find(x => x.id === id) || null;
  save('td-af-job', job ? job.id : '');
  renderJob();
  if(job) status('已选：' + job.unit + '（' + job.id + '）。' + (BR && BR.running ? '可以点“在专用浏览器里打开投递网址”。' : '下一步：打开专用浏览器。'));
}
$('jobBox').addEventListener('click', e => {
  const t = e.target;
  if(t.id === 'jobClear'){ job = null; save('td-af-job', ''); renderJob(); status('不关联岗位：填写时不会改任何投递进度。'); }
  if(t.id === 'urlCopy' && job){ navigator.clipboard && navigator.clipboard.writeText(job.url).then(() => status('已复制网址。')); }
  if(t.id === 'urlEdit'){ $('urlEditor').hidden = false; $('urlInput').value = job.url || ''; $('urlInput').focus(); }
  if(t.id === 'urlCancel'){ $('urlEditor').hidden = true; }
  if(t.id === 'urlSave') work(async () => {
    const url = $('urlInput').value.replace(/\s+/g, '');
    const j = await api('/api/library/set-url', {id: job.id, url, old: job.url});
    job.url = j.url; const x = jobs.find(y => y.id === job.id); if(x) x.url = j.url;
    renderJob(); status(j.changed ? '投递网址已更新（岗位库里也改好了）。' : '网址没有变化。');
  });
});

// ---------------------------------------------------------------- 专用浏览器
function renderBrowser(){
  const b = BR;
  if(!b){ return; }
  const pages = (b.pages || []).filter(p => /^https?:/.test(p.url));
  $('brState').innerHTML = b.running ? '<span class="good">已打开</span>（' + esc(b.browser || '') + '，' + pages.length + ' 个网页）' :
    (b.found ? '还没打开。会用你电脑上的 <b>' + esc(b.found) + '</b>。' : '<span class="bad">' + esc(b.find_error || '没找到 Chrome') + '</span>');
  $('brOpen').textContent = b.running ? '再开一个窗口' : '打开专用浏览器';
  $('brOpen').hidden = b.running;
  $('brClose').hidden = !b.running;
  $('brUrl').hidden = !b.running || !job || !/^https?:\/\//.test(job.url || '');
  $('brWin').hidden = $('brUrl').hidden;
  const busyT = b.busy || {};
  if(target && busyT[target]) target = '';
  const cur = target;
  $('brTabs').innerHTML = pages.length > 1 || Object.keys(busyT).length ? '<div class="muted small">要填哪个标签页（不选就自动挑一个没人在填的）：</div>' + pages.map(p => {
    const u = busyT[p.id];
    return '<label><input type="radio" name="tab" value="' + esc(p.id) + '"' + (p.id === cur ? ' checked' : '') + (u ? ' disabled' : '') + '><span>' + esc(p.title || '(无标题)') +
      (u ? ' <span class="st filling">正在填：' + esc(u.label || '') + '</span>' : '') + '<br><span class="muted">' + esc(p.url.slice(0, 90)) + '</span></span></label>';
  }).join('') : '';
}
async function refreshBrowser(){ BR = await api('/api/autofill/browser', {}); renderBrowser(); }
$('brOpen').onclick = () => work(async () => {
  status('正在打开网申专用浏览器…');
  BR = await api('/api/autofill/browser-open', {url: job && /^https?:\/\//.test(job.url || '') ? job.url : ''});
  renderBrowser();
  status('专用浏览器已打开' + (job && job.url ? '，并进入了投递网址' : '') + '。请在里面登录、点到要填写的页面，然后回到这里点“开始填写”。');
});
$('brUrl').onclick = () => work(async () => { BR = await api('/api/autofill/browser-open', {url: job.url}); renderBrowser(); status('已在专用浏览器里打开投递网址（新标签页）。'); });
$('brWin').onclick = () => work(async () => { BR = await api('/api/autofill/browser-open', {url: job.url, new_window: true}); renderBrowser(); status('已在专用浏览器里开了一个新窗口打开投递网址。登录、进入填写页后，在上面选中这个标签页，再点“开始填写”。'); });
$('brRefresh').onclick = () => work(refreshBrowser);
$('brClose').onclick = () => work(async () => { await api('/api/autofill/browser-close', {}); await refreshBrowser(); status('专用浏览器已关闭（登录状态还保存在它的资料目录里）。'); });
$('brTabs').addEventListener('change', e => {
  if(e.target.name !== 'tab') return;
  target = e.target.value;
  if(['paused', 'waiting'].includes(ST.state) && !((BR || {}).busy || {})[target]) work(async () => { ST = await api('/api/autofill/attach', {target_id: target, sid: curSid}); renderState(); status('已改为操作这个标签页。'); });
});

// ---------------------------------------------------------------- 填写
$('goStart').onclick = () => work(async () => {
  if(!BR || !BR.running) throw Error('请先打开专用浏览器，登录并进入填写页面。');
  status('开始填写…');
  ST = await api('/api/autofill/start', {job_id: job ? job.id : '', platform: $('platSel').value, target_id: target});
  curSid = ST.sid || ''; target = ''; lastLogLen = 0; lastPendingSince = 0;
  refreshBrowser().catch(() => {});
  renderState(); schedule();
  if(job && ST.status_change && ST.status_change.changed){ job.st = ST.status_change.status; renderJob(); }
  status('AI 开始填写了。可以看下面的过程；需要你的时候这里和专用浏览器右下角都会提示。');
});
const ctl = (cmd, extra) => work(async () => { ST = await api('/api/autofill/control', Object.assign({cmd, sid: curSid}, extra || {})); renderState(); schedule(); });
$('goPause').onclick = () => ctl('pause');
$('goResume').onclick = () => ctl('resume', {text: $('helpText').value.trim()});
$('goStop').onclick = () => { if(confirm('停止这次填写？已经填进页面的内容不会被清掉。')) ctl('stop'); };
$('goFinish').onclick = () => ctl('finish');
$('hDone').onclick = () => { const t = $('helpText').value.trim(); $('helpText').value = ''; ctl('resume', {text: t}); };
$('hHint').onclick = () => { const t = $('helpText').value.trim(); if(!t){ status('先在框里写一句话告诉 AI 怎么做。', true); return; } $('helpText').value = ''; ctl('hint', {text: t}); };
$('hSkip').onclick = () => { $('helpText').value = ''; ctl('skip'); };
$('hStop').onclick = () => ctl('stop');
$('helpOpts').addEventListener('click', e => {
  const b = e.target.closest('[data-opt]'); if(!b) return;
  const p = ST.pending || {};
  const t = $('helpText').value.trim(); $('helpText').value = '';
  if(p.kind === 'confirm') ctl(b.dataset.opt === '__yes' ? 'approve' : 'reject', {text: t});
  else ctl('option', {value: b.dataset.opt, text: t});
});
$('hintSend').onclick = () => { const t = $('hintNow').value.trim(); if(!t) return; $('hintNow').value = ''; ctl('hint', {text: t}); };
$('doneOpts').addEventListener('click', e => {
  const b = e.target.closest('[data-done]'); if(!b) return;
  work(async () => {
    ST = await api('/api/autofill/complete', {set_status: b.dataset.done === 'yes', sid: curSid});
    renderState();
    if(job){ await loadJobs(); job = jobs.find(x => x.id === job.id) || job; renderJob(); }
    status((ST.done_result || {}).message || '好的。');
  });
});

function schedule(){
  const others = (ST.sessions || []).some(x => ACTIVE.includes(x.state) || x.finished_pending);
  const active = others || ACTIVE.includes(ST.state) || (ST.state === 'finished' && ST.pending);
  if(pollTimer && !active){ clearInterval(pollTimer); pollTimer = null; }
  if(active && !pollTimer) pollTimer = setInterval(poll, 1000);
}
let polling = false;
async function poll(){
  if(polling) return;
  polling = true;
  try{ ST = await api('/api/autofill/state', {sid: curSid}); renderState(); schedule(); }
  catch(e){}
  finally{ polling = false; }
}

function renderSessions(s){
  const list = s.sessions || [];
  if(s.sid && !curSid) curSid = s.sid;
  $('sesBar').hidden = list.length < 2 && !list.some(x => x.sid !== s.sid);
  $('sesBar').innerHTML = '<span class="muted small" style="align-self:center">同时在填（点一份看它的过程）：</span>' + list.map(x =>
    '<span class="ses' + (x.sid === s.sid ? ' cur' : '') + '" data-sid="' + esc(x.sid) + '" role="button" tabindex="0"><i class="dot ' + esc(x.state) + '"></i>' + esc(x.label) +
    ' <span class="muted small">' + esc(STATE_CN[x.state] || x.state) + (x.finished_pending ? ' · 等你确认' : '') + '</span></span>').join('');
  const nAct = list.filter(x => ACTIVE.includes(x.state)).length, max = s.max_parallel || 5;
  const waitingOthers = list.filter(x => x.sid !== s.sid && x.waiting);
  $('parNote').textContent = nAct ? '正在同时填 ' + nAct + ' 份（最多 ' + max + ' 份）。' + (nAct < max ? '要再开一份：在专用浏览器里另开窗口进入填写页，选中那个标签页（和岗位）后点“开始填写”。' : '已到上限。') +
    (waitingOthers.length ? ' 另外有 ' + waitingOthers.length + ' 份在等你：' + waitingOthers.map(x => x.label).join('、') + '。' : '') : '可以同时填几份：每份用专用浏览器里的一个窗口，选好岗位和标签页再点“开始填写”。';
  return nAct >= max;
}
$('sesBar').addEventListener('click', e => {
  const b = e.target.closest('[data-sid]'); if(!b || b.dataset.sid === curSid) return;
  curSid = b.dataset.sid; lastLogLen = 0; lastPendingSince = 0; $('logBox').innerHTML = '';
  poll();
});
function renderState(){
  const s = ST || {state: 'idle'}, st = s.state || 'idle';
  const full = renderSessions(s);
  $('stateTag').textContent = STATE_CN[st] || st; $('stateTag').className = 'state ' + st;
  const active = ACTIVE.includes(st);
  $('goStart').disabled = full;
  $('goStart').textContent = (s.sessions || []).some(x => ACTIVE.includes(x.state)) ? '再开始一份' : '开始填写';
  $('goPause').hidden = st !== 'running';
  $('goResume').hidden = st !== 'paused';
  $('goStop').hidden = !active;
  $('goFinish').hidden = !active;
  const sp = s.sup || {};
  $('supLine').hidden = !sp.enabled;
  $('supLine').innerHTML = sp.enabled ? '监督者 AI：<b>' + esc(sp.name) + '</b> · 已请它 ' + (sp.calls || 0) + ' / ' + (sp.max || 0) + ' 次' + ((sp.log || []).length ? ' · 最近：' + esc(sp.log[sp.log.length - 1].diagnosis || '') : '') +
    (s.visual_calls ? ' · 视觉点选看图 ' + s.visual_calls + ' 次' : '') : '';
  const u = s.usage || {};
  $('runMeta').textContent = st === 'idle' ? '' : '第 ' + (s.steps || 0) + ' / ' + (s.max_steps || 0) + ' 步 · 模型调用 ' + (s.calls || 0) + ' 次 · 输入 ' + (u.input || 0) + (u.cached ? '（缓存 ' + u.cached + '）' : '') + ' / 输出 ' + (u.output || 0) + ' token' +
    (s.platform || s.resume_platform ? ' · 平台：' + (s.platform || '没认出来') + (s.platform_reason ? '（' + s.platform_reason + '）' : '') + '，用的简历：' + s.resume_platform : '') +
    (s.page && s.page.title ? ' · 页面：' + s.page.title : '');
  const sc = s.status_change;
  $('statusChange').textContent = (sc ? '投递进度：' + sc.message + '。' : '') + (s.job ? ' 关联岗位：' + s.job.unit + '（' + s.job.id + '）' : (st !== 'idle' ? ' 没有关联岗位，不会改投递进度。' : ''));
  if(st === 'error') status('出错了：' + (s.error || ''), true);
  renderHelp(s); renderDone(s); renderLive(s); renderPlan(s); renderLog(s);
}
function renderHelp(s){
  const p = s.pending, box = $('helpBox');
  const show = p && ['waiting', 'paused'].includes(s.state);
  box.hidden = !show;
  if(!show) return;
  $('helpMeta').textContent = (KIND_CN[p.kind] || '') + (p.lab ? ' · 相关的格子：' + p.lab : '') + ' · 第 ' + p.step + ' 步';
  $('helpQ').textContent = p.question;
  let opts = '';
  if(p.kind === 'confirm') opts = '<button class="primary" data-opt="__yes">同意</button><button data-opt="__no">不同意</button>';
  else if((p.options || []).length) opts = p.options.map(o => '<button data-opt="' + esc(o) + '">' + esc(o) + '</button>').join('');
  $('helpOpts').innerHTML = opts;
  const simple = ['paused', 'budget', 'error', 'login'].includes(p.kind);
  $('hSkip').hidden = simple; $('hHint').hidden = p.kind === 'budget';
  $('hDone').textContent = p.kind === 'paused' ? '继续' : p.kind === 'login' ? '我登录好了，继续' : p.kind === 'error' ? '重试 / 继续' : p.kind === 'budget' ? '再走 20 步' : '我处理好了，继续';
  $('helpTip').hidden = simple;
  if(p.since !== lastPendingSince){
    lastPendingSince = p.since;
    status('需要你帮忙：' + p.question.split('\n')[0], true);
    try{ document.title = '【需要你】网申助手 · 投递台'; setTimeout(() => { document.title = '网申助手 · 投递台'; }, 8000); }catch(e){}
  }
}
function renderDone(s){
  const box = $('doneBox');
  const p = s.pending;
  box.hidden = s.state !== 'finished';
  if(box.hidden) return;
  $('doneQ').textContent = p ? p.question : '这次填写已经结束。';
  $('doneOpts').innerHTML = p && (p.options || []).length ? '<button class="primary" data-done="yes">改成“已填完”</button><button data-done="no">先不改</button>' : '';
  $('doneRes').textContent = s.done_result ? s.done_result.message : (s.learned && s.learned.length ? '这次学到了 ' + s.learned.length + ' 个技能：' + s.learned.map(x => x.name).join('、') : '');
}
function renderLive(s){
  const e = s.live, box = $('livePanel');
  box.hidden = !e;
  if(!e) return;
  $('liveSpin').hidden = e.state !== 'running';
  $('liveTitle').textContent = 'AI：' + e.label;
  $('liveSum').textContent = (e.model || '准备中') + ' · ' + e.phase + ' · ' + e.elapsed + ' 秒' + (e.state === 'running' && e.idle >= 15 ? ' · 已经 ' + e.idle + ' 秒没有新内容（可能在排队或网络慢）' : '') +
    (e.think_n ? ' · 思考 ' + e.think_n + ' 字' : '') + (e.answer_n ? ' · 回答 ' + e.answer_n + ' 字' : '');
  const show = $('liveShow').checked;
  $('liveBody').innerHTML = (show && e.think ? '<pre class="think">' + (e.think_n > e.think.length ? '…' : '') + esc(e.think) + '</pre>' : '') +
    (e.answer ? '<pre class="ans">' + (e.answer_n > e.answer.length ? '…' : '') + esc(e.answer) + '</pre>' : '') + (e.note ? '<div class="muted small">' + esc(e.note) + '</div>' : '');
}
function renderPlan(s){
  const icon = {done: '✓', doing: '▶', todo: '○', human: '✋', skip: '–'};
  $('planList').innerHTML = (s.plan || []).length ? s.plan.map(p => '<li class="' + (p.status === 'done' ? 'good' : p.status === 'human' ? 'warn' : '') + '"><span class="s">' + (icon[p.status] || '○') + '</span>' + esc(p.item) + '</li>').join('') : '<li class="muted">开始后显示</li>';
  $('humanList').innerHTML = (s.human || []).length ? s.human.map(x => '<li>' + esc(x) + '</li>').join('') : '<li class="muted">暂无</li>';
  const rv = (s.review || []).concat((s.final_issues || []).map(x => '程序检查：' + x));
  $('reviewList').innerHTML = rv.length ? rv.map(x => '<li>' + esc(x) + '</li>').join('') : '<li class="muted">暂无</li>';
}
function renderLog(s){
  const log = s.log || [];
  if(!log.length){ return; }
  const box = $('logBox');
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 30;
  box.innerHTML = log.map(e => '<div class="' + esc(e.k) + '"><span class="t">' + esc(e.t) + '</span>' + esc(e.m) + '</div>').join('');
  if(atEnd || log.length !== lastLogLen) box.scrollTop = box.scrollHeight;
  lastLogLen = log.length;
}
$('liveShow').addEventListener('change', () => renderLive(ST));

// ---------------------------------------------------------------- 技能与经验
async function loadSkills(){
  const j = await api('/api/autofill/skills', {});
  const SRC = {builtin: '内置', ai: 'AI 总结', human: '你的指导', demo: '你的演示'};
  $('skillCount').textContent = j.skills.length + ' 个技能 · ' + j.notes.length + ' 条经验';
  $('skillRows').innerHTML = j.skills.map(s => {
    const off = s.enabled === false || (s.source !== 'builtin' && s.fail >= 3 && s.fail > s.ok);
    return '<tr><td><b>' + esc(s.name) + '</b><div class="muted small">' + esc(s.id) + (s.updated ? ' · ' + esc(s.updated) : '') + '</div></td>' +
      '<td class="small">' + esc(s.widget) + (s.host ? '<br>网站：' + esc(s.host) : '') + (s.label ? '<br>格子：' + esc(s.label) : '') + '</td>' +
      '<td><span class="tag ' + esc(s.source) + '">' + (SRC[s.source] || s.source) + '</span>' + (off ? '<span class="tag off">已停用</span>' : '') + '</td>' +
      '<td class="small">' + (s.ok || 0) + ' / ' + (s.fail || 0) + '</td>' +
      '<td class="small" style="max-width:420px">' + esc(s.how || '') + '<details><summary class="small muted">步骤</summary><code class="small">' + esc(JSON.stringify(s.macro)) + '</code></details></td>' +
      '<td style="white-space:nowrap"><button class="small" data-sk="' + esc(s.id) + '" data-on="' + (off ? 1 : 0) + '">' + (off ? '启用' : '停用') + '</button>' +
      (s.source !== 'builtin' ? ' <button class="small danger" data-del="' + esc(s.id) + '">删除</button>' : '') + '</td></tr>';
  }).join('');
  const SC = {global: '通用', platform: '平台', site: '网站'}, NS = {ai: 'AI 发现', human: '你写的', error: '表单报错'};
  $('noteRows').innerHTML = j.notes.length ? j.notes.map(n => '<div class="row small" style="border-bottom:1px solid var(--line);padding:5px 0"><span class="tag">' + (SC[n.scope] || n.scope) + (n.key ? '：' + esc(n.key) : '') + '</span><span class="grow">' + esc(n.text) + '</span><span class="muted">' + (NS[n.source] || '') + '</span><button class="small" data-note="' + esc(n.id) + '">删除</button></div>').join('') : '<p class="muted">还没有。</p>';
}
$('skillBox').addEventListener('toggle', () => { if($('skillBox').open) work(loadSkills); });
$('skillRows').addEventListener('click', e => {
  const t = e.target.closest('[data-sk]'), d = e.target.closest('[data-del]');
  if(t) work(async () => { await api('/api/autofill/skill-toggle', {id: t.dataset.sk, enabled: t.dataset.on === '1'}); await loadSkills(); });
  if(d && confirm('删除这个技能？（文件会改名留底，不会彻底删掉）')) work(async () => { await api('/api/autofill/skill-delete', {id: d.dataset.del}); await loadSkills(); });
});
$('noteRows').addEventListener('click', e => { const b = e.target.closest('[data-note]'); if(b) work(async () => { await api('/api/autofill/note-delete', {id: b.dataset.note}); await loadSkills(); }); });
$('noteAdd').onclick = () => work(async () => {
  await api('/api/autofill/note-add', {scope: $('noteScope').value, key: $('noteKey').value.trim(), text: $('noteText').value.trim()});
  $('noteText').value = ''; await loadSkills(); status('已添加经验，下次填写时会告诉 AI。');
});

// ---------------------------------------------------------------- 简历（在“我的简历”里编辑，这里只显示有哪几份）
function renderResumes(list){
  const has = list.filter(r => r.exists);
  $('resumeSum').textContent = has.length ? '已有：' + has.map(r => r.platform).join('、') + (INIT.rules ? '，并会按你的填写规矩来' : '') : '还没有简历';
}

// ---------------------------------------------------------------- 设置
function renderSettings(s){
  $('sThreshold').value = s.threshold; $('sThresholdV').textContent = s.threshold + '（越小越常问你）';
  $('sSteps').value = s.max_steps; $('sFail').value = s.max_fail; $('sShots').value = s.screenshots;
  $('sPath').value = s.browser_path || ''; $('sPort').value = s.browser_port; $('sEdit').checked = s.allow_edit; $('sLearn').checked = s.learn;
  $('sPar').value = s.max_parallel; $('sWait').value = s.search_wait; $('sVisual').checked = s.visual;
  $('supOn').checked = s.sup_enabled; $('supModel').value = s.sup_model || ''; $('supVision').value = s.sup_vision || 'auto'; $('supMax').value = s.sup_max_calls;
  renderSup(s);
}
function renderSup(s){
  s = s || INIT.settings;
  if(!AIS){ $('supProv').innerHTML = '<option value="' + esc(s.sup_provider || '') + '">' + esc(s.sup_provider || '（打开设置时读取）') + '</option>'; return; }
  $('supProv').innerHTML = '<option value="">（请选择）</option>' + provOptions(s.sup_provider || '');
  pickerFor($('supProv'), $('supPick'), $('supModel'), false);
}
$('supProv').onchange = () => { pickerFor($('supProv'), $('supPick'), $('supModel'), false); };
$('supPick').addEventListener('change', () => { if($('supPick').value === MANUAL){ $('supModel').hidden = false; $('supModel').focus(); } else { $('supModel').value = $('supPick').value; $('supModel').hidden = true; } });
$('supTest').onclick = () => work(async () => {
  $('supMsg').textContent = '正在测试…';
  const j = await api('/api/autofill/sup-test', {provider: $('supProv').value, model: $('supModel').value.trim()});
  $('supMsg').textContent = j.message; status(j.message);
});
$('sThreshold').addEventListener('input', () => { $('sThresholdV').textContent = $('sThreshold').value + '（越小越常问你）'; });
$('sSave').onclick = () => work(async () => {
  const j = await api('/api/autofill/settings', {patch: {threshold: +$('sThreshold').value, max_steps: +$('sSteps').value, max_fail: +$('sFail').value,
    screenshots: $('sShots').value, browser_path: $('sPath').value.trim(), browser_port: +$('sPort').value,
    allow_edit: $('sEdit').checked, learn: $('sLearn').checked, max_parallel: +$('sPar').value, search_wait: +$('sWait').value, visual: $('sVisual').checked,
    sup_enabled: $('supOn').checked, sup_provider: $('supProv').value, sup_model: $('supModel').value.trim(), sup_vision: $('supVision').value, sup_max_calls: +$('supMax').value}});
  if(j.settings.sup_enabled && (!j.settings.sup_provider || !j.settings.sup_model)) status('监督者已勾选，但还没选服务商或模型，暂时不会启用。', true);
  INIT.settings = j.settings; renderSettings(j.settings); $('sMsg').textContent = '已保存（下一次开始填写时生效）';
});

// ---- 这个功能用的 AI（跟随全局 / 单独设置；单独设置时图像识别与信息处理可分可合）—— 与“AI找工作”同一套
function renderAiLine(){
  const a = AF;
  if(!a.ready){ $('aiLine').innerHTML = 'AI：<span class="warn">还没有配置</span> <a href="/tools#settings">去设置</a>'; return; }
  const miss = [a.vision_eff, a.text_eff].filter(x => !x.configured).map(x => x.label);
  $('aiLine').innerHTML = 'AI：<b>' + esc(a.name) + '</b>（' + (a.follow ? '跟随全局设置' : '网申助手单独设置') + '）' +
    (miss.length ? ' · <span class="warn">' + esc([...new Set(miss)].join('、')) + ' 还没有密钥</span> <a href="/tools#settings">去填写</a>' : '');
}
async function loadAiStatus(){ AIS = await api('/api/ai/status', {}); }
function provOptions(cur){ return AIS.providers.map(p => '<option value="' + p.id + '"' + (p.id === cur ? ' selected' : '') + '>' + esc(p.label) + (p.configured ? '' : '（未配置密钥）') + '</option>').join(''); }
function canList(p){ return p.model_list === 'builtin' || (p.configured && (p.id !== 'custom' || AIS.custom.base)); }
function loadModels(pid){ if(modelLists[pid]) return Promise.resolve(modelLists[pid]); return api('/api/ai/models', {provider: pid}).then(j => (modelLists[pid] = j)); }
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
  const a = AF;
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
  $('aiKeyWarn').innerHTML = miss.length ? esc(miss.join('、')) + ' 还没有配置 API Key：请到 <a href="/tools#settings">AI 设置</a> 选中这家并填好密钥。' : '';
}
async function reloadScope(){ const j = await api('/api/autofill/init', {}); INIT = j; AF = j.ai; renderAiLine(); }
$('setBox').addEventListener('toggle', () => { if($('setBox').open) work(async () => { await loadAiStatus(); renderSup(); if(!AF.follow) renderAiBox(); }); });
document.querySelectorAll('input[name="aiFollow"]').forEach(r => r.addEventListener('change', e => work(async () => {
  const follow = e.target.value === 'follow';
  await api('/api/ai/settings', {scope: 'autofill', follow});
  await loadAiStatus(); await reloadScope(); renderAiBox();
  status(follow ? '网申助手改为跟随全局 AI 设置。' : '网申助手改为单独设置：先以全局设置为起点，改好后点“保存模型设置”。');
})));
document.querySelectorAll('input[name="tMode"]').forEach(r => r.addEventListener('change', e => { $('tBox').hidden = e.target.value !== 'separate'; keyWarn(); }));
$('vProv').onchange = () => { const p = AIS.providers.find(x => x.id === $('vProv').value); $('vModel').value = (AF.models || {})[p.id] || p.model || ''; pickerFor($('vProv'), $('vPick'), $('vModel'), true); keyWarn(); };
$('tProv').onchange = () => { const p = AIS.providers.find(x => x.id === $('tProv').value); $('tModel').value = (AF.text.models || {})[p.id] || p.text_model || ''; pickerFor($('tProv'), $('tPick'), $('tModel'), false); keyWarn(); };
[['vPick', 'vModel'], ['tPick', 'tModel']].forEach(([s, i]) => $(s).addEventListener('change', () => {
  if($(s).value === MANUAL){ $(i).hidden = false; $(i).focus(); } else { $(i).value = $(s).value; $(i).hidden = true; }
}));
async function aiSave(){
  const separate = document.querySelector('input[name="tMode"]:checked')?.value === 'separate';
  const body = {scope: 'autofill', follow: false, active: $('vProv').value, provider: $('vProv').value, model: $('vModel').value.trim(), text_separate: separate};
  if(separate){ body.text_provider = $('tProv').value; body.text_model = $('tModel').value.trim(); }
  await api('/api/ai/settings', body);
  await reloadScope(); $('aiNow').textContent = '现在：' + AF.name;
}
$('aiSave').onclick = () => work(async () => { await aiSave(); $('aiMsg').textContent = '已保存'; status('网申助手的模型已保存：' + AF.name); });
$('aiTestV').onclick = () => work(async () => { await aiSave(); $('aiMsg').textContent = '正在测试…'; const j = await api('/api/ai/test', {scope: 'autofill', role: 'vision', provider: $('vProv').value}); $('aiMsg').textContent = j.message; status(j.message); });
$('aiTestT').onclick = () => work(async () => {
  await aiSave(); $('aiMsg').textContent = '正在测试…';
  const separate = AF.text.separate;
  const j = await api('/api/ai/test', separate ? {scope: 'autofill', role: 'text', provider: $('tProv').value} : {scope: 'autofill', role: 'vision', provider: $('vProv').value});
  $('aiMsg').textContent = j.message + (separate ? '' : '（信息处理与图像识别同一个模型）'); status(j.message);
});

// ---------------------------------------------------------------- 启动
// 同一页分两块：“单独填一份”和“技能和设置”（#more）。填写在后台进行，切来切去不影响。
function showView(){
  const v = location.hash === '#more' ? 'more' : 'fill';
  document.querySelectorAll('[data-view]').forEach(el => { el.hidden = el.dataset.view !== v; });
  document.querySelectorAll('.td-sub a').forEach(a => { if(a.getAttribute('href') === '/autofill' + (v === 'more' ? '#more' : '')) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  if(v === 'more' && INIT) $('setBox').open = true;
}
document.querySelector('.td-sub').addEventListener('click', e => {   // 在“技能和设置”里点回“单独填一份”：只换显示，不重新加载
  if(e.target.getAttribute('href') === '/autofill' && location.hash){ e.preventDefault(); history.pushState(null, '', location.pathname + location.search); showView(); }
});
window.addEventListener('hashchange', showView);
window.addEventListener('popstate', showView);
showView();
(async function init(){
  try{
    TD.privacy.card($('privCard'));
    INIT = await api('/api/autofill/init', {sid: /^[0-9a-f]{8}$/.test(new URLSearchParams(location.search).get('sid') || '') ? new URLSearchParams(location.search).get('sid') : ''});
    ST = INIT.state; BR = INIT.browser; AF = INIT.ai; curSid = ST.sid || '';
    $('platSel').innerHTML += INIT.platforms.map(p => '<option value="' + esc(p) + '">' + esc(p) + '</option>').join('');
    renderSettings(INIT.settings); renderResumes(INIT.resumes); renderAiLine(); renderAiBox(); renderBrowser();
    showView();
    $('skillCount').textContent = INIT.skills + ' 个技能 · ' + INIT.notes + ' 条经验';
    await loadJobs();
    const want = new URLSearchParams(location.search).get('job') || ls('td-af-job', '');
    if(want) pickJob(want);
    renderState(); schedule();
    slowTimer = setInterval(() => { if(!busy) refreshBrowser().catch(() => {}); if(!pollTimer) poll(); }, 5000);
    const noResume = INIT.resumes.every(r => !r.exists);
    if(ACTIVE.includes(ST.state)) status('有一个填写正在进行，下面是它的实时过程。');
    else if(noResume) status('还没有简历。请先到“我的简历”填好主简历，再回来开始填写。', true);
    else if(!job) status('准备就绪。可以先选一个岗位（开始时会把它的进度改成“填写中”），也可以不选，直接打开专用浏览器。');
  }catch(e){ status(e.message, true); }
})();

