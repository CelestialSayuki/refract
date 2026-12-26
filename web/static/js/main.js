// 入口：语言、主题、设备检测、日志轮询
import { api, settled } from './api.js';
import './about.js';
import './firmware.js';
import './cache.js';
import { $, calm, h, icon, save, saved } from './dom.js';
import { LANGS, applyStatic, lang, setLang, t } from './i18n.js';
import { pull, tick } from './log.js';
import { S, render } from './state.js';
import { loadSystems } from './systems.js';
import './options.js';
import { openVolumes } from './volumes.js';
import './work.js';

/* ---------- 语言 ---------- */
$('langs').replaceChildren(...LANGS.map(([code, short, name]) =>
  h('button', { type: 'button', lang: code, title: name, 'aria-label': name, onclick: () => { setLang(code); showChoices(); render(); } }, short)));

/* ---------- 主题：自动 → 浅色 → 深色 ---------- */
const THEMES = ['auto', 'light', 'dark'], dark = matchMedia('(prefers-color-scheme: dark)');
let theme = THEMES.includes(saved('theme')) ? saved('theme') : 'auto';
const shown = () => theme === 'auto' ? (dark.matches ? 'dark' : 'light') : theme;
function showChoices() {
  for (const b of $('langs').children) b.setAttribute('aria-pressed', b.lang === lang);
  document.documentElement.dataset.theme = shown();
  $('theme').replaceChildren(icon(theme));
  $('theme').title = `${t('theme.' + theme)} · ${t('theme.tip')}`;
  $('theme').setAttribute('aria-label', $('theme').title);
}
$('theme').addEventListener('click', () => {
  theme = THEMES[(THEMES.indexOf(theme) + 1) % 3];
  save('theme', theme);
  reveal();
});
dark.addEventListener('change', reveal);
// 新配色从主题按钮处以圆形展开；颜色没变、不要动画或浏览器不支持时直接换
function reveal() {
  if (shown() === document.documentElement.dataset.theme || calm() || !document.startViewTransition) return showChoices();
  const r = $('theme').getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
  const root = document.documentElement.style;
  root.setProperty('--x', x + 'px');
  root.setProperty('--y', y + 'px');
  root.setProperty('--r', Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y)) + 'px');
  document.startViewTransition(showChoices);
}

/* ---------- 轮询 ---------- */
async function watchDevice() {
  try {
    const d = await api('/api/device');
    $('notool').hidden = !!d.device || d.irecovery !== false;
    if (d.device !== S.device || (d.unsupported ?? '') !== S.unsupported) {
      Object.assign(S, { device: d.device, deviceName: d.name, unsupported: d.unsupported ?? '', vs: null, sys: '' });
      $('demo').hidden = !d.demo;
      if (d.device) await loadSystems();
      render();
    } else if (d.device && !S.vs) await loadSystems();
  } catch { /* 断线由日志轮询显示 */ }
  setTimeout(watchDevice, 2000);
}
async function watchLog() {
  await pull();
  setTimeout(watchLog, 500);
}

applyStatic();
showChoices();
render();
// 第一屏的内容齐了再露面，不闪半成品；最多等 0.8 秒
const show = () => document.body.classList.add('shown');
setTimeout(show, 800);
await pull();           // 先把日志重放完，知道有没有步骤在跑，再读系统
watchLog();
setInterval(tick, 500);
await Promise.all([watchDevice(), document.fonts.load('italic 500 19px "Refract Cormorant"')]);
await settled();
show();
if (location.hash === '#volumes' && S.vs) openVolumes();
