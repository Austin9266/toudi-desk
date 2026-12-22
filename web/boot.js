// 每个页面最先执行：决定白天 / 黑夜外观，避免打开时闪一下。真正的界面在 theme.css 和 nav.js。
(function(){
  'use strict';
  var root = document.documentElement, mode = 'auto';
  try{ mode = localStorage.getItem('td-theme-mode') || 'auto'; }catch(e){}
  if(mode !== 'light' && mode !== 'dark') mode = 'auto';
  var mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  function apply(){ root.classList.toggle('td-dark', mode === 'dark' || (mode === 'auto' && !!mq && mq.matches)); }
  apply();
  if(mq && mq.addEventListener) mq.addEventListener('change', apply);
  if(location.pathname !== '/') root.classList.add('td-tool');   // 岗位库有自己的版式，其余页面共用一套卡片样式
  var ic = document.createElement('link'); ic.rel = 'icon';
  ic.href = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#1f62ff"/><path fill="#fff" transform="translate(5 5) scale(.92)" d="M2.6 11.2 20.4 3.4c.8-.3 1.5.4 1.2 1.2l-7.8 17.8c-.4.8-1.5.7-1.8-.1L9.8 15l-7.3-2.1c-.8-.3-.8-1.4.1-1.7z"/></svg>');
  document.head.appendChild(ic);
  window.TD_THEME = {
    get: function(){ return mode; },
    set: function(m){ mode = m; try{ localStorage.setItem('td-theme-mode', m); }catch(e){} apply(); }
  };
})();
