// 系统与分区：识别、启动、重建、改名、删除、认领、格式化、donor 快照
import { ask } from './dialogs.js';
import { gb } from './firmware.js';
import { $, btn, h, join, setText } from './dom.js';
import { lang, t } from './i18n.js';
import { deviceAction } from './run.js';
import { S, isBusy, onRender, render } from './state.js';
import * as sys from './systems.js';

const dlg = $('volumes'), v = (key, vars) => t('vol.' + key, vars);
export function openVolumes() {
  setText('vmsg', '');
  dlg.showModal();
  render();
  sys.loadSystems();
}
$('openvol').addEventListener('click', openVolumes);
dlg.addEventListener('close', () => { if (location.hash === '#volumes') history.replaceState(null, '', '/'); });
$('vconsole').addEventListener('click', () => { dlg.close(); $('console').scrollIntoView({ block: 'nearest' }); });

// 输出进控制台；这里只说开始了没有
async function act(body, confirm) {
  if (isBusy()) return setText('vmsg', v('busy'));
  setText('vmsg', '');
  const started = await deviceAction(body, confirm);
  setText('vmsg', started ? v('running') : $('noticetext').textContent);
}
const action = (name, body, { note, wipe, target = '', ...more } = {}) =>
  btn(v(name), () => act({ action: name, ...body }, note && { title: join(v(name), target), note, wipe }), more);

async function rename(id, r) {
  const name = (await ask({ title: v('rename'), go: v('rename'), input: { label: v('renamePrompt', { id }), value: r.names.system } }))?.trim();
  if (name && name !== r.names.system) act({ action: 'rename', id, name });
}

const row = (name, id, metas, buttons) => h('li', null,
  h('div', null, h('b', null, name, h('code', null, id)), ...metas), h('div', { class: 'btns' }, buttons));

function systemRow(id) {
  const r = S.vs.systems[id], c = r.config;
  const barred = S.vs.versions[r.version].experimental && !S.opt.exp;      // 选项里没允许实验性系统
  const mismatch = r.pair.status && r.pair.status !== 'ok' && r.pair.note;
  const boot = r.installed && v(!r.boot ? 'bootNone' : r.boot.stale ? 'bootStale' : 'bootBuilt');
  const good = r.installed && r.boot && !r.boot.stale && !mismatch;
  return row(r.names.system, id, [
    h('p', { class: 'meta' }, join(sys.slicesOf(r), c.data_protection, c.jailbreak_mode, r.feature_count + ' features', c.bootargs && 'boot-args', r.config_unknown && v('configUnknown'))),
    h('p', { class: 'meta ' + (good ? 'ok' : r.installed ? 'warn' : '') }, join(v(r.install_status), r.adopted && v('adopted'), boot, mismatch)),
  ], [
    btn(v('select'), () => { dlg.close(); sys.selectSystem(id); }, { disabled: S.sys === id }),
    action('boot', { id }, { note: v('confirmBoot'), target: id, disabled: !r.bootable || barred }),
    action('rebuild', { id }, { disabled: !r.bootable || barred }),
    btn(v('rename'), () => rename(id, r), { disabled: !!r.adopted }),
    action('delete', { id }, { note: v('confirmDelete', { id, sys: r.system, data: r.data }), target: id, wipe: true, cls: 'btn risky' }),
  ]);
}

// 原机系统没有记录，只能启动
const nativeRow = n => row(n.name, t('boot.native'), [h('p', { class: 'meta' }, n.slices)],
  n.bootable && action('boot', { id: n.id }, { note: v('confirmBoot'), target: n.name }));

// 设备上有、但没有记录的系统卷：可以认领
function orphanRows() {
  const { identified: on, reserved, versions, systems, native } = S.vs;
  const owned = new Set(Object.values(systems).flatMap(r => [r.system, r.data]));
  const loose = Object.keys(on).map(Number).filter(n => !owned.has(n) && (n > 2 ? !reserved.includes(n) : n === 1 && !native));
  const isSystem = n => on[n].kind === 'System';
  const datas = loose.filter(n => !isSystem(n));
  return loose.filter(n => isSystem(n) && versions[on[n].version]).map(n => {
    const { version, name = '' } = on[n], info = versions[version];
    const mate = datas.find(m => [name.replace(/^System/, 'Data'), name + ' - Data'].includes(on[m].name)) ?? datas.find(m => m === n + 1) ?? datas[0];
    const pick = h('select', { 'aria-label': v('cDataVol') }, datas.map(m => h('option', { value: String(m) }, `s${m} · ${on[m].name || on[m].kind || '?'}`)));
    if (mate) pick.value = mate;
    return row(info.label, `s${n} · ${name}`, [h('label', { class: 'meta pickdata' }, v('cDataVol'), pick)],
      btn(v('adopt'), () => act({ action: 'adopt', version, system: 's' + n, data: 's' + pick.value },
        { title: `${v('adopt')} · s${n}`, note: v('confirmAdopt', { v: sys.osName(version, info.os_version) }) }), { disabled: !datas.length }));
  });
}

// 分区明细；只有原机的 s1、s2 能单独格式化
function sliceRow(s) {
  const on = S.vs.identified[s.slice] ?? {}, own = S.vs.systems[s.system], id = 's' + s.slice;
  const needDonor = s.slice === 1 && S.vs.native && !S.vs.donor_ready;
  const recorded = own && (own.preboot === s.slice ? own.names.system + ' - Preboot' : own.names[own.system === s.slice ? 'system' : 'data']);
  const kind = on.kind !== 'System' && on.kind !== 'Data' && on.kind;      // Preboot、Baseband 这类不是系统本身
  return h('tr', null,
    h('td', null, id),
    h('td', null, on.name || recorded || '—'),
    h('td', null, s.known && !s.content ? v('empty') : join(kind, s.os) || '—'),
    h('td', null, on.used == null ? '—' : gb(on.used)),
    h('td', null, s.slice <= 2 && action('format', { slice: id }, { note: v('confirmFormat', { s: id }), target: id, wipe: true, cls: 'link',
      disabled: needDonor, title: needDonor ? v('needDonor') : s.protection.why })));
}

let last = '';      // 数据没变不重画，免得打断正在选的下拉框
onRender(() => {
  const key = JSON.stringify([lang, S.vs, S.sys, S.deviceName]);
  if (!dlg.open || !S.vs || key === last) return;
  last = key;
  const space = S.vs.session_identified && S.vs.space;
  setText('vname', S.deviceName);
  setText('vgate', !S.vs.session_identified ? v('gate') : space ? t('alloc.space', { total: gb(space.total), free: gb(space.free) }) : '');
  const ids = sys.systemIds(), orphans = orphanRows();
  const rows = [...(S.vs.native ? [nativeRow(S.vs.native)] : []), ...ids.map(systemRow)];
  $('vsystems').replaceChildren(...(rows.length ? rows : [h('li', { class: 'meta' }, v('noSystems'))]));
  $('vorphanbox').hidden = !orphans.length;
  $('vorphans').replaceChildren(...orphans);
  $('vslices').replaceChildren(...S.vs.slices.filter(s => s.slice in S.vs.identified).map(sliceRow));      // 只列这次在设备上读到的
  setText('vdevice', S.vs.device_id || v('deviceUnbound'));
  const donor = S.vs.donor_ready ? 'Ok' : S.vs.native ? 'Auto' : 'No';      // 原机系统还在：装的时候会自动生成
  setText('vdonor', v('donor' + donor));
  $('vdonor').className = 'meta ' + ({ Ok: 'ok', No: 'warn' }[donor] ?? '');
  $('vdevacts').replaceChildren(action('verify', {}, { disabled: !S.vs.donor_ready }), action('snapshot'), action('rebind', {}, { note: v('rebindConfirm') }));
});
$('identify').addEventListener('click', () => act({ action: 'identify' }));
