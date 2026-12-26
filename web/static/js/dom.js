// 小工具：取元素、造元素、图标、本地存储
export const $ = id => document.getElementById(id);

export function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'class') e.className = v;
    else if (k in e && typeof v !== 'string') e[k] = v;      // checked、disabled 等布尔属性
    else e.setAttribute(k, v);
  }
  e.append(...kids.flat().filter(x => x != null && x !== false));
  return e;
}

export function icon(name) {
  const box = document.createElement('template');
  box.innerHTML = `<svg class="ic" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  return box.content.firstChild;
}

export const btn = (text, onclick, { disabled = false, title, cls = 'btn' } = {}) =>
  h('button', { type: 'button', class: cls, onclick, disabled, title }, text);

export const setText = (id, text) => { if ($(id).textContent !== text) $(id).textContent = text; };
export const join = (...parts) => parts.flat().filter(Boolean).join(' · ');

export const saved = key => localStorage.getItem('refract-' + key) || '';
export const save = (key, value) => localStorage.setItem('refract-' + key, value);

export const narrow = () => matchMedia('(max-width:999px)').matches;
export const calm = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
