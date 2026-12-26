// 页面状态。改完调 render()，各视图按状态重画自己那一块。
import { saved } from './dom.js';

export const S = {
  online: true,
  device: undefined,      // undefined = 还没问到，null = 没连设备
  deviceName: '',
  unsupported: '',       // 连着但不支持的机型
  vs: null,               // /api/slots：系统、分区、版本
  sys: '',                // 当前系统编号，或 new:<版本>（还没建的新系统）
  bootNative: false,      // 启动那一步选了原机系统
  selected: '',           // 正在看的步骤
  feats: { ready: false, msg: 'feat.loading' },
  notice: null,           // {key, vars, detail, log}

  // 运行状态全部从日志推导，刷新页面后也能恢复
  active: '', sub: '', subN: 0, pct: 0, startedAt: 0,
  pending: false, stopping: false, error: '',
  last: null,             // {stage, code, kind}
  results: {},            // 步骤 → run | ok | fail | stop

  queue: null,            // 自定义管线：{stages, i}
  opt: { noid: false, keep: false, exp: !!saved('exp'),
         llbMode: saved('llbmode') === 'restore' ? 'restore' : '' },   // 默认进 DFU 只供调试，不跨会话沿用
};

const views = [];
export const onRender = fn => views.push(fn);
export const render = () => views.forEach(fn => fn());
export const isBusy = () => S.pending || !!S.active || !S.online || !S.device || !S.vs;

export function notice(key, vars, more) {
  S.notice = key ? { key, vars, ...more } : null;
  render();
}
