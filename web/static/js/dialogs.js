// 弹窗：确认、输入密码、改名共用一个 #ask；抽屉和大弹窗点空白处或 [data-close] 关闭
import { $, h } from './dom.js';
import { t } from './i18n.js';

// 取消返回 null；确认返回输入内容，没有输入框时返回 true
export function ask({ title, note = '', rows = [], go = t('confirm'), wipe = false, input = null, error = '' }) {
  const dlg = $('ask'), field = $('askinput');
  $('asktitle').textContent = title;
  $('asknote').textContent = note;
  $('askrows').replaceChildren(...rows.flatMap(([k, v]) => [h('dt', null, k), h('dd', null, v)]));
  $('askerror').textContent = error;
  $('askgo').textContent = go;
  $('askgo').className = 'btn ' + (wipe ? 'danger' : 'primary');
  $('askfield').hidden = !input;
  $('asklabel').textContent = input?.label ?? '';
  field.type = input?.type ?? 'text';
  field.autocomplete = input?.autocomplete ?? 'off';
  field.value = input?.value ?? '';
  dlg.returnValue = '';
  dlg.showModal();
  (input ? field : dlg.querySelector('[data-close]')).focus();
  return new Promise(resolve => dlg.addEventListener('close', () => {
    const value = input ? field.value : true;
    field.value = '';
    resolve(dlg.returnValue === 'go' ? value : null);
  }, { once: true }));
}

for (const dlg of document.querySelectorAll('dialog')) {
  dlg.addEventListener('click', e => {
    if (e.target.closest('[data-close]') || e.target === dlg && dlg.id !== 'ask') dlg.close();
  });
}
