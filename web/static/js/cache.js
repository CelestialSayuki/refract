// 固件与缓存页：占用饼图，哪些缓存必须留、哪些可以清理。只在打开页面和删除后清点一次
import { api } from './api.js';
import { ask } from './dialogs.js';
import { $, btn, calm, h, save, saved, setText } from './dom.js';
import { files, gb, ipsw, title } from './firmware.js';
import { memo, t } from './i18n.js';
import { onRoute, page } from './nav.js';
import { onRender, render } from './state.js';

let items = JSON.parse(saved('cache') || 'null'), message = '';      // 上次清点的结果先顶上
const size = n => n >= 1e8 ? gb(n) : n >= 1e6 ? Math.round(n / 1e6) + ' MB' : Math.ceil(n / 1e3) + ' KB';

async function load() {
  try {
    const d = await api('/api/cache');
    if (d.items) save('cache', JSON.stringify(items = d.items));
    else message = d.error ?? '';
  } catch { /* 断线由日志轮询显示 */ }
  render();
}

const nameOf = c => c.kind === 'other' ? c.path : c.kind === 'image' ? t('ca.image', { v: ipsw(c.from) ? title(ipsw(c.from)) : c.name })
  : t('ca.' + c.kind, { v: c.name });
const noteOf = c => c.kind === 'image' && !c.from ? t('ca.image.lost') : t(`ca.${c.kind}.note`);

async function remove(c) {
  if (!await ask({ title: t('ca.del', { v: nameOf(c) }), note: noteOf(c), go: t('fw.delGo'), wipe: true,
    rows: [[t('ipsw.file'), c.path], [t('ipsw.size'), size(c.size)]] })) return;
  message = '';
  try {
    const r = await api('/api/cache/delete', { id: c.id });
    if (!r.ok) message = r.reason ? t('fw.' + r.reason) : r.error;
  } catch (e) { message = e.message; }
  load();
}

const total = list => list.reduce((sum, c) => sum + c.size, 0);
const drawLists = memo(() => {
  for (const group of ['clean', 'keep', 'other']) {
    const mine = items.filter(c => c.group === group);
    $('fold-' + group).hidden = !mine.length;
    $('list-' + group).replaceChildren(h('ul', { class: 'fwlist' }, ...mine.map(c => h('li', null,
      h('div', { class: 'what' }, h('p', { title: c.path }, h('b', null, nameOf(c)), c.kind === 'image' && ipsw(c.from) && h('span', null, ipsw(c.from).model)),
        h('small', null, noteOf(c))),
      h('span', { class: 'size' }, size(c.size)),
      h('div', { class: 'acts' }, group !== 'keep' && btn(t('fw.delGo'), () => remove(c), { cls: 'link' }))))));
  }
});

/* ---------- 最上面的饼图：占用按下面的折叠块分，点一块就展开它 ---------- */
const PARTS = [['used', 'fw.used'], ['unused', 'fw.unused'], ['clean', 'ca.clean'], ['keep', 'ca.keep'], ['other', 'ca.other']];
const R = 66, ROUND = 2 * Math.PI * R;

function reveal(id) {
  const fold = $('fold-' + id), wait = fold.open || calm() ? 0 : 360;      // 等展开动画走完，页面够长了才滚得到位
  fold.open = true;
  setTimeout(() => fold.scrollIntoView({ block: 'start', behavior: calm() ? 'auto' : 'smooth' }), wait);
}
const point = id => { for (const e of document.querySelectorAll('#usage [data-part]')) e.classList.toggle('dim', !!id && e.dataset.part !== id); };
const over = id => ({ onpointerenter: () => point(id), onpointerleave: () => point(''), onclick: () => reveal(id) });

const drawPie = memo(parts => {
  const all = parts.reduce((sum, [, , n]) => sum + n, 0), gap = parts.length > 1 ? 2 : 0;
  let at = 0;
  const arcs = parts.map(([id, key, n]) => {
    const len = n / all * ROUND, arc = svg('circle', { class: 'arc', 'data-part': id, r: R, cx: 80, cy: 80,
      'stroke-dasharray': `${Math.max(len - gap, 1)} ${ROUND}`, 'stroke-dashoffset': -at }, over(id));
    arc.append(svg('title', {}));
    arc.firstChild.textContent = `${t(key)} · ${size(n)} · ${share(n / all)}`;
    at += len;
    return arc;
  });
  const ring = svg('svg', { viewBox: '0 0 160 160', 'aria-hidden': 'true' });
  ring.append(...arcs);
  $('pie').replaceChildren(ring, h('p', null, h('b', null, size(all)), h('small', null, t('fw.usage'))));
  $('pielegend').replaceChildren(...parts.map(([id, key, n]) => h('li', null, h('button', { type: 'button', 'data-part': id, ...over(id),
    onfocus: () => point(id), onblur: () => point('') }, h('i'), h('span', null, t(key)), h('b', null, size(n)), h('small', null, share(n / all))))));
});
const share = x => x < .01 ? '<1%' : Math.round(x * 100) + '%';
function svg(tag, attrs, on = {}) {
  const e = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  for (const [k, fn] of Object.entries(on)) e.addEventListener(k.slice(2), fn);
  return e;
}

onRender(() => {
  if (!items || !files() || page() !== 'firmware') return;
  const mine = files().map(f => ({ size: f.size ?? f.part ?? 0, used: f.users.length > 0 }));
  const bytes = { used: total(mine.filter(f => f.used)), unused: total(mine.filter(f => !f.used)) };
  for (const c of items) bytes[c.group] = (bytes[c.group] ?? 0) + c.size;
  const parts = PARTS.map(([id, key]) => [id, key, bytes[id] ?? 0]);
  for (const [id, , n] of parts) setText('sum-' + id, size(n));
  $('usage').hidden = !parts.some(([, , n]) => n);
  drawPie(parts.filter(([, , n]) => n).map(([id, key, n]) => [id, key, Math.round(n / 1e6) * 1e6 || 1e6]));      // 下载时每秒在变，取整免得一直重画
  drawLists(items, items.map(c => c.from && !!ipsw(c.from)));
  setText('camsg', message);
});
onRoute(() => { message = ''; if (page() === 'firmware') load(); });
