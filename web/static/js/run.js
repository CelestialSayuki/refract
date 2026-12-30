// 跑步骤：发起、停止、自定义管线；运行状态由 track() 从日志逐行推导
import { api, apiRoot } from './api.js';
import { ask } from './dialogs.js';
import { $, join, narrow } from './dom.js';
import { t } from './i18n.js';
import { pull } from './log.js';
import { FEATURE_STAGES, FLOW, QUERIES, SYSTEM_STAGES, label, meta, nextStage, sequence, title } from './stages.js';
import { S, isBusy, notice, render } from './state.js';
import * as sys from './systems.js';

/* ---------- 日志 → 状态 ---------- */
const RUN = /^\$ .*refract\.py (.+)|^\$ .*web\.demo (.+)/, SUB = /^\[>\] (\S+)/, END = /阶段结束，退出码 (-?\d+)/;
const PCT = /^\[%\] (\d+)\/(\d+) /, ERROR = /^\s*\[ERROR\]\s*(.+)/;
export const isRunLine = line => RUN.test(line);
export const endCode = line => line.match(END)?.[1];
let inError = false, stopTimer, afterIdentify = '';       // 读完设备分区后要回到的步骤

// 命令行 → 步骤 id；设备操作用它的文案键（vol.identify、vol.llb-dfu…）
function stageOf(command) {
  const args = command.split(' ');
  if (args[0] === 'llb') return 'vol.llb-' + args[1];
  if (args[0] !== 'slots') return args[0];
  const rest = args.slice(1).filter((a, i, all) => !a.startsWith('--') && all[i - 1] !== '--target');
  return rest[0] === 'boot' ? 'boot' : 'vol.' + rest[0].replace('rebind-device', 'rebind');
}

export function track(line, replaying) {
  let m;
  if ((m = line.match(RUN))) {
    const command = m[1] ?? m[2], id = stageOf(command);
    Object.assign(S, { active: id, startedAt: Date.now(), last: null, notice: null, error: '', sub: '', subN: 0, pct: 0 });
    S.results[id] = 'run';
    if (id === 'all') for (const s of FLOW) delete S.results[s];
    if (replaying && (FLOW.includes(id) || id === 'all')) S.selected = id;
  } else if ((m = line.match(END))) finish(+m[1], replaying);
  else if ((m = line.match(SUB)) && S.active === 'all' && FLOW.includes(m[1])) {
    settle(S.sub, 'ok');
    S.results[m[1]] = 'run';
    S.sub = m[1]; S.subN++; S.pct = 0;
  } else if ((m = line.match(PCT))) S.pct = Math.min(1, m[1] / (m[2] || 1));
  else if (inError && line.trim() && !/^\s*\[/.test(line)) S.error += '\n' + line.trim();     // 报错的后续行（怎么办）
  else if ((m = line.match(ERROR))) {
    S.error = m[1];
    if (m[1].startsWith('启动失败')) return finish(1, replaying);
    inError = true;
    return;
  }
  inError = inError && !/^\s*\[|^$/.test(line);
}

const settle = (id, kind) => { if (id) S.results[id] = kind; };

function finish(code, replaying) {
  const stage = S.active;
  const kind = code === 0 ? 'ok' : code < 0 || code === 130 || S.stopping ? 'stop' : 'fail';
  settle(stage, kind);
  settle(S.sub, kind);
  if (kind === 'fail') S.notice = { key: 'fail.title', vars: { stage: S.sub || stage }, detail: S.error, log: true };
  Object.assign(S, { active: '', sub: '', stopping: false, last: { stage, code, kind } });
  clearTimeout(stopTimer);
  // 成功后选中下一步（只选中，不运行）；已切到别处时不打扰
  if (kind === 'ok' && stage === S.selected) S.selected = stage === 'all' ? 'boot' : nextStage(stage) || stage;
  if (replaying) return;
  if (S.vs) sys.loadSystems();
  if (stage === 'vol.identify' && afterIdentify) {
    if (kind === 'ok') { S.selected = afterIdentify; notice('notice.allocReady', { stage: afterIdentify }); }
    else notice('notice.volFail', null, { log: true });
    afterIdentify = '';
  }
  advance(stage, kind);
}

// 端到端时带上子阶段和进度
export const activeName = () => S.sub ? join(label(S.active), title(S.sub), `${S.subN}/${FLOW.length}`) : label(S.active);
export const progress = () => S.active === 'all' ? Math.max(0, S.subN - 1 + S.pct) / FLOW.length : S.pct;

/* ---------- 发起 ---------- */
async function send(url, body, id) {
  notice();
  S.pending = true; render();
  let ok = false;
  try {
    const r = await apiRoot(url, body, label(id));
    ok = !!r.ok;
    if (r.reason === 'cancelled') notice('notice.pwCancel', { stage: id });
    else if (r.reason === 'need-system') notice('notice.needSys', { stage: id });
    else if (r.reason === 'busy') notice('busy');
    else if (!ok) notice('notice.req', { msg: r.error || r.reason || '' });
  } catch (e) { notice('notice.req', { msg: e.message }); }
  await pull(); await pull();       // 起跑那一行已在后端缓冲里；第一次可能复用了发请求前的那轮
  S.pending = false; render();
  return ok;
}

const theme = () => document.documentElement.dataset.theme;       // 开机图跟着当前配色
export const KEEP_STAGES = ['all', 'volumes'];          // 只有会重建 Data 的步骤要说保不保留
function payload(stage) {
  return { stage, target: sys.target(), system: stage === 'boot' ? sys.bootChoice() : sys.isDraft() ? '' : S.sys,
    features: sys.chosenFeatures(), jailbreak_mode: sys.jailbreakMode(),
    noid: S.opt.noid, experimental: S.opt.exp, theme: theme(), llb_mode: stage === 'all' ? S.opt.llbMode : '',
    keep_data: KEEP_STAGES.includes(stage) && !!sys.oldData() && S.opt.keep };
}

export const canRun = stage => !isBusy() && !S.queue && (S.feats.ready || !FEATURE_STAGES.has(stage));

// 新系统还没有记录：跑之前要先确认分区
export const needsAlloc = stage => sys.isDraft() && SYSTEM_STAGES.has(stage) && stage !== 'boot';

// 还没读过设备：这一步先只读取，读完才让选分区
export const looking = stage => needsAlloc(stage) && !S.vs.session_identified;

// 实验性系统要先在选项里允许；只读取设备、启动原机系统不用
export const blocked = stage => !!sys.versionInfo()?.experimental && !S.opt.exp && !looking(stage) && !QUERIES.includes(stage)
  && !(stage === 'boot' && sys.bootsNative());

export async function run(stage) {
  if (!canRun(stage)) return;
  if (needsAlloc(stage)) {
    // 先进 ramdisk 读分区，回到这一步确认；确认即建系统记录
    if (looking(stage)) {
      afterIdentify = stage;
      const started = await deviceAction({ action: 'identify' });
      if (!started) afterIdentify = '';
      else if (afterIdentify) notice('notice.volAuto', { stage });
      return;
    }
    if (!await createFromForm()) return;
  }
  const body = payload(stage);
  if (meta(stage).confirm && !await confirmRun(body, [stage])) return;
  if (narrow() && !QUERIES.includes(stage)) $('console').scrollIntoView();
  return send('/api/run', body, stage);
}

function createFromForm() {
  const system = +$('allocSys').value, data = +$('allocData').value;
  if (system === data) { notice('notice.req', { msg: t('alloc.same') }); return false; }
  if (system === 1 && !S.vs.donor_ready && !S.vs.s1_native) { notice('notice.req', { msg: t('alloc.needDonor') }); return false; }
  return sys.createSystem({ system, data, replaces: $('allocPlace').value.split('sys:')[1] || null, name: $('allocName').value, dp: $('allocDp').value })
    .catch(e => { notice('notice.req', { msg: e.message }); return false; });
}

// 这次会清掉的别的系统
function replacing(r, keep) {
  if (!r || r.install_status !== 'planned') return '';
  const old = S.vs.systems[r.replaces];
  if (keep) return '';
  return old ? join(old.names.system, sys.slicesOf(old)) : S.vs.native && [r.system, r.data].some(n => n <= 2) ? join(S.vs.native.name, S.vs.native.slices) : '';
}

function confirmRun(body, stages) {
  const r = sys.record(), one = stages.length === 1;
  const worst = stages.find(s => meta(s).confirm === 'wipe') ?? stages.find(s => meta(s).confirm);
  const wipe = meta(worst).confirm === 'wipe', mode = r ? r.config.jailbreak_mode : body.jailbreak_mode;
  const rows = [
    [t('dlg.stage'), one ? body.stage : stages.map(s => meta(s).num + ' ' + s).join(' → ')],
    [t('dlg.target'), body.target],
    stages.some(s => SYSTEM_STAGES.has(s)) && [t('spec.sys'), sys.systemText()],
    wipe && stages.some(s => SYSTEM_STAGES.has(s)) && replacing(r, body.keep_data) && [t('dlg.replace'), replacing(r)],
    wipe && stages.some(s => KEEP_STAGES.includes(s)) && r && sys.oldData() && ['Data', t(body.keep_data ? 'dlg.keep' : 'dlg.erase')],
    stages.some(s => FEATURE_STAGES.has(s)) && ['features', (r ? r.config.features : body.features).join(', ') || t('feat.base')],
    mode && [t('jbMode'), mode],
    ['boot-args', sys.customBootargs() || t('dlg.default')],
    body.llb_mode && [t('dlg.llb'), t('llbMode.' + body.llb_mode)],
  ].filter(Boolean);
  return ask({ wipe, rows, title: t(wipe ? 'dlg.titleWipe' : 'dlg.titleEdit', { name: one ? label(body.stage) : t('diy.title') }),
    note: body.keep_data ? t('dlg.noteKeep', { ready: t(meta(worst).ready) }) : (stages.includes('all') ? t('dlg.clean') + ' ' : '') + t(wipe ? 'dlg.noteWipe' : 'dlg.noteEdit', { ready: t(meta(worst).ready) }) });
}

// 系统与分区、LLB 的设备操作；confirm：{title, note, wipe}
export async function deviceAction(body, confirm) {
  if (isBusy()) { notice('busy'); return false; }
  if (confirm && !await ask(confirm)) return false;
  return send('/api/slots/run', { ...body, target: sys.target(), experimental: S.opt.exp, theme: theme() }, 'vol.' + body.action);
}

export async function stop() {
  S.stopping = true; S.queue = null; render();
  clearTimeout(stopTimer);
  stopTimer = setTimeout(() => { S.stopping = false; render(); }, 4000);    // 没停下来就允许再点一次
  try { await api('/api/stop', {}); }
  catch (e) { S.stopping = false; notice('notice.stop', { msg: e.message }); }
  pull();
}

/* ---------- 自定义管线：按顺序依次跑，失败或停止即中断 ---------- */
// 管线里只有启动这一步和系统有关时，才让选启动哪个系统
export const bootsAlone = stages => stages.includes('boot') && !stages.some(s => s !== 'boot' && SYSTEM_STAGES.has(s));

export async function runQueue(stages) {
  if (!stages.length || !stages.every(canRun)) return;
  const first = stages.find(needsAlloc);
  if (first && looking(first)) return run(first);          // 没读过设备：先读取，读完再确认分区
  if (first && !await createFromForm()) return;
  if (stages.includes('boot') && !bootsAlone(stages)) S.bootNative = false;      // 前面在装哪个系统就启动哪个
  const body = { ...payload(stages[0]), keep_data: stages.some(s => payload(s).keep_data) };
  if (stages.some(s => meta(s).confirm) && !await confirmRun(body, stages)) return;
  S.queue = { stages, i: 0 };
  if (!await send('/api/run', payload(stages[0]), stages[0])) S.queue = null;
  render();
}

function advance(stage, kind) {
  const q = S.queue;
  if (!q || stage !== q.stages[q.i]) return;
  if (kind !== 'ok') { S.queue = null; return notice('notice.diyStop', { stage, n: q.i + 1, total: q.stages.length }, { log: true, detail: S.error }); }
  if (++q.i === q.stages.length) { S.queue = null; return notice('notice.diyDone', { seq: sequence(q.stages) }); }
  const next = S.selected = q.stages[q.i];
  setTimeout(async () => { if (S.queue === q && !await send('/api/run', payload(next), next)) S.queue = null; render(); });
}
