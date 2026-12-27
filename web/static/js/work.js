// 左栏：当前系统、选中的步骤（现在做什么）、步骤列表
import { $, btn, calm, h, icon, join, narrow, save, saved, setText } from './dom.js';
import { lang, memo, spaced, t } from './i18n.js';
import { openOptions } from './options.js';
import { KEEP_STAGES, blocked, bootsAlone, canRun, deviceAction, looking, needsAlloc, run, runQueue } from './run.js';
import { FEATURE_STAGES, FLOW, SYSTEM_STAGES, info, label, meta, sequence, title } from './stages.js';
import { S, isBusy, notice, onRender, render } from './state.js';
import * as sys from './systems.js';

/* ---------- 当前系统 ---------- */
const drawSystems = memo(vs => {
  $('system').replaceChildren(
    ...sys.systemIds().map(id => {
      const r = vs.systems[id];
      return h('option', { value: id }, join(r.names.system, id, sys.slicesOf(r), r.config.jailbreak_mode, t('sys.' + r.install_status)));
    }),
    h('optgroup', { label: t('sel.newGroup') }, ...Object.entries(vs.versions).map(([v, i]) => h('option', { value: 'new:' + v }, t('sel.new', { v: i.label })))));
});

function renderSystem() {
  const r = sys.record(), i = sys.versionInfo(), here = !!S.device && !!S.vs;
  document.body.classList.toggle('nodev', S.device === null);
  setText('devname', S.unsupported ? t('device.unsupported') : S.deviceName);
  $('syspick').classList.toggle('empty', !here);
  $('syslinks').hidden = !here;
  if (!here) {
    setText('sysname', S.unsupported || (S.device === null ? t('device.none') : 'Refract'));
    return setText('sysmeta', S.device !== null ? '' : t(S.unsupported ? 'device.unsupportedNote' : 'device.noneNote'));
  }
  drawSystems(S.vs);
  $('system').value = S.sys;
  setText('sysname', r ? sys.osName(r.version, r.os_version) : t('sel.new', { v: i.label }));
  setText('sysmeta', r ? join(r.names.system !== i.label && r.names.system, S.sys, sys.slicesOf(r), r.config.jailbreak_mode, r.config.data_protection, t('sys.' + r.install_status))
    : '');
}
$('system').addEventListener('change', e => sys.selectSystem(e.target.value));

/* ---------- 提示 ---------- */
function renderNotice() {
  const n = S.notice;
  $('notice').hidden = !n;
  if (!n) return;
  const vars = { ...n.vars, ...(n.vars?.stage && { stage: label(n.vars.stage) }) };
  const text = t(n.key, vars);
  setText('noticetitle', n.detail ? text : '');
  setText('noticetext', n.detail || text);
  $('noticelog').hidden = !n.log;
}
$('noticex').addEventListener('click', () => notice());
$('noticelog').addEventListener('click', () => { $('console').scrollIntoView({ block: 'nearest' }); $('log').focus(); });

/* ---------- 新系统（或还没装的系统）的分区 ---------- */
const gb = n => (n / 1e9).toFixed(1) + ' GB';
const overwriting = () => $('allocPlace').value === 'overwrite';
const victim = () => S.vs.systems[$('allocPlace').value.split('sys:')[1]];
const placeOf = r => S.vs.systems[r.replaces] ? 'sys:' + r.replaces : r.system === 1 && r.data === 2 ? 'overwrite' : 'new';

function fillSlices() {
  const r = sys.record(), free = S.vs.free;      // reusable：设备上已有、没有系统在用的 System/Data 分区
  const fill = (id, current, fixed) => {
    const nums = fixed ? [fixed] : [...new Set([...free, ...S.vs.reusable, current])].filter(Boolean).sort((a, b) => a - b);
    $(id).replaceChildren(...nums.map(n => {
      const on = S.vs.identified[n];
      return h('option', { value: n }, join('s' + n, on ? on.name || on.kind || '?' : t('alloc.new')));
    }));
    $(id).value = fixed || current || '';
  };
  const own = r && placeOf(r) === 'new', old = victim();
  fill('allocSys', own ? r.system : free[0], old ? old.system : overwriting() && 1);
  fill('allocData', own ? r.data : free[1], old ? old.data : overwriting() && 2);
}

const drawAlloc = memo((id, r, i, free, reusable, owner, victims) => {
  const taken = owner && owner !== id;
  const why = taken ? t('alloc.placeTaken', { id: owner }) : '';
  setText('alloctitle', r ? t('alloc.titleSys', { id }) : t('alloc.title', { v: i.label }));
  $('allocName').value = r ? r.names.system : i.default_name;
  $('allocPlace').replaceChildren(h('option', { value: 'new' }, t('alloc.placeNew')),
    ...victims.some(([k]) => k === owner) ? [] : [h('option', { value: 'overwrite', disabled: !!why }, join(t('alloc.placeOverwrite'), why))],
    ...victims.map(([k, name, slices]) => h('option', { value: 'sys:' + k }, join(t('alloc.placeReplace', { name }), slices))));
  $('allocPlace').value = r ? placeOf(r) : i.placement === 'overwrite' && !why ? 'overwrite' : 'new';
  $('allocDp').replaceChildren(...i.dp_modes.map(m => h('option', { value: m }, m)));
  $('allocDp').value = r ? r.config.data_protection : i.dp;
  fillSlices();
});

function renderAlloc() {
  const r = sys.record(), draft = sys.isDraft();
  const show = !S.active && S.vs.session_identified && (draft || r?.install_status === 'planned') && focused().some(id => id !== 'boot');
  $('alloc').hidden = !show;
  if (!show) return;
  drawAlloc(S.sys, r, sys.versionInfo(), S.vs.free, S.vs.reusable, S.vs.overwrite_owner,
    sys.victims().map(k => [k, S.vs.systems[k].names.system, sys.slicesOf(S.vs.systems[k])]));
  for (const id of ['allocName', 'allocPlace', 'allocDp']) $(id).disabled = isBusy();
  $('allocSys').disabled = $('allocData').disabled = isBusy() || overwriting() || !!victim();
  const keeping = S.opt.keep && sys.oldData();
  const wipe = overwriting() || victim() ? [] : [...new Set([+$('allocSys').value, +$('allocData').value])].filter(n => S.vs.reusable.includes(n) && !(keeping && n === +$('allocData').value));
  setText('allocNote', [
    S.vs.space && t('alloc.space', { total: gb(S.vs.space.total), free: gb(S.vs.space.free) }),
    $('allocSys').value === $('allocData').value && t('alloc.same'),
    wipe.length > 0 && t('alloc.wipe', { s: wipe.map(n => 's' + n).join('/') }),
    overwriting() && !keeping && t('alloc.s1note'),
    victim() && !keeping && t('alloc.replaceNote', { name: victim().names.system }),
    overwriting() && !S.vs.donor_ready && !S.vs.s1_native && t('alloc.needDonor'),
    $('allocDp').value === 'none' && t('alloc.noneDp'),
  ].filter(Boolean).join(spaced(lang) ? ' ' : ''));
}
// 新系统的选择随创建提交；已建未装的直接改记录
function allocChanged() {
  if (sys.record() && $('allocSys').value !== $('allocData').value) {
    sys.updateSystem({ system: +$('allocSys').value, data: +$('allocData').value,
      replaces: $('allocPlace').value.split('sys:')[1] || null, config: { data_protection: $('allocDp').value } });
  } else render();
}
$('allocPlace').addEventListener('change', () => { fillSlices(); allocChanged(); });
for (const id of ['allocSys', 'allocData', 'allocDp']) $(id).addEventListener('change', allocChanged);
$('allocName').addEventListener('change', e => { if (sys.record()) sys.updateSystem({ name: e.target.value }); });

/* ---------- 启动：选系统、LLB ---------- */
const drawBoot = memo((list, choice, busy) => {
  $('bootsel').replaceChildren(...list.length ? list.map(b => h('option', { value: b.id, disabled: !b.ok }, join(b.name, b.meta)))
    : [h('option', { value: '' }, t('boot.none'))]);
  if (list.length && !list.some(b => b.id === choice)) $('bootsel').prepend(h('option', { value: '', disabled: true }, '—'));
  $('bootsel').value = list.some(b => b.id === choice) ? choice : '';
  $('bootsel').disabled = busy || !list.length;
});
$('bootsel').addEventListener('change', e => sys.pickBoot(e.target.value));
const drawLlb = memo((backup, busy, blocked) => {
  setText('llbbadge', t(backup ? 'vol.llbOk' : 'vol.llbNo'));
  const act = (action, note) => btn(t('vol.' + action), () => deviceAction({ action }, note && { title: t('vol.' + action), note }),
    { disabled: busy || action === 'llb-restore' && !backup || action === 'llb-dfu' && blocked });
  $('llbacts').replaceChildren(act('llb-status'), act('llb-dfu', t('llbMode.dfuNote')), act('llb-restore', t('vol.llbRestoreConfirm')));
  setText('llbblocked', blocked ? t('llbMode.a7Note') : '');
});
$('keep').addEventListener('change', e => { S.opt.keep = e.target.checked; render(); });
$('llbmodesel').value = S.opt.llbMode;
$('llbmodesel').addEventListener('change', e => { S.opt.llbMode = e.target.value; save('llbmode', e.target.value); render(); });

/* ---------- 选中的步骤 ---------- */
const RESULT = { ok: 'ok', fail: 'err', run: 'rose' };
let shown = '';

function runText(stage) {
  if (!S.online) return t('btn.offline');
  if (!S.feats.ready && FEATURE_STAGES.has(stage)) return t(S.feats.msg);
  if (looking(stage)) return t('look.run');
  if (blocked(stage)) return t('btn.exp');
  if (needsAlloc(stage)) return t('btn.alloc');
  return t('btn.run');
}

const drawFacts = memo((id, result, look, piped) => {
  const m = piped ? {} : meta(id);
  $('facts').replaceChildren(...[
    !look && m.confirm && [t('spec.effect'), info(id, 'effect'), m.confirm === 'wipe' && 'err'],
    (look || info(id, 'need')) && [t('spec.need'), look ? t('look.need') : info(id, 'need')],
    !look && m.tag === 'sudo' && [t('spec.perm'), t('permText')],
    result && [t('spec.result'), t('result.' + result), RESULT[result]],
  ].filter(Boolean).map(([k, v, cls]) => h('div', null, h('dt', null, k), h('dd', { class: cls }, v))));
});

// 顶上要跑的步骤：自定义管线打开时是整条管线，否则是选中的那一步
const focused = () => picking ? S.queue?.stages ?? pickedList() : [S.selected];

function renderFocus() {
  const ids = focused(), id = ids[0], q = S.queue, here = !!S.device && !!S.vs && !!S.selected;
  $('focusbody').hidden = $('steps').hidden = !here;
  if (!here) return;
  const view = picking ? 'diy' : id;
  if (shown && shown !== view && !calm()) $('focusbody').animate([{ opacity: 0, transform: 'translateY(6px)' }, {}], { duration: 260, easing: 'cubic-bezier(.2,.75,.15,1)' });
  shown = view;
  const look = !S.active && ids.some(looking), tag = picking ? '' : meta(id).tag;
  setText('fnum', sequence(ids));
  $('fnext').hidden = picking || id !== sys.recommend() || !!S.active;
  setText('ftag', q ? `${q.i + 1}/${q.stages.length}` : tag && tag !== 'edit' && !look ? t('tag.' + tag) : '');
  $('ftag').className = 'tag ' + (tag ?? '');
  setText('ftitle', picking ? t('diy.title') : look ? t('look.title') : label(id));
  setText('fnote', picking ? ids.map(title).join(' → ') || t('diy.tip') : look ? '' : info(id, 'note'));
  $('fnote').classList.toggle('seq', picking);
  drawFacts(id, picking ? '' : S.results[id], look, picking);

  renderAlloc();
  // 跑起来以后收起表单和按钮，只留说明和各步进度
  const boots = bootsAlone(ids);
  $('bootpick').hidden = !boots || !!S.active;
  if (boots) { drawBoot(sys.bootEntries(), sys.bootChoice(), isBusy()); drawLlb(S.vs.llb_backup, isBusy(), S.vs.llb_dfu_blocked); }
  $('bootstale').hidden = S.vs.session_identified || !sys.systemIds().length;
  const dfuBlocked = !!S.vs?.llb_dfu_blocked;
  $('llbmodesel').querySelector('[value=dfu]').disabled = dfuBlocked;
  if (dfuBlocked && S.opt.llbMode === 'dfu') $('llbmodesel').value = S.opt.llbMode = '';
  setText('llbnote', dfuBlocked ? t('llbMode.a7Note') : S.opt.llbMode === 'dfu' ? t('llbMode.dfuNote') : '');
  $('keepbox').hidden = !ids.some(s => KEEP_STAGES.includes(s)) || !!S.active || look || !sys.oldData();
  $('keep').checked = S.opt.keep;
  $('llbmode').hidden = id !== 'all' || !!S.active || look;
  $('go').hidden = !!S.active || !!q || !id;
  $('summary').hidden = !!S.active || look;

  const go = $('run'), text = ids.map(runText).find(s => s !== t('btn.run')) ?? t('btn.run');
  go.disabled = !ids.every(canRun) || boots && !sys.bootEntry();
  go.className = 'btn ' + (ids.some(s => meta(s).confirm === 'wipe') && !look && !ids.some(blocked) ? 'danger' : 'primary');
  setText('run', text);
  go.setAttribute('aria-label', `${text} ${$('ftitle').textContent}`);
  renderSummary();
}

/* 按最高的那一步（或整条管线）留好高度：点哪一步，下面的步骤列表都不动 */
const reserve = memo(() => {
  const body = $('focusbody'), now = S.selected, was = [...picked];
  let most = 0;
  const measure = () => { renderFocus(); most = Math.max(most, Math.ceil(body.getBoundingClientRect().height)); };
  body.style.minHeight = '';
  if (picking) {
    FLOW.forEach(id => picked.add(id));
    measure();
    picked.clear();
    was.forEach(id => picked.add(id));
  } else for (const id of ['all', ...FLOW]) { shown = S.selected = id; measure(); }
  S.selected = now;
  shown = picking ? 'diy' : now;
  renderFocus();
  body.style.minHeight = most + 'px';
});
function keepHeight() {
  if ($('focusbody').hidden || !$('focusbody').offsetParent) return;
  reserve(picking, !!S.queue, S.sys, S.vs, S.results, S.feats.ready, !!S.active, S.opt, $('focusbody').clientWidth, sys.jailbreakMode(), sys.customBootargs(),
    [...$('focusbody').querySelectorAll('details')].map(d => d.open));
}
for (const d of $('focusbody').querySelectorAll('details')) d.addEventListener('toggle', () => render());
addEventListener('resize', keepHeight);

// 最下面一行小字：和默认不一样的选项，点开就是选项
function renderSummary() {
  const f = S.feats, mode = sys.jailbreakMode();
  const parts = [
    mode && !f.jb.implemented.includes(mode) && ['palera1n ' + mode, true],
    sys.record()?.config.data_protection === 'none' && ['Data none', true],
    sys.customBootargs() && ['boot-args'],
    sys.versionInfo()?.experimental && S.opt.exp && [t('exp.on'), true],
    S.opt.noid && [t('noid'), true],
  ].filter(Boolean);
  $('summary').hidden ||= !parts.length;
  drawSummary(parts);
}
const drawSummary = memo(parts => $('summary').replaceChildren(...parts.map(([text, risk]) => h('span', { class: risk && 'risk' }, text))));
$('run').addEventListener('click', () => focused().some(blocked) ? openOptions() : picking ? runQueue(pickedList()) : run(S.selected));

/* ---------- 步骤列表与自定义管线 ---------- */
const picked = new Set(JSON.parse(saved('diy') || '[]').filter(id => FLOW.includes(id)));
let picking = picked.size > 0;
const pickedList = () => FLOW.filter(id => picked.has(id));
const keepPicked = () => { save('diy', JSON.stringify([...picked])); render(); };

function toggle(id) {
  if (S.queue) return;
  picked.has(id) ? picked.delete(id) : picked.add(id);
  keepPicked();
}

// 自定义管线打开时点步骤就是勾选；端到端不能进管线，点它回到单步
function select(id) {
  if (picking && id !== 'all') return toggle(id);
  picking = false;
  S.selected = id;
  render();
  if (narrow()) $('focus').scrollIntoView({ block: 'start' });
}

const MARK = { ok: 'check', fail: 'x', stop: 'x' };
const drawSteps = memo((selected, results, active, sub) => {
  $('steplist').replaceChildren(...['all', ...FLOW].map((id, i) => {
    const m = meta(id), res = id === active || id === sub ? 'run' : results[id] === 'run' ? '' : results[id];
    return h('li', { class: res && 'r-' + res },
      h('span', { class: 'pick', style: `--i:${i}` }, id !== 'all' && h('input', { type: 'checkbox', name: id, 'aria-label': `${t('diy.padTip')}: ${title(id)}`,
        onchange: () => toggle(id) })),
      h('button', { type: 'button', title: id, 'aria-current': id === selected && 'step', onclick: () => select(id) },
        h('span', { class: 'mark' }, MARK[res] ? icon(MARK[res]) : m.num), h('b', null, title(id)),
        m.tag && m.tag !== 'edit' && h('small', { class: 'tag ' + m.tag }, t('tag.' + m.tag))));
  }));
});

function renderSteps() {
  $('steplist').classList.toggle('picking', picking);
  drawSteps(picking ? '' : S.selected, S.results, S.active, S.sub);
  for (const box of $('steplist').querySelectorAll('input')) {      // 只同步状态，不重建，动画才接得上
    box.checked = picked.has(box.name);
    box.disabled = !!S.queue;
  }
  $('diytoggle').setAttribute('aria-pressed', picking);
  $('diyclear').hidden = !picking || !picked.size || !!S.queue;
}
$('diytoggle').addEventListener('click', () => { picking = !picking; render(); });
$('diyclear').addEventListener('click', () => { picked.clear(); keepPicked(); });

onRender(() => { renderSystem(); renderNotice(); renderFocus(); renderSteps(); keepHeight(); });
