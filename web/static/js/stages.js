// 步骤表
import { has, t } from './i18n.js';

// tag：右侧标记；confirm：执行前确认（edit 改设备，wipe 清空写盘）；ready：确认时提醒的设备状态
const STAGES = {
  init: { num: '1' },
  ramdisk: { num: '2' },
  'extract-im4m': { num: '3', tag: 'must' },
  volumes: { num: '4', tag: 'edit', confirm: 'edit', ready: 'ready.ramdisk' },
  rootfs: { num: '5', tag: 'sudo', confirm: 'wipe', ready: 'ready.ramdisk' },
  'patch-rootfs': { num: '6', tag: 'edit', confirm: 'edit', ready: 'ready.ramdisk' },
  build: { num: '7' },
  boot: { num: '8' },
  all: { num: 'A', tag: 'sudo', confirm: 'wipe', ready: 'ready.dfu' },
};
// 只有 Linux 写盘要 sudo；别的系统上和其他改设备的步骤一样标记
if (!document.querySelector('meta[name=refract-sudo]').content)
  for (const m of Object.values(STAGES)) if (m.tag === 'sudo') m.tag = 'edit';
export const FLOW = Object.keys(STAGES).filter(id => id !== 'all');
export const QUERIES = ['status', 'list'];
export const SYSTEM_STAGES = new Set(['volumes', 'rootfs', 'patch-rootfs', 'all', 'build', 'boot']);   // 作用于某个系统
export const FEATURE_STAGES = new Set(['build', 'boot', 'patch-rootfs', 'all', 'list']);               // 用到 feature 选择

export const meta = id => STAGES[id] || {};
export const info = (id, field) => has(`stage.${id}.${field}`) ? t(`stage.${id}.${field}`) : '';
export const nextStage = id => FLOW[FLOW.indexOf(id) + 1];

// 步骤名；设备操作（vol.identify 这类）直接是文案的键
export const title = id => info(id, 'short') || t(id);
export const label = id => info(id, 'label') || title(id);
export const sequence = ids => ids.map(id => meta(id).num).join(' → ');
