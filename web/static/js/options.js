// 选项抽屉：feature、越狱方式、系统设置、输入、放宽检查
import { $, h, save, setText } from './dom.js';
import { memo, t } from './i18n.js';
import { S, onRender, render } from './state.js';
import * as sys from './systems.js';

const dlg = $('options');
export const openOptions = () => { dlg.showModal(); render(); };
$('openopts').addEventListener('click', openOptions);
$('summary').addEventListener('click', openOptions);

$('featdef').addEventListener('click', () => sys.setFeatures(S.feats.defaults));
$('featall').addEventListener('click', () => sys.setFeatures(S.feats.names));
$('jbmode').addEventListener('change', e => sys.setJailbreakMode(e.target.value));
$('bootargs').addEventListener('change', e => sys.setBootargs(e.target.value));
$('exp').checked = S.opt.exp;
$('exp').addEventListener('change', e => { S.opt.exp = e.target.checked; save('exp', S.opt.exp ? '1' : ''); render(); });
$('noid').addEventListener('change', e => { S.opt.noid = e.target.checked; render(); });

function toggle(f, on) {
  const next = new Set(S.feats.chosen);
  on ? next.add(f) : next.delete(f);
  sys.setFeatures(next);
}

let drawn;      // 换了系统才重建勾选框，勾选时只同步状态，键盘焦点不丢
function drawFeatures() {
  const f = S.feats;
  if (drawn !== f) {
    drawn = f;
    $('feats').replaceChildren(...(f.names ?? []).map(name => h('label', { class: 'chip' },
      h('input', { type: 'checkbox', name, disabled: name === f.fixed, onchange: e => toggle(name, e.target.checked) }), h('span', null, name))));
  }
  for (const box of $('feats').querySelectorAll('input')) {
    box.checked = f.chosen.has(box.name);
    box.parentNode.classList.toggle('changed', box.checked !== f.defaults.includes(box.name));
    box.parentNode.title = box.parentNode.classList.contains('changed') ? t('modified') : '';
  }
}

const drawSettings = memo(keys => $('settings').replaceChildren(...keys.map(k => {
  const [name, note] = sys.settingText(k);
  return h('label', { class: 'opt' }, h('span', null, h('b', null, name), note && h('small', null, note)),
    h('input', { type: 'checkbox', role: 'switch', name: k, onchange: e => sys.setSetting(k, e.target.checked) }));
})));

onRender(() => {
  if (!dlg.open || !S.vs) return;
  const f = S.feats, count = sys.chosenFeatures().length, mode = sys.jailbreakMode();
  drawFeatures();
  setText('featcount', f.ready && f.names.length ? `${count}/${f.names.length}` : '');
  setText('feathint', !f.ready ? t(f.msg) : !f.names.length ? t('feat.none') : count ? '' : t('featNone'));
  $('featdef').disabled = $('featall').disabled = !f.names?.length;

  $('jbsection').hidden = !mode;
  $('jbmode').value = mode;
  $('jbpending').hidden = !mode || f.jb.implemented.includes(mode);

  $('expopt').hidden = !sys.versionInfo()?.experimental;

  const keys = sys.settingKeys();
  $('setsection').hidden = !keys.length;
  drawSettings(keys);
  for (const box of $('settings').querySelectorAll('input')) box.checked = !!sys.settingValue(box.name);
  $('setpending').hidden = !sys.record()?.settings_pending_rootfs;

  if (document.activeElement !== $('bootargs')) $('bootargs').value = sys.bootargsText();
});
