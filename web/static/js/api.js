// 请求后端。预料之中的失败由后端以 {ok:false, reason|error} 返回；连不上才抛错。
import { ask } from './dialogs.js';
import { t } from './i18n.js';

const TOKEN = document.querySelector('meta[name=refract-token]').content;

const pending = new Set();
export const settled = () => Promise.allSettled(pending);

export function api(url, body) {
  const request = send(url, body);
  // 不等的：清点缓存要一秒左右，先用上次的结果；关于页的内容没在看就不急
  if (url !== '/api/cache' && !(url === '/api/about' && location.hash !== '#about')) {
    pending.add(request);
    request.catch(() => {}).then(() => pending.delete(request));
  }
  return request;
}

async function send(url, body) {
  let r;
  try {
    r = await fetch(url, body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Refract-Token': TOKEN },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error(t('net.down'));
  }
  if (r.status === 403) location.reload();      // 服务重启过，token 换了
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

// 需要 root 的操作：后端要密码时弹窗；验证过的密码只留在本页内存里，刷新即失效
let password;
export async function apiRoot(url, body, what) {
  for (let error = ''; ;) {
    const r = await api(url, { ...body, password });
    if (r.reason !== 'need-sudo' && r.reason !== 'bad-password') return r;
    if (r.reason === 'bad-password') error = t('pw.bad');
    password = await ask({ title: t('pw.title'), note: t('pw.note', { what }), go: t('pw.go'), error,
      input: { label: t('pw.label'), type: 'password', autocomplete: 'current-password' } }) ?? undefined;
    if (password === undefined) return { ok: false, reason: 'cancelled' };
  }
}
