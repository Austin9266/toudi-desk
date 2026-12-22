// 我的简历：一份主简历 + 可选的平台专用版 + 填写规矩。简历内容不放进浏览器存储。
'use strict';
const $ = id => document.getElementById(id), esc = TD.esc, post = TD.post;
let L = null, cur = '', saved = '', savedRules = '', busy = false;

function status(s, error = false){ $('status').textContent = s; $('status').className = error ? 'error' : ''; }
async function work(fn){
  if(busy) return;
  busy = true; document.querySelectorAll('main button').forEach(b => { b.disabled = true; });
  try{ await fn(); }catch(e){ status(e.message, true); }
  finally{ busy = false; document.querySelectorAll('main button').forEach(b => { b.disabled = false; }); }
}
const dirty = () => $('text').value !== saved;
function info(){ $('count').textContent = $('text').value.trim().length + ' 字' + (dirty() ? '，还没保存' : ''); }
function setText(t){ $('text').value = t; hideMask(); info(); }
function hideMask(){ $('mask').hidden = true; $('two').classList.remove('on'); $('showMask').textContent = '看脱敏后的样子'; }
function drawTabs(){
  $('tabs').innerHTML = L.resumes.map(r => '<button type="button" data-p="' + esc(r.platform) + '" class="' + (r.platform === cur ? 'on' : '') + '" aria-pressed="' + (r.platform === cur) + '">' + esc(r.platform) + (r.platform === L.main ? '' : '版') + (r.exists ? '<small>' + r.chars + ' 字</small>' : r.platform === L.main ? '<small>还没填</small>' : '') + '</button>').join('');
  $('platNote').hidden = cur === L.main;
}
async function open(p){
  const j = await post('/api/resume/get', {platform: p});
  cur = p; saved = j.text || ''; $('miss').hidden = true;
  setText(saved); drawTabs();
}
const okToReplace = what => !$('text').value.trim() || confirm(what);

$('tabs').onclick = e => {
  const b = e.target.closest('[data-p]'); if(!b || b.dataset.p === cur) return;
  if(dirty() && !confirm('现在这份还没保存，切换后改动会丢。继续？')) return;
  work(() => open(b.dataset.p));
};
$('text').oninput = () => { hideMask(); info(); };
$('tpl').onclick = () => { if(okToReplace('用空白模板替换编辑框里的内容？没保存的会丢。')){ setText(L.template); status('照着填，没有的项目留空或删掉。多段经历就复制一段，把编号改成 2、3。'); } };
$('save').onclick = () => work(async () => {
  await post('/api/resume/save', {platform: cur, text: $('text').value});
  saved = $('text').value; L = await post('/api/resume/list'); drawTabs(); info();
  status((cur === L.main ? '主简历' : cur + '版简历') + '已保存。');
});
async function importFile(f){
  if(!f) return;
  if(!okToReplace('用这个文件的内容替换编辑框里的内容？没保存的会丢。')) return;
  await work(async () => {
    const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(Error('文件读不出来。')); r.readAsDataURL(f); });
    setText((await post('/api/resume/extract', {filename: f.name, data})).text);
    status('已读出文字，还没保存。可以点“让 AI 整理成固定格式”，或者自己改好再保存。');
  });
}
$('drop').onclick = () => $('file').click();
$('drop').onkeydown = e => { if(e.key === 'Enter' || e.key === ' '){ e.preventDefault(); $('file').click(); } };
$('file').onchange = e => { importFile(e.target.files[0]); $('file').value = ''; };
$('drop').ondragover = e => { e.preventDefault(); $('drop').classList.add('over'); };
$('drop').ondragleave = () => $('drop').classList.remove('over');
$('drop').ondrop = e => { e.preventDefault(); $('drop').classList.remove('over'); importFile(e.dataTransfer.files[0]); };
$('org').onclick = () => work(async () => {
  const j = await post('/api/resume/organize', {text: $('text').value});
  setText(j.text);
  $('miss').hidden = !j.missing.length;
  $('miss').innerHTML = j.missing.length ? '<b>整理后少了这些内容，请自己补上：</b><ul>' + j.missing.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul>' : '';
  status('整理好了，还没保存。请对照原简历核对一遍，特别是日期和数字。' + (j.masked ? '发给 AI 之前遮住了 ' + j.masked + ' 处敏感信息，现在已经换回来。' : ''));
});
$('showMask').onclick = () => {
  if(!$('mask').hidden) return hideMask();
  work(async () => {
    const j = await post('/api/resume/masked', {text: $('text').value});
    $('mask').innerHTML = esc(j.text).replace(/\{\{[^{}]{1,40}\}\}/g, '<mark>$&</mark>');
    $('mask').hidden = false; $('two').classList.add('on'); $('showMask').textContent = '收起脱敏效果';
    status('右边是打开脱敏时 AI 能看到的内容，遮住了 ' + j.count + ' 处。没有遮住的敏感内容，请从简历里删掉或改写。');
  });
};
$('rules').oninput = () => { $('rulesMsg').textContent = $('rules').value.length + ' / ' + L.rules_limit + ' 字，还没保存'; };
$('rulesEx').onclick = () => { $('rules').value = ($('rules').value.trim() ? $('rules').value.trim() + '\n' : '') + L.rules_example; $('rules').oninput(); };
$('rulesSave').onclick = () => work(async () => { await post('/api/resume/rules', {text: $('rules').value}); savedRules = $('rules').value; $('rulesMsg').textContent = '已保存'; status('填写规矩已保存，下次开始填写时生效。'); });
window.addEventListener('beforeunload', e => { if(L && (dirty() || $('rules').value !== savedRules)){ e.preventDefault(); e.returnValue = ''; } });

(async function init(){
  try{
    TD.privacy.card($('privCard'));
    L = await post('/api/resume/list');
    savedRules = $('rules').value = L.rules || ''; $('rules').placeholder = L.rules_example;
    await open(L.main);
    status(saved ? '已读取主简历。' : '还没有主简历。拖入现有的简历文件最快，也可以用空白模板填写。');
  }catch(e){ status(e.message, true); }
})();
