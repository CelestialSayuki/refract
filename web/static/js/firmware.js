// 固件与缓存页（#firmware）上半部分：哪些系统的固件齐了、下载 / 校验 / 删除 IPSW。缓存在 cache.js
import { api } from './api.js';
import { ask } from './dialogs.js';
import { $, btn, h, icon, setText } from './dom.js';
import { memo, t } from './i18n.js';
import { onRoute, page } from './nav.js';
import { onRender, render } from './state.js';

let data = null, message = '', timer = 0, seq = 0;

const onPage = () => page() === 'firmware';
export const gb = n => (n / 1e9).toFixed(1) + ' GB';
const active = () => data?.jobs.current || data?.jobs.queue.length;
export const title = f => [f.os, f.version].filter(Boolean).join(' ') || f.name;

function stateOf(f) {
  const { current, queue } = data.jobs;
  if (current?.name === f.name) return 'active';
  if (queue.some(([, name]) => name === f.name)) return 'queued';
  if (f.size != null) return f.total && f.size !== f.total ? 'bad' : 'have';
  return f.part != null ? 'partial' : 'missing';
}

export const files = () => data?.files;
export const ipsw = name => data?.files.find(f => f.name === name);

async function load() {
  clearTimeout(timer);
  const mine = ++seq;
  let d;
  try { d = await api('/api/firmware'); } catch { /* 断线由日志轮询显示 */ }
  if (mine !== seq) return;           // 后面还有更新的请求
  if (d?.files) data = d;
  else if (d?.error) message = d.error;
  render();
  if (onPage() || active()) timer = setTimeout(load, active() ? 1000 : 4000);
}

async function act(what, body) {
  message = '';
  try {
    const r = await api('/api/firmware/' + what, body);
    if (!r.ok) message = r.reason === 'space' ? t('fw.space', { need: gb(r.need), free: gb(r.free) }) : r.reason ? t('fw.' + r.reason) : r.error;
  } catch (e) { message = e.message; }
  load();
}

async function remove(name, size, note) {
  const ok = await ask({ title: t('fw.del'), note: t(note), go: t('fw.delGo'), wipe: true,
    rows: [[t('ipsw.file'), name], [t('ipsw.size'), gb(size)]] });
  if (ok) act('delete', { name });
}

// 只取几个文件的不算依赖；一个包全是这种用法时才写出来
function usedBy(f) {
  const text = names => f.users.map(u => [u.device, names(u).filter(Boolean).join(' / ')]).filter(x => x[1]).map(x => x.join(' ')).join(' · ');
  const whole = text(u => [u.native && t('fw.native'), ...u.systems]);
  return t('fw.usedBy', { list: whole || t('fw.part', { v: text(u => u.parts) }) });
}

// 正在下、排队要下、暂停着的归“下载”一块；下面的清单只列已有的和没有的
function downloading(f) {
  const state = stateOf(f), { current, queue } = data.jobs;
  if (state === 'active') return current.kind === 'get';
  if (state === 'queued') return queue.some(([kind, name]) => kind === 'get' && name === f.name);
  return state === 'partial';
}

// 停止 = 连下了一半的一起删；已经下了不少时问一句
async function stop(f, done) {
  if (done >= 1e9 && !await ask({ title: t('fw.stop'), note: t('fw.stopNote'), go: t('fw.stop'), wipe: true,
    rows: [[t('ipsw.file'), f.name], [t('ipsw.size'), gb(done)]] })) return;
  act('cancel', { name: f.name, discard: true });
}

function jobRow(f) {
  const state = stateOf(f), { current } = data.jobs, result = data.jobs.results[f.name];
  const stopping = state === 'active' && current.cancelled;
  const acts = stopping ? [h('span', { class: 'tag' }, t('fw.stopping'))] : {
    active: () => [btn(t('fw.pause'), () => act('cancel', { name: f.name })),
      btn(t('fw.stop'), () => stop(f, data.jobs.current?.done ?? 0), { cls: 'btn risky' })],
    queued: () => [btn(t('fw.dequeue'), () => act('cancel', { name: f.name }))],
    partial: () => [btn(t('fw.resume'), () => act('get', { names: [f.name] })),
      btn(t('fw.delGo'), () => remove(f.name, f.part, 'fw.delNote'), { cls: 'btn risky' })],
  }[state]();
  return h('li', { 'data-name': f.name },
    h('div', { class: 'what' },
      h('p', { title: f.name }, h('b', null, title(f)), h('span', null, [f.version && f.model, f.build].filter(Boolean).join(' · ')))),
    h('span', { class: 'size' }, state === 'partial' ? `${gb(f.part).slice(0, -3)} / ${gb(f.total)}` : gb(f.total)),
    h('div', { class: 'acts' }, ...acts),
    state !== 'active' && h('p', { class: 'status-line' },
      h('span', null, t(state === 'queued' ? 'fw.st.queued' : 'fw.paused')),
      state === 'partial' && result?.error && h('span', { class: 'err' }, result.error)),
    state === 'active' && h('div', { class: 'prog' }, h('i'), h('span')));
}

function fileRow(f) {
  const state = stateOf(f), result = data.jobs.results[f.name];
  const link = (key, onclick) => btn(t(key), onclick, { cls: 'link' });
  const cancel = () => link('cancel', () => act('cancel', { name: f.name }));     // 这里的排队和进行中只有校验
  const del = () => link('fw.delGo', () => remove(f.name, f.size, f.total ? 'fw.delNote' : 'fw.delNoSource'));

  const status = [];
  if (state === 'bad') status.push(['warn', t('fw.st.bad')]);
  if (state === 'queued') status.push(['', t('fw.st.queued')]);
  if (result && state !== 'active' && state !== 'queued') {
    if (result.error) status.push(['err', result.error]);
    else if (result.kind === 'verify') status.push(['ok', t('fw.st.verified')]);
  }

  const acts = {
    have: [f.total && link('fw.verify', () => act('verify', { name: f.name })), del()],
    bad: [del()],
    missing: [f.total ? btn(t('fw.get'), () => act('get', { names: [f.name] })) : h('span', { class: 'tag' }, t('fw.manual'))],
    queued: [cancel()],
    active: [cancel()],
  }[state];

  return h('li', { 'data-name': f.name, class: state === 'missing' && 'absent' },
    h('div', { class: 'what' },
      h('p', { title: f.name }, h('b', null, title(f)), h('span', null, [f.version && f.model, f.build].filter(Boolean).join(' · '))),
      f.users.length > 0 && h('small', null, usedBy(f))),
    h('span', { class: 'size' }, gb(f.size ?? f.total ?? 0)),
    h('div', { class: 'acts' }, ...acts.filter(Boolean)),
    status.length > 0 && h('p', { class: 'status-line' }, ...status.map(([cls, text]) => h('span', { class: cls }, text))),
    state === 'active' && h('div', { class: 'prog' }, h('i'), h('span')));
}

function readiness(byName) {
  return data.systems.flatMap(dev => [h('dt', null, dev.device), h('dd', null, ...dev.systems.map(s => {
    const missing = s.need.map(n => byName.get(n)).filter(f => stateOf(f) !== 'have');
    const cls = 'ready' + (s.experimental ? ' untested' : ''), hint = s.experimental ? t('about.untested') : null;
    if (!missing.length) return h('span', { class: cls + ' full', title: hint }, icon('check'), s.label);
    if (missing.every(f => ['active', 'queued'].includes(stateOf(f))))
      return h('span', { class: cls, title: hint }, s.label, h('small', null, t('fw.coming')));
    const can = missing.filter(f => f.total && ['missing', 'partial'].includes(stateOf(f)));
    const names = missing.map(f => f.name).join('\n');
    if (!can.length) return h('span', { class: cls, title: names }, s.label, h('small', null, t('fw.missManual', { n: missing.length })));
    return h('button', { type: 'button', class: cls, title: names, onclick: () => act('get', { names: can.map(f => f.name) }) },
      s.label, h('small', null, t('fw.miss', { n: missing.length, gb: gb(can.reduce((sum, f) => sum + f.total - (f.part ?? 0), 0)) })));
  }))]);
}

const draw = memo(() => {
  const byName = new Map(data.files.map(f => [f.name, f]));
  $('fwready').replaceChildren(...readiness(byName));

  const order = [data.jobs.current?.name, ...data.jobs.queue.map(([, name]) => name)];
  const rank = f => order.includes(f.name) ? order.indexOf(f.name) : order.length;      // 当前、排队顺序、暂停的
  const jobs = data.files.filter(downloading).sort((a, b) => rank(a) - rank(b));
  $('fwjobsbox').hidden = !jobs.length;
  $('fwstopall').hidden = jobs.filter(f => stateOf(f) !== 'partial').length < 2;
  $('fwjobs').replaceChildren(...jobs.map(jobRow));

  const groups = [['iPad', f => f.family === 'iPad'], ['iPhone', f => f.family === 'iPhone'], [t('fw.other'), f => f.family === 'other']];
  const listed = data.files.filter(f => !downloading(f)), rows = files => h('ul', { class: 'fwlist' }, ...files.map(fileRow));
  const used = listed.filter(f => f.users.length), unused = listed.filter(f => !f.users.length);
  $('list-used').replaceChildren(...groups.map(([name, is]) => [name, used.filter(is)]).filter(([, files]) => files.length)
    .flatMap(([name, files]) => [h('h4', null, name), rows(files)]));
  $('list-unused').replaceChildren(rows(unused));
  $('fold-unused').hidden = !unused.length;
});

// 进度每秒变，只改这几处，不整页重画（否则焦点和悬停会丢）
function paint() {
  const job = data.jobs.current;
  const pct = job?.total ? Math.min(100, Math.floor(job.done * 100 / job.total)) : 0;
  setText('fwpct', job ? pct + '%' : '');
  const box = job && document.querySelector(`#fwpage li[data-name="${CSS.escape(job.name)}"] .prog`);
  if (!box) return;
  box.firstChild.style.setProperty('--p', pct + '%');
  box.lastChild.textContent = job.note || `${t(job.kind === 'get' ? 'fw.st.getting' : 'fw.st.verifying')} ${pct}%`
    + (job.total ? ` · ${gb(job.done).slice(0, -3)} / ${gb(job.total)}` : '');
}

onRender(() => {
  if (!data) return;
  setText('fwsum', t('fw.sum', { free: gb(data.free) }));
  setText('fwdir', t('fw.dir', { dir: data.dir }));
  setText('fwmsg', message);
  const job = data.jobs.current;
  draw(data.files.map(f => f.name === job?.name ? { ...f, size: null, part: null } : f), data.systems,
    job && [job.kind, job.name, job.cancelled], data.jobs.queue, data.jobs.results);
  paint();
});

$('fwstopall').addEventListener('click', () => act('cancel', { all: true }));
onRoute(() => { message = ''; if (onPage()) load(); });
if (!onPage()) load();        // 刷新页面后，正在下的进度照样显示在顶栏
