// 关于页（#about）：当前版本、支持的设备、本机环境
import { api } from './api.js';
import { $, h, join, setText } from './dom.js';
import { memo, t } from './i18n.js';
import { onRoute, page } from './nav.js';
import { onRender, render } from './state.js';

const SITE = 'https://celestialsayuki.com/refract/', AUTHOR = 'CelestialSayuki';
const SOCIAL = [['GitHub', 'https://github.com/CelestialSayuki'], ['X', 'https://x.com/CelestialSayuki'],
  ['Telegram', 'https://t.me/CelestialSayuki'], ['Bilibili', 'https://space.bilibili.com/514518697']];

let data = null;

const a = (text, href) => h('a', { class: 'link', href, target: '_blank', rel: 'noopener noreferrer' }, text);

async function load() {
  try {
    const d = await api('/api/about');
    if (d.devices) data = d;
  } catch { return; /* 断线由日志轮询显示 */ }
  render();
}

// 一台设备一条线：按大版本对齐，从原机版本连到能装的系统；macOS 单独一列
const major = v => parseInt(v);
const ver = (label, cls, title) => h('span', { class: ['ver', cls].filter(Boolean).join(' '), title }, label);

function line(dev, from, to) {
  const at = v => major(v) - from + 2, ios = dev.systems.filter(s => !s.label.startsWith('macOS')), mac = dev.systems.filter(s => s.label.startsWith('macOS'));
  const cell = (col, ...kids) => h('div', { class: 'cell', style: 'grid-column:' + col }, ...kids);
  const mark = s => ver(s.label.replace('macOS ', ''), s.experimental && 'untested', s.experimental && t('about.untested'));
  const last = Math.max(...ios.map(s => at(s.label)), at(dev.native));
  return h('div', { class: 'dev' },
    h('p', null, h('b', null, dev.name), h('small', null, dev.code)),
    last > at(dev.native) && h('i', { class: 'rail', style: `grid-column:${at(dev.native)}/${last + 1};--span:${last + 1 - at(dev.native)}` }),
    cell(at(dev.native), ver(dev.native, 'native', t('about.stock'))),
    ...ios.map(s => cell(at(s.label), mark(s))),
    mac.length > 0 && cell(to - from + 3, ...mac.map(mark)));
}

const draw = memo(d => {
  const v = d.version;
  $('aboutcommit').replaceChildren(h('b', null, 'Refract ' + d.release), ...v
    ? [v.link ? a(v.hash, v.link) : h('code', null, v.hash), h('span', null, join(v.date, v.branch, v.dirty && t('about.dirty', { n: v.dirty }),
      v.ahead && t('about.ahead', { n: v.ahead }), v.behind && t('about.behind', { n: v.behind }))),
      h('button', { type: 'button', class: 'link', id: 'aboutcopy', onclick: copy }, t('about.copy'))]
    : [t('about.nogit')]);
  $('aboutcommit').title = v?.subject ?? '';

  const all = d.devices.flatMap(dev => [dev.native, ...dev.systems.map(s => s.label)]).filter(x => !x.startsWith('macOS')).map(major);
  const from = Math.min(...all), to = Math.max(...all), columns = [...Array(to - from + 1).keys()].map(n => from + n);
  $('aboutdevs').style.setProperty('--cols', columns.length + 1);
  $('aboutdevs').replaceChildren(h('div', { class: 'dev axis', 'aria-hidden': 'true' }, h('p'), ...columns.map(n => h('span', null, n)), h('span', { class: 'mac' }, 'macOS')),
    ...d.devices.map(dev => line(dev, from, to)));

  $('aboutlinks').replaceChildren(a('GitHub', d.links.github), a(t('about.site'), SITE), a(t('about.docs'), d.links.docs),
    a(t('about.issues'), d.links.issues), a(t('about.donate'), d.links.github + '/blob/master/DONATE.md'));
  const others = d.contributors.filter(n => n !== AUTHOR && n !== 'builder');
  $('aboutauthor').replaceChildren(h('span', null, t('about.author')), h('b', null, AUTHOR), ...SOCIAL.map(([name, href]) => a(name, href)));
  setText('aboutcontrib', others.length ? t('about.contrib', { names: others.join(', ') }) : '');
  setText('abouthost', join('GPL-3.0', d.host.os, 'Python ' + d.host.python));
});

async function copy() {
  const v = data.version, host = data.host;
  const text = `Refract ${data.release} ${v.hash} (${join(v.branch, v.date)})${v.dirty ? `, ${v.dirty} uncommitted` : ''}\n${host.os} · Python ${host.python}`;
  const word = await navigator.clipboard.writeText(text).then(() => 'copied', () => 'copyFail');
  setText('aboutcopy', t(word));
  setTimeout(() => setText('aboutcopy', t('about.copy')), 1200);
}

// 打开界面时先取一次，翻过来就有内容；每次进这页再取（版本、本地改动会变）
onRoute(() => { if (!data || page() === 'about') load(); });

onRender(() => { if (data) draw(data); });
