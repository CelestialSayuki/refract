// 多语言：HTML 里用 data-t="键"、data-t-attr="属性:键,…"，代码里用 t()
import zhCN from '../i18n/zh-CN.js';
import zhTW from '../i18n/zh-TW.js';
import en from '../i18n/en.js';
import ja from '../i18n/ja.js';
import fr from '../i18n/fr.js';
import { save, saved } from './dom.js';

const TABLES = { 'zh-CN': zhCN, 'zh-TW': zhTW, en, ja, fr };
export const LANGS = [['en', 'EN', 'English'], ['zh-CN', '简', '简体中文'], ['ja', '日', '日本語'], ['fr', 'FR', 'Français'], ['zh-TW', '繁', '繁體中文']];

function detect() {
  if (TABLES[saved('lang')]) return saved('lang');
  for (const code of navigator.languages) {
    if (/^zh-(tw|hk|mo|hant)/i.test(code)) return 'zh-TW';
    if (/^zh/i.test(code)) return 'zh-CN';
    if (/^ja/i.test(code)) return 'ja';
    if (/^fr/i.test(code)) return 'fr';
    if (/^en/i.test(code)) return 'en';
  }
  return 'en';
}

export let lang = detect();

export function t(key, vars) {
  const text = TABLES[lang][key] ?? zhCN[key] ?? key;
  return vars ? text.replace(/\{(\w+)\}/g, (m, k) => vars[k] ?? m) : text;
}
export const spaced = code => code === 'en' || code === 'fr';      // 句子之间要空格的语言
export const has = key => key in TABLES[lang];

// 输入和语言都没变就不重画，免得打断正在操作的下拉框、丢掉键盘焦点
export function memo(draw) {
  let last;
  return (...deps) => {
    const key = JSON.stringify([lang, deps]);
    if (key !== last) { last = key; draw(...deps); }
  };
}

export function setLang(code) {
  lang = code;
  save('lang', code);
  applyStatic();
}

export function applyStatic() {
  document.documentElement.lang = lang;
  for (const e of document.querySelectorAll('[data-t]')) e.textContent = t(e.dataset.t);
  for (const e of document.querySelectorAll('[data-t-attr]')) {
    for (const pair of e.dataset.tAttr.split(',')) {
      const [attr, key] = pair.split(':');
      e.setAttribute(attr, t(key));
    }
  }
}
