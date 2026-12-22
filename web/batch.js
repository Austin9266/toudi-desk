// 网申助手 · 同时填几份：上面是正在处理的几份（每份一张卡片、一个浏览器窗口），下面是按“星标 + 闪电”排好的队。
// 窗口、线程、填写都在 batch_fill.py / autofill.py，这里只显示状态、转发按钮。关掉这个页面不会停下正在填的。
'use strict';
const $ = id => document.getElementById(id), M = window.TD_MARKS, esc = M.esc, post = M.post;
const ACTIVE = ['starting', 'running', 'paused', 'waiting'];
const CN = {ready: '等你点开始', closed: '窗口已关', starting: '准备中', running: '正在填', paused: '已暂停', waiting: '等你帮忙', finished: '填完了', stopped: '已停止', error: '出错了'};
let D = {lanes: [], max: 5}, jobs = [], today = '', sig = '', picked = new Set(), shown = 60, timer = null, polling = false, plats = [], opening = false;
const cards = new Map();   // 跑道 id → {el, 各块上次的内容, 正在发的请求}

function ls(k, d){ try{ const v = JSON.parse(localStorage.getItem(k) || 'null'); return v == null ? d : v; }catch(e){ return d; } }
function save(k, v){ try{ localStorage.setItem(k, JSON.stringify(v)); }catch(e){} }
function say(s, bad){ $('say').textContent = s; $('say').className = bad ? 'bad' : ''; }

// ---------------------------------------------------------------- 正在处理
const need = a => a.state === 'waiting' || a.state === 'finished' && a.run && a.run.pending;
function setHtml(c, k, html){ if(c.h[k] !== html){ c.h[k] = html; c.el.querySelector('[data-r="' + k + '"]').innerHTML = html; } }
function btn(cmd, text, cls, extra){ return '<button type="button" data-do="' + cmd + '"' + (cls ? ' class="' + cls + '"' : '') + (extra || '') + '>' + text + '</button>'; }
function mmss(s){ return s < 60 ? s + ' 秒' : Math.floor(s / 60) + ' 分' + (s % 60 ? ' ' + s % 60 + ' 秒' : ''); }

function drawLane(a){
  let c = cards.get(a.id);
  if(!c){
    const el = document.createElement('article');
    el.className = 'lane'; el.dataset.lane = a.id;
    el.innerHTML = '<div data-r="head"></div><div data-r="bar"></div><div class="now" data-r="now"></div><div data-r="ask"></div><textarea aria-label="告诉 AI 怎么做" rows="1" hidden></textarea>' +
      '<div data-r="note"></div><div data-r="todo"></div><div class="ops main" data-r="ops"></div><details><summary>过程记录</summary><div class="lg" data-r="log"></div></details>';
    c = {el, h: {}, busy: false}; cards.set(a.id, c);
  }
  const r = a.run, st = a.state, p = r && r.pending, job = jobs.find(x => x['岗位ID'] === a.job.id);
  const asking = p && (st === 'waiting' || st === 'paused' || st === 'finished');
  c.el.className = 'lane' + (need(a) ? ' need' : '') + (st === 'error' ? ' bad' : '');
  c.el.setAttribute('aria-label', a.job.unit);
  const label = c.busy && c.op ? c.op : r && r.stopping && ACTIVE.includes(st) ? '正在停…' : r && r.pausing && ACTIVE.includes(st) ? '正在暂停…' : CN[st] || st;
  setHtml(c, 'head', '<div class="lh"><span class="co">' + esc(a.job.unit) + '</span><span class="pill ' + st + '">' + label + '</span></div>' +
    '<div class="lm">' + (job ? M.stars(job) + M.flash(job) + '<span>' + esc(job['投递截止时间'] || '') + '</span>' : '') + '<span class="pos" title="' + esc(a.job.pos) + '">' + esc(a.job.track_pos || a.job.pos) + '</span></div>');
  const pct = r ? st === 'finished' ? 100 : Math.round(100 * Math.min(1, planDone(r))) : 0;
  setHtml(c, 'bar', r ? '<div class="prog" role="progressbar" aria-label="这一页的进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + pct + '"><i style="width:' + pct + '%"></i></div>' : '');
  const lv = r && r.live && r.live.state === 'running' ? r.live : null, doing = r && (r.plan || []).find(x => x.status === 'doing');
  setHtml(c, 'now', st === 'ready' ? '窗口开好了。先在那个窗口里登录、点到填写表格的那一页，再点“开始”。' :
    st === 'closed' ? '这个窗口已经关掉了。' + (r ? '已经填的内容以网站保存的为准。' : '') :
    st === 'error' ? '<b>' + esc(r.error || '出错了') + '</b>' :
    '第 ' + r.steps + ' 步' + (r.resume_platform ? ' · 简历：' + esc(r.resume_platform) : '') + ' · ' + mmss(r.elapsed) +
      (st === 'running' && doing ? '<br><b>' + esc(doing.item) + '</b>' : '') + (st === 'running' && lv ? '<br><i class="td-spin" style="width:13px;height:13px;border-width:2px;vertical-align:-2px;margin-right:6px"></i>' + esc(lv.label) + '，' + lv.elapsed + ' 秒' + (lv.idle >= 20 ? '（已经 ' + lv.idle + ' 秒没动静，可能在排队）' : '') + (lv.tail ? '<span class="tail">…' + esc(lv.tail) + '</span>' : '') : ''));
  let ask = '';
  if(asking){
    let o = '';
    if(st === 'finished') o = (p.options || []).length ? btn('done-yes', '改成“已填完”', 'primary') + btn('done-no', '先不改') : '';
    else if(p.kind === 'confirm') o = btn('approve', '同意', 'primary') + btn('reject', '不同意');
    else o = (['budget', 'error'].includes(p.kind) ? [] : p.options || []).map(x => btn('option', esc(x), '', ' data-v="' + esc(x) + '"')).join('');
    const simple = ['paused', 'budget', 'error', 'login'].includes(p.kind);
    const go = st === 'finished' || p.kind === 'confirm' ? '' : btn('resume', {paused: '继续', login: '登录好了，继续', error: '重试', budget: '再走 20 步'}[p.kind] || '我处理好了，继续', 'primary');
    ask = '<div class="ask"><div class="q">' + esc(p.question) + '</div><div class="ops">' + o + go + (st === 'finished' || p.kind === 'budget' ? '' : btn('hint', '按我写的做')) + (simple || st === 'finished' ? '' : btn('skip', '跳过这项')) + '</div></div>';
  }
  setHtml(c, 'ask', ask);
  const ta = c.el.querySelector('textarea');
  ta.hidden = !(ACTIVE.includes(st) && st !== 'starting');
  ta.placeholder = asking ? '可以写一句话告诉 AI 怎么做' : '想补充什么，写在这里，回车发给它';
  const sel = a.tabs.length ? '<div class="note" style="color:var(--ink2)">这个窗口有几个标签页，填哪一个：<select data-tab aria-label="选择标签页">' + a.tabs.map(t => '<option value="' + esc(t.id) + '"' + (t.id === a.target ? ' selected' : '') + '>' + esc(t.title) + '</option>').join('') + '</select></div>' : '';
  setHtml(c, 'note', (st !== 'running' ? sel : '') + (a.same_site.length ? '<div class="note">和“' + esc(a.same_site.join('、')) + '”是同一个网站、同一份在线简历，一起改可能互相覆盖，建议先填完一份再开另一份。</div>' : ''));
  const ul = (t, l) => l.length ? '<b>' + t + '</b><ul>' + l.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul>' : '';
  const td = r ? ul('要你自己做的', r.human || []) + ul('建议核对', (r.review || []).concat(r.final_issues || [])) : '';
  setHtml(c, 'todo', td ? '<div class="todo">' + td + '</div>' : '');
  const halt = r && (r.stopping || r.pausing), plat = '<select data-plat aria-label="用哪个平台的简历"><option value="">简历自动识别</option>' + plats.map(x => '<option>' + esc(x) + '</option>').join('') + '</select>';
  let ops = '';
  if(st === 'ready') ops = btn('start', '开始', 'primary') + plat;
  else if(st === 'closed') ops = btn('reopen', '重新打开窗口', 'primary');
  else if(st === 'stopped' || st === 'error') ops = a.window ? btn('start', '接着填', 'primary') : btn('reopen', '重新打开窗口', 'primary');
  else if(st === 'finished') ops = a.window ? btn('start', '再填一遍') : '';
  else if(st === 'starting' || st === 'running') ops = btn('pause', '暂停', '', halt ? ' disabled' : '');
  if(ACTIVE.includes(st)) ops += (a.window ? '' : btn('reopen', '重新打开窗口')) + btn('stop', '停止', 'danger', r.stopping ? ' disabled' : '') + btn('finish', '算填完了', 'q');
  ops += (a.window ? btn('front', '看窗口', 'q') : '') + (r ? '<a class="tk-link" style="font-size:13px" href="/autofill?sid=' + esc(r.sid) + '">详细过程</a>' : '') + (ACTIVE.includes(st) && st !== 'paused' ? '' : btn('remove', '移出', 'q'));
  setHtml(c, 'ops', ops);
  c.el.querySelector('details').hidden = !r;
  const lg = c.el.querySelector('.lg'), end = lg.scrollHeight - lg.scrollTop - lg.clientHeight < 30;
  setHtml(c, 'log', r ? r.log.map(e => '<div class="' + esc(e.k) + '"><i>' + esc(e.t) + '</i>' + esc(e.m) + '</div>').join('') : '');
  if(end) lg.scrollTop = lg.scrollHeight;
  return c.el;
}
function planDone(r){ const l = r.plan || []; return l.length ? l.filter(x => ['done', 'human', 'skip'].includes(x.status)).length / l.length : 0; }

function render(){
  const box = $('lanes'), ids = D.lanes.map(a => a.id);
  for(const [id, c] of cards) if(!ids.includes(id)){ c.el.remove(); cards.delete(id); }
  const e = box.querySelector('.empty'); if(e && ids.length) e.remove();
  D.lanes.forEach((a, i) => { const el = drawLane(a); if(box.children[i] !== el) box.insertBefore(el, box.children[i] || null); });
  if(!ids.length && !box.querySelector('.empty')) box.innerHTML = '<div class="empty">还没有打开的岗位。在下面勾几个（最多 ' + D.max + ' 个），点“打开窗口”。每个岗位会各开一个浏览器窗口，登录好、进到填写页后回这里点“开始”。</div>';
  const n = f => D.lanes.filter(f).length, w = n(need), run = n(a => ['starting', 'running'].includes(a.state)), rd = n(a => a.state === 'ready'), ps = n(a => a.state === 'paused');
  $('sum').textContent = ids.length ? ids.length + ' / ' + D.max + ' 份' + (run ? ' · ' + run + ' 份在填' : '') + (w ? ' · ' + w + ' 份等你' : '') + (ps ? ' · ' + ps + ' 份暂停' : '') : '';
  $('allStart').hidden = rd < 2; $('allStart').textContent = '这 ' + rd + ' 份都开始';
  $('allPause').hidden = run < 2; $('allResume').hidden = ps < 2; $('allResume').textContent = '这 ' + ps + ' 份都继续';
  document.title = (w ? '【' + w + ' 份等你】' : '') + '网申助手 · 投递台';
}
function apply(d){
  const ids = x => x.lanes.map(a => a.job.id).join(), moved = ids(D) !== ids(d);
  D = d; render(); if(moved) queue(); else foot();
  if(d.signature && d.signature !== sig) loadJobs();
}
async function poll(){
  if(polling) return; polling = true;
  let ok = true;
  try{ apply(await post('/api/autofill/batch-state', {})); if($('say').dataset.off){ delete $('say').dataset.off; say(''); } }
  catch(e){ ok = false; $('say').dataset.off = 1; say(e.message + ' 启动投递台的终端窗口是不是关了？恢复后这里会自动接上。', true); }
  polling = false;
  clearTimeout(timer);
  timer = setTimeout(poll, ok && D.lanes.some(a => ACTIVE.includes(a.state)) ? 1000 : 4000);
}
async function send(id, op, body){
  const c = cards.get(id); if(!c || c.busy) return;
  c.busy = true; c.op = {start: '正在开始…', reopen: '正在打开…', remove: '正在移出…'}[op] || {pause: '正在暂停…', stop: '正在停…'}[(body || {}).cmd] || '';
  c.el.querySelectorAll('.main button').forEach(b => { b.disabled = true; }); render(); c.el.style.cursor = 'progress'; c.el.setAttribute('aria-busy', 'true');
  try{ apply(await post('/api/autofill/batch-' + op, Object.assign({lane: id}, body || {}))); return true; }
  catch(e){ const a = D.lanes.find(x => x.id === id); say((a ? a.job.unit + '：' : '') + e.message, true); }
  finally{ c.busy = false; c.op = ''; delete c.h.ops; render(); c.el.style.cursor = ''; c.el.removeAttribute('aria-busy'); }
}
function mark(t){   // 星星 / 闪电，卡片和排队列表共用
  const s = t.closest('[data-tkstar]'), f = t.closest('[data-tkedit]');
  if(!s && !f) return false;
  const r = jobs.find(x => x['岗位ID'] === (s ? s.dataset.tkid : f.dataset.tkedit)); if(!r) return true;
  if(s) M.setStar(r, +s.dataset.tkstar).then(loadJobs, e => say('没标上：' + e.message, true));
  else M.edit(f, r, loadJobs);
  return true;
}
$('lanes').addEventListener('click', async e => {
  if(mark(e.target)) return;
  const b = e.target.closest('[data-do]'); if(!b) return;
  const el = b.closest('.lane'), id = el.dataset.lane, a = D.lanes.find(x => x.id === id), cmd = b.dataset.do, ta = el.querySelector('textarea'), text = ta.value.trim();
  say('');
  if(cmd === 'start'){ const s = el.querySelector('[data-plat]'); return send(id, 'start', {platform: s ? s.value : ''}); }
  if(cmd === 'done-yes' || cmd === 'done-no') return send(id, 'complete', {set_status: cmd === 'done-yes'});
  if(cmd === 'reopen' || cmd === 'front') return send(id, cmd);
  if(cmd === 'remove'){
    const unit = a.job.unit;
    if(await send(id, 'remove', {close_window: a.state === 'finished'})) say(unit + ' 已移出。' + (a.window && a.state !== 'finished' ? '浏览器窗口还留着，可以自己关。' : ''));
    return;
  }
  if(cmd === 'hint' && !text){ ta.focus(); return say(a.job.unit + '：先在框里写一句话，告诉 AI 怎么做。', true); }
  if(await send(id, 'control', {cmd, text: ['pause', 'stop', 'finish'].includes(cmd) ? '' : text, value: b.dataset.v || ''}) && !['pause', 'stop', 'finish'].includes(cmd) && ta.value.trim() === text) ta.value = '';
});
$('lanes').addEventListener('change', e => { if(e.target.matches('[data-tab]')) send(e.target.closest('.lane').dataset.lane, 'tab', {target: e.target.value}); });
$('lanes').addEventListener('keydown', async e => {
  if(e.key !== 'Enter' || e.shiftKey || e.isComposing || !e.target.matches('textarea')) return;
  e.preventDefault();
  const t = e.target, text = t.value.trim();
  if(text && await send(t.closest('.lane').dataset.lane, 'control', {cmd: 'hint', text}) && t.value.trim() === text) t.value = '';
});
const each = (st, op, body) => D.lanes.filter(a => st.includes(a.state)).forEach(a => send(a.id, op, body));
$('allStart').onclick = () => say('') || each(['ready'], 'start');
$('allPause').onclick = () => each(['starting', 'running'], 'control', {cmd: 'pause'});
$('allResume').onclick = () => each(['paused'], 'control', {cmd: 'resume'});

// ---------------------------------------------------------------- 排队
async function loadJobs(){
  let j;
  try{ j = await (await fetch('/api/jobs')).json(); }catch(e){ return; }
  if(!j.records) return;
  jobs = j.records; today = j.today; sig = j.signature || D.signature || sig;
  render(); queue();
}
const url = r => String(r['投递网址'] || '').trim();
function hitch(r){ return !/^https?:\/\/\S+$/i.test(url(r)) ? '没有能打开的网址' : /^https?:\/\/mp\.weixin\.qq\.com/i.test(url(r)) ? '是公众号文章，不是填写页' : ''; }
// 和 priority.sort_key 同一个顺序
function cmp(a, b){
  const u = r => r._urg.solid ? r._urg.n : 1.5, d = r => r._urg.days == null ? 9999 : r._urg.days;
  return b._score - a._score || u(b) - u(a) || d(a) - d(b) || b._star - a._star || (a['岗位ID'] < b['岗位ID'] ? -1 : 1);
}
function list(){
  const q = $('qq').value.trim().toLowerCase(), on = new Set(D.lanes.map(a => a.job.id));
  return jobs.filter(r => !r._archived && !r['清退时间'] && ['', '未投递', '填写中'].includes(r['投递状态'] || '') && r['意向'] !== '不考虑' && !on.has(r['岗位ID']) &&
    !(r._urg.days != null && r._urg.days < 0) && (r._star || $('qAll').checked || q) && (!$('qDate').checked || r._urg.solid) &&
    (!q || (r['岗位ID'] + r['单位名称'] + r['可投递岗位'] + r['投递岗位'] + r['工作地点']).toLowerCase().includes(q))).sort(cmp);
}
function queue(){
  const l = list(), ids = new Set(jobs.map(r => r['岗位ID'])), box = $('queue');
  D.lanes.forEach(a => picked.delete(a.job.id));
  picked.forEach(x => { if(!ids.has(x)) picked.delete(x); });
  $('qn').textContent = l.length + ' 个还没投 · 星数加闪电数，高的在前';
  const f = document.activeElement, keep = f && box.contains(f) ? [f.dataset.pick, f.dataset.tkstar, f.dataset.tkid, f.dataset.tkedit] : null;
  box.innerHTML = l.length ? '<div class="qr hd"><span></span><span class="no">排位</span><span>星标</span><span>紧迫</span><span>单位</span><span>岗位</span><span>截止</span></div>' + l.slice(0, shown).map((r, i) => {
    const id = r['岗位ID'], h = hitch(r), u = r._urg;
    return '<div class="qr' + (picked.has(id) ? ' on' : '') + '"><input class="c1" type="checkbox" data-pick="' + esc(id) + '" aria-label="选 ' + esc(r['单位名称']) + '"' + (picked.has(id) ? ' checked' : '') + '><span class="no">' + (i + 1) + '</span><span class="st">' + M.stars(r) + '</span><span class="fl">' + M.flash(r) + '</span>' +
      '<div class="un"><div class="co"><a href="/#' + esc(id) + '">' + esc(r['单位名称']) + '</a></div><div class="sub">' + esc([r['工作地点'], r['投递状态'] === '填写中' ? '填写中' : ''].filter(Boolean).join(' · ')) + '</div></div>' +
      '<div class="ps"><div class="pos">' + esc(r['投递岗位'] || r['可投递岗位']) + '</div>' + (h ? '<button type="button" class="w" data-tkedit="' + esc(id) + '">' + h + '，改网址</button>' : '') + '</div>' +
      '<div class="dl' + (u.days != null && u.days <= 7 ? ' hot' : '') + '">' + esc(u.days != null ? (r._deadline || '') : r['投递截止时间'] || '没写') + (u.days != null ? '<br>' + (u.days ? '还剩 ' + u.days + ' 天' : '今天截止') : '') + '</div></div>';
  }).join('') + (l.length > shown ? '<button type="button" class="link more" id="qMore">再显示 60 个（还有 ' + (l.length - shown) + ' 个）</button>' : '')
    : '<div class="empty" style="border:0">没有符合的岗位。' + ($('qAll').checked ? '' : '可以先到岗位库标几颗星，或勾选“也列出没标星的”。') + '</div>';
  if(keep){
    const x = keep[0] ? box.querySelector('[data-pick="' + keep[0] + '"]') : keep[1] ? box.querySelector('[data-tkstar="' + keep[1] + '"][data-tkid="' + keep[2] + '"]') : keep[3] ? box.querySelector('[data-tkedit="' + keep[3] + '"]') : null;
    if(x) x.focus({preventScroll: true});
  }
  foot();
}
function free(){ return D.max - D.lanes.filter(a => !(a.state === 'finished' && !a.run.pending)).length; }
function foot(){
  const n = picked.size, f = free();
  $('pickN').textContent = opening ? '正在打开窗口…' : n ? '选了 ' + n + ' 个' + (n > f ? '，现在只能再开 ' + f + ' 个' : '') : f ? '还能再开 ' + f + ' 个' : '已经开满 ' + D.max + ' 个，填完或移出一份才能再开';
  $('openBtn').disabled = opening || !n || n > f; $('openBtn').textContent = '打开' + (n ? '这 ' + n + ' 个' : '') + '窗口';
  $('pickNone').hidden = !n;
  document.querySelectorAll('[data-auto]').forEach(b => { b.disabled = opening || !f; });
}
$('queue').addEventListener('change', e => {
  const id = e.target.dataset.pick; if(!id) return;
  if(e.target.checked) picked.add(id); else picked.delete(id);
  e.target.closest('.qr').classList.toggle('on', e.target.checked); foot();
});
$('queue').addEventListener('click', e => { if(e.target.id === 'qMore'){ shown += 60; queue(); } else mark(e.target); });
document.querySelectorAll('[data-auto]').forEach(b => { b.onclick = () => {
  const want = Math.min(+b.dataset.auto, free()), hosts = new Set(), out = [];
  D.lanes.forEach(a => { try{ hosts.add(new URL(a.job.url).hostname); }catch(e){} });
  let same = 0, bad = 0;
  for(const r of list()){   // 跳过打不开的；同一个网站只取一个，免得两份同时改一份在线简历
    if(out.length >= want) break;
    if(hitch(r)){ bad++; continue; }
    let h = ''; try{ h = new URL(url(r)).hostname; }catch(e){ bad++; continue; }
    if(hosts.has(h)){ same++; continue; }
    hosts.add(h); out.push(r['岗位ID']);
  }
  picked = new Set(out); queue();
  say('按排位选了 ' + out.length + ' 个。' + (bad ? '跳过 ' + bad + ' 个网址不能直接填的。' : '') + (same ? '跳过 ' + same + ' 个和前面同一网站的。' : ''));
}; });
$('pickNone').onclick = () => { picked.clear(); queue(); };
$('openBtn').onclick = async () => {
  if(opening) return;
  opening = true; foot(); say('正在打开窗口，每个要几秒…');
  const order = list().map(r => r['岗位ID']), ids = [...picked].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  try{
    const j = await post('/api/autofill/batch-open', {ids});
    j.opened.forEach(x => picked.delete(x));
    apply(j); queue();
    say((j.opened.length ? '打开了 ' + j.opened.length + ' 个窗口。先在各个窗口里登录、点到填写页，再点每张卡片上的“开始”。' : '') + (j.failed.length ? '\n没打开：' + j.failed.map(x => x.unit + '（' + x.message + '）').join('；') : ''), !!j.failed.length);
    scrollTo({top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
  }catch(e){ say(e.message, true); }
  finally{ opening = false; foot(); }
  poll();
};
for(const id of ['qAll', 'qDate']){ $(id).checked = ls('td-batch-' + id, false); $(id).onchange = () => { save('td-batch-' + id, $(id).checked); shown = 60; queue(); }; }
$('qq').oninput = () => { shown = 60; queue(); };
document.addEventListener('visibilitychange', () => { if(!document.hidden) poll(); });
(async () => {
  await loadJobs(); poll();
  try{
    const i = await post('/api/autofill/init', {});
    plats = i.platforms || []; cards.forEach(c => { delete c.h.ops; }); render();
    if(i.ai && ![i.ai.vision_eff, i.ai.text_eff].every(x => x && x.configured)) say('还没有填 AI 密钥：到“AI 设置”里填好才能开始。', true);
  }catch(e){}
})();
