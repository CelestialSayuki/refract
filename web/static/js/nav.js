// 首页、固件、关于排成一排，切换时像镜头横移。动画全在 CSS 里；中途点返回会从当前位置折回
import { $ } from './dom.js';

const PAGES = ['', 'firmware', 'about'];
const scenes = [...document.querySelectorAll('.scene')];          // 和 PAGES 同序
const links = { '': $('homenav'), firmware: $('fwnav'), about: $('aboutnav') };
const listeners = [];

export const page = () => PAGES.includes(location.hash.slice(1)) ? location.hash.slice(1) : '';
export function onRoute(fn) { listeners.push(fn); fn(); }

// 顶栏的小圆点滑到当前页名下面
function ink() {
  const link = links[page()];
  $('navink').style.transform = `translateX(${link.offsetLeft + link.offsetWidth / 2}px)`;
}

function apply() {
  const at = PAGES.indexOf(page());
  scenes.forEach((scene, i) => {
    scene.classList.toggle('current', i === at);
    scene.classList.toggle('before', i < at);
    scene.classList.toggle('after', i > at);
    scene.inert = i !== at;                     // 镜头外的页面不接焦点和点击
  });
  for (const [name, link] of Object.entries(links)) {
    if (name === page()) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  ink();
}

addEventListener('hashchange', () => { apply(); listeners.forEach(fn => fn()); });
addEventListener('keydown', e => { if (e.key === 'Escape' && page() && !document.querySelector('dialog[open]')) location.hash = ''; });
const resized = new ResizeObserver(ink);                             // 换语言、下载百分比出现时名字宽度会变
Object.values(links).forEach(link => resized.observe(link));
apply();
requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.add('moves')));   // 刚打开时直接到位，不播动画
