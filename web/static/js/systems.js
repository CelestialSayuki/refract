// 当前系统：选择、feature、系统设置、配置的读取与保存
import { api } from './api.js';
import { join, save, saved } from './dom.js';
import { t } from './i18n.js';
import { S, notice, render } from './state.js';

export const isDraft = () => S.sys.startsWith('new:');
export const nativeSystem = () => S.vs?.native ?? null;       // 原机系统；已被覆盖时没有
export const record = () => S.vs?.systems[S.sys] ?? null;
export const versionInfo = () => S.vs?.versions[isDraft() ? S.sys.slice(4) : record()?.version];
export const target = () => versionInfo()?.target ?? '';
// 系统名（iOS / iPadOS / macOS）跟着后端给的版本显示名走
export const osName = (version, os) => `${S.vs.versions[version].label.split(' ')[0]} ${os}`;
export const systemIds = () => Object.keys(S.vs?.systems ?? {}).sort((a, b) => a.localeCompare(b, 'en', { numeric: true }));
// 这个版本可以覆盖的别的系统（同版本直接选它重装）
export const victims = () => systemIds().filter(id => id !== S.sys && S.vs.systems[id].on_device
  && S.vs.systems[id].version !== (isDraft() ? S.sys.slice(4) : record()?.version));
// 选的 Data 分区上能沿用的旧数据：iOS 和 macOS 之间不通用
export const oldData = () => {
  const n = +(record()?.data ?? document.getElementById('allocData').value), version = isDraft() ? S.sys.slice(4) : record()?.version;
  const from = S.vs?.slices.find(s => s.slice === n)?.data_of;
  return !!from && !!version && from.startsWith('macos') === version.startsWith('macos');
};
export const slicesOf = r => `s${r.system}/s${r.data}`;

export function systemText() {
  const r = record();
  if (r) return join(r.names.system, S.sys.includes('-') && S.sys, t('sys.summary', { sys: r.system, data: r.data, dp: r.config.data_protection }), t('sys.' + r.install_status));
  return S.vs ? t('sel.new', { v: versionInfo().label }) : '—';
}

// 现在最该做的一步
export function recommend() {
  const r = record();
  if (r?.installed && r.settings_pending_rootfs) return 'patch-rootfs';
  return r?.bootable ? 'boot' : 'all';
}

let loading, prefer = '';
export function loadSystems(want) {
  prefer = want || prefer;
  const mine = loading = (async () => {
    const vs = await api('/api/slots');
    if (mine !== loading) return loading;        // 有更新的请求，以它为准
    if (vs.ok === false) return notice('notice.req', { msg: vs.error });
    S.vs = vs;
    const values = [...systemIds(), ...Object.keys(vs.versions).map(v => 'new:' + v)];
    const pick = [prefer, S.sys, saved('system')].find(v => values.includes(v)) ?? (systemIds()[0] || values.at(-1));
    prefer = '';
    pick === S.sys ? render() : await selectSystem(pick);
  })();
  return mine.catch(e => notice('notice.req', { msg: e.message }));
}

export function selectSystem(id) {
  const first = !S.sys;
  S.sys = id;
  S.bootNative = false;
  S.opt.keep = !!record()?.keep_data;            // 上次保留数据装到一半的，接着保留
  save('system', id);
  if (!S.active && !(first && S.selected)) S.selected = recommend();   // 刷新页面时停在上次跑的那一步
  return loadFeatures();
}

/* ---------- feature 与越狱方式 ---------- */
const jbPrefs = {};             // 新系统还没有记录，先记在页面里
const draftSettings = {};
let bootargs = '';

async function loadFeatures() {
  const id = S.sys, r = record();
  S.feats = { ready: false, msg: 'feat.loading' };
  bootargs = r?.config.bootargs || defaultBootargs();
  const slow = setTimeout(render, 300);        // 本机几毫秒就回，真慢了才显示“加载中”
  let d;
  try { d = await api('/api/features?target=' + encodeURIComponent(target())); } catch { d = { ok: false }; }
  clearTimeout(slow);
  if (id !== S.sys) return;
  if (d.ok === false) S.feats.msg = 'feat.loadFail';
  else {
    const jb = d.jailbreak, layout = new Set(jb.layout_features);      // rootless / rootful 由越狱方式决定，不单独勾选
    const plain = list => list.filter(f => !layout.has(f));
    const chosen = plain(r ? r.config.features : d.sel);
    const mode = r?.config.jailbreak_mode || jbPrefs[id] || jb.default;
    S.feats = { ready: true, jb, mode: jb.modes.includes(mode) ? mode : 'rootless', settings: d.settings,
      fixed: d.fixed, defaults: plain(d.sel), names: [...new Set([...plain(d.all), ...plain(d.sel), ...chosen])].sort(), chosen: new Set(chosen) };
  }
  render();
}

export const chosenFeatures = () => S.feats.ready ? S.feats.names.filter(f => S.feats.chosen.has(f)) : [];
export const jailbreakMode = () => S.feats.ready && S.feats.jb.available && S.feats.chosen.has('palera1n') ? S.feats.mode : '';

export function setFeatures(list) { S.feats.chosen = new Set([S.feats.fixed, ...list]); render(); saveConfig(); }
export function setJailbreakMode(mode) { S.feats.mode = jbPrefs[S.sys] = mode; render(); saveConfig(); }

/* ---------- boot-args ---------- */
export const defaultBootargs = () => versionInfo()?.bootargs ?? '';
export const bootargsText = () => bootargs;
export const customBootargs = () => bootargs === defaultBootargs() ? '' : bootargs;
export function setBootargs(text) { bootargs = text.trim() || defaultBootargs(); render(); saveConfig(); }

/* ---------- 保存：已有系统改了就记进它的记录，启动包随之过期、启动时自动重建 ---------- */
export async function updateSystem(change) {
  try {
    const r = await api('/api/systems/update', { id: S.sys, ...change });
    if (!r.ok) notice('notice.req', { msg: r.error });
  } catch (e) { notice('notice.req', { msg: e.message }); }
  await loadSystems();
}

let timer;
function saveConfig() {
  const id = S.sys;
  if (!record() || !S.feats.ready) return;
  clearTimeout(timer);
  timer = setTimeout(() => id === S.sys && updateSystem({ config: currentConfig() }), 400);
}
const currentConfig = () => ({ features: chosenFeatures(), jailbreak_mode: jailbreakMode() || null, bootargs: customBootargs() });

/* ---------- 系统设置（补丁声明的开关） ---------- */
const overrides = () => record()?.config.settings ?? draftSettings[S.sys] ?? {};
export const settingKeys = () => Object.keys(S.feats.settings ?? {}).filter(k => typeof S.feats.settings[k] === 'boolean')
  .sort((a, b) => (b === 'ssh_usb_only') - (a === 'ssh_usb_only') || a.localeCompare(b));
export const settingValue = k => overrides()[k] ?? S.feats.settings?.[k];
export function settingText(k) {
  const text = t('set.' + k);
  return Array.isArray(text) ? text : [k, ''];
}
export function setSetting(k, on) {
  const value = on === S.feats.settings[k] ? null : on;     // 等于默认值就不记
  if (record()) return updateSystem({ settings: { [k]: value } });
  const draft = draftSettings[S.sys] ??= {};
  if (value === null) delete draft[k]; else draft[k] = value;
  render();
}

export async function createSystem({ system, data, replaces, name, dp }) {
  const settings = overrides(), draft = S.sys;
  const r = await api('/api/systems/new', { version: draft.slice(4), system, data, replaces, name,
    config: { ...currentConfig(), data_protection: dp, ...(Object.keys(settings).length ? { settings } : {}) } });
  if (!r.ok) { notice('notice.req', { msg: r.error }); return false; }
  delete draftSettings[draft];
  const stage = S.selected, { keep } = S.opt;
  await loadSystems(r.id);
  S.opt.keep = keep;
  S.selected = stage;
  return S.sys === r.id;
}

/* ---------- 启动：原机系统加全部系统 ---------- */
export function bootEntries() {
  const native = nativeSystem()?.bootable ? [{ id: nativeSystem().id, name: nativeSystem().name, meta: join(t('boot.native'), nativeSystem().slices), ok: true }] : [];
  return [...native, ...systemIds().map(id => {
    const r = S.vs.systems[id];
    const state = !r.installed ? 'sys.' + r.install_status : !r.boot ? 'boot.unbuilt' : r.boot.stale ? 'boot.stale' : 'boot.built';
    return { id, name: osName(r.version, r.os_version), ok: r.bootable, meta: join(id, slicesOf(r), r.config.jailbreak_mode, t(state)) };
  })];
}
export const bootsNative = () => S.bootNative && !!nativeSystem()?.bootable;
export const bootChoice = () => bootsNative() ? nativeSystem().id : S.sys;
export const bootEntry = () => bootEntries().find(b => b.id === bootChoice() && b.ok);
export function pickBoot(id) {
  if (id === nativeSystem()?.id) { S.bootNative = true; return render(); }
  S.bootNative = false;
  if (id !== S.sys) selectSystem(id);
  S.selected = 'boot';
  render();
}
