// 控制台：每半秒按行号拉一次新日志，着色、折叠进度条、限制显示行数
import { api } from './api.js';
import { ask } from './dialogs.js';
import { $, btn, h, save, saved, setText } from './dom.js';
import { Epitaxy } from './epitaxy.js';
import { t } from './i18n.js';
import { activeName, canRun, endCode, isRunLine, progress, run, stop, track } from './run.js';
import { QUERIES, info, label } from './stages.js';
import { S, onRender, render } from './state.js';
import { loadSystems } from './systems.js';

const box = $('log'), MAX = 5000;
const ANSI = /\x1b\[[0-9;]*[A-Za-z]/g;
const TAG = /^(\s*)(\[\*\]|\[!\]|\[>\]|\[ERROR\]|\[\d+\/\d+\])/;
const TAG_CLASS = { '[!]': 'warn', '[ERROR]': 'err' };
const BAR = /^\[%\] (\d+)\/(\d+) (\S*)(?: ([\d.]+) MiB\/s)?\|(.*)$/;                   // core/log.py 的进度行：同一说明原地更新
const ASCII_BAR = /^\s*(\[[=#>\s-]*\]\s*[\d.]+%|[\d.]+%\s*\[[=#>\s-]*\])\s*$/;         // 外部工具画的进度条：连续的只占一行

let off = 0, tail = '', tailEl = null, count = 0, dropped = 0, gap = null, follow = true;
const cards = new Map();           // 正在跑的 Epitaxy：{编号: 卡片}
let bar = null, asciiBar = null, flashTimer, inflight = null;

function drawBar(el, m) {
  const [, done, total, unit, speed, name] = m, pct = Math.min(100, Math.floor(done * 100 / (total || 1)));
  const left = speed > 0 && Math.round((total - done) / speed), big = unit === 'MiB' && total >= 1024, size = n => big ? (n / 1024).toFixed(2) : n;
  const more = [`${size(done)} / ${size(total)} ${big ? 'GiB' : unit}`, speed && `${speed} MiB/s`, left > 0 && t('log.left', { t: `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}` })];
  Object.assign(el, { className: 'bar', name, pct, redraw: () => drawBar(el, m) });
  el.replaceChildren(h('i', { style: `--p:${pct}%` }), h('b', null, `${String(pct).padStart(3)}%`), h('em', null, name), h('span', null, more.filter(Boolean).join('   ')));
}

// 警告盖在进行中的进度条上闪一下，下次更新或 1.5 秒后还原
function flash(el, text) {
  clearTimeout(flashTimer);
  el.classList.add('warn');
  el.replaceChildren(h('em', null, text.trim()));
  flashTimer = setTimeout(el.redraw, 1500);
}

function lineEl(text) {
  if (text[0] === '\x01') {                      // 串口行：\x01<epoch>\x01<文本>
    const [, stamp, ...rest] = text.split('\x01'), d = new Date(stamp * 1000);
    return h('div', null, h('time', null, d.toLocaleTimeString('en-GB') + '.' + String(d.getMilliseconds()).padStart(3, '0')), rest.join(''));
  }
  if (text.startsWith('$ ')) return h('div', { class: isRunLine(text) ? 'cmd run' : 'cmd' }, text);
  const m = text.match(TAG);
  if (!m) return h('div', null, text);
  const code = endCode(text);
  return h('div', { class: code ? (code === '0' ? 'end' : 'end err') : TAG_CLASS[m[2]] }, m[1], h('b', null, m[2]), text.slice(m[0].length));
}

function ingest(text, replaying) {
  const parts = (tail + text.replace(ANSI, '')).split('\n');       // 一次可能带半行，拼上次的尾巴再切
  tail = parts.pop();
  if (tailEl) { tailEl.remove(); tailEl = null; count--; }
  const frag = document.createDocumentFragment();
  const push = el => { frag.append(el); count++; return el; };
  parts.forEach((line, i) => {
    if (line[0] === '\x03') {                      // \x03<编号>\t<内容>：引擎的输出，交给动画
      const [id, ...rest] = line.slice(1).split('\t');
      if (!cards.has(id)) { cards.set(id, new Epitaxy(grown)); push(cards.get(id).el); }
      return cards.get(id).feed(rest.join('\t'), replaying);
    }
    track(line, replaying);
    if (endCode(line)) { cards.forEach(c => c.end()); cards.clear(); }
    if (!line && (!count || isRunLine(parts[i + 1] || ''))) return;
    const m = line.match(BAR);
    if (m) {
      clearTimeout(flashTimer);
      if (bar?.name !== m[5] || !bar.parentNode) bar = push(h('div'));
      asciiBar = null;
      return drawBar(bar, m);
    }
    if (bar?.parentNode && bar.pct < 100 && /^\s*\[!\]/.test(line)) return flash(bar, line);
    if (line.trim()) bar = null;
    const el = lineEl(line);
    if (!ASCII_BAR.test(line)) { asciiBar = null; push(el); }
    else if (asciiBar?.parentNode) { asciiBar.replaceWith(el); asciiBar = el; }
    else asciiBar = push(el);
  });
  if (tail) tailEl = push(lineEl(tail));
  box.append(frag);
  cards.forEach(c => { if (c.live) box.append(c.el); });       // 还在跑的留在最下面，同时进行的别的输出排在它前面
  if (tailEl) box.append(tailEl);
  trim();
  if (follow) box.scrollTop = box.scrollHeight;
}

// 卡片展开、收起时跟着滚到底
function grown() {
  if (follow) box.scrollTop = box.scrollHeight;
}

function trim() {
  if (count <= MAX) return;
  gap?.remove();
  for (; count > MAX; count--, dropped++) box.firstChild.remove();
  box.prepend(gap ??= h('div', { class: 'gap' }));
}

function clear() {
  box.replaceChildren();
  cards.clear();
  tailEl = bar = asciiBar = gap = null;
  count = dropped = 0;
  follow = true;
  render();
}

// 子进程在等回答（缺 IPSW 要不要下）：弹窗问。问题没了（阶段停了）就收起弹窗，不代答
let asking = 0;
async function question(q) {
  const dlg = $('ask');
  if (!q) return asking && dlg.close('gone');
  if (asking === q.id || dlg.open) return;
  const [, name, size] = q.fields, id = asking = q.id;
  const yes = await ask({ title: t('ipsw.title'), note: t('ipsw.note'), rows: [[t('ipsw.file'), name], [t('ipsw.size'), size]], go: t('ipsw.go') });
  const gone = dlg.returnValue === 'gone';
  asking = 0;
  if (!gone) await api('/api/answer', { id, yes: !!yes });
}

export function pull() {
  return inflight ??= (async () => {
    try {
      const d = await api('/api/log?off=' + off);
      if (d.off < off) return location.reload();       // 服务重启过，从头来
      const replaying = !off;
      S.online = true;
      if (d.lines.length) ingest(d.lines.join(''), replaying);
      off = d.off;
      question(d.ask).catch(() => {});
      if (S.active && d.started) S.startedAt = d.started * 1000;
      if (S.vs && d.session_identified !== S.vs.session_identified) await loadSystems();
    } catch { S.online = false; }
    inflight = null;
    render();
  })();
}

/* ---------- 状态条 ---------- */
function status() {
  if (!S.online) return ['off', t('pill.off')];
  if (S.active) return ['run', t('pill.run', { stage: activeName() })];
  if (S.pending) return ['run', t('pill.starting')];
  if (!S.last) return ['idle', t('pill.idle')];
  const { kind, code, stage } = S.last;
  const word = t('pill.' + kind);
  return [kind, kind === 'ok' ? `${word} · ${label(stage)}` : t('pill.end', { status: word, stage: label(stage), code })];
}

export function tick() {
  if (!S.active) return setText('clock', '');
  const s = Math.max(0, Math.floor((Date.now() - S.startedAt) / 1000)), two = n => String(n).padStart(2, '0');
  setText('clock', (s >= 3600 ? Math.floor(s / 3600) + ':' : '') + two(Math.floor(s / 60) % 60) + ':' + two(s % 60));
}

onRender(() => {
  const [kind, text] = status();
  $('status').dataset.s = kind;
  $('track').style.setProperty('--p', S.active ? progress() : 0);
  setText('statustext', text);
  $('stop').hidden = !S.active;
  $('stop').disabled = S.stopping || !S.online;
  setText('stop', t(S.stopping ? 'stopping' : 'stop'));
  tick();
  $('jump').hidden = follow;
  if (gap) gap.textContent = t('log.gap', { n: dropped });
  document.title = (S.active ? activeName() + ' — ' : '') + 'Refract';
  if ($('queries').dataset.lang !== document.documentElement.lang) {
    $('queries').dataset.lang = document.documentElement.lang;
    $('queries').replaceChildren(...QUERIES.map(id => btn(label(id), () => run(id), { cls: 'link', title: info(id, 'note') })));
  }
  QUERIES.forEach((id, i) => { $('queries').children[i].disabled = !canRun(id); });
});

$('stop').addEventListener('click', stop);
$('logclear').addEventListener('click', clear);
$('jump').addEventListener('click', () => { follow = true; box.scrollTop = box.scrollHeight; render(); });
box.addEventListener('scroll', () => {
  follow = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
  $('jump').hidden = follow;
});
const stamps = on => box.classList.toggle('stamps', on);
$('logts').checked = saved('logts') === '1';
stamps($('logts').checked);
$('logts').addEventListener('change', e => { save('logts', e.target.checked ? '1' : '0'); stamps(e.target.checked); });
$('logcopy').addEventListener('click', async () => {
  const text = [...box.children].map(e => e.textContent).join('\n');
  const word = await navigator.clipboard.writeText(text).then(() => 'copied', () => 'copyFail');
  setText('logcopy', t(word));
  setTimeout(() => setText('logcopy', t('copy')), 1200);
});
