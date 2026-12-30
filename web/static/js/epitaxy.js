// Epitaxy 在控制台里的一步：两份内核按真实模块裂成碎片，配对、归位，再把旧内核的驱动嵌进新内核。
// 数据都来自引擎（patches/lib/epitaxy/show.py），一次搬运一张卡片；出错时展开成报错。
import { between, outline, radii, random } from './crystal.js';
import { calm, h } from './dom.js';
import { t } from './i18n.js';

const num = n => (+n).toLocaleString('en-US'), short = name => name.split('.').at(-1);
// 引擎打印的进度行。别的行只收进明细
const LINES = [
  [/^ {2}(__\w+\.__\w+)\s+\d+\/\s*\d+\s+([\d.]+)%/, m => ({ k: 'data', name: m[1], n: +m[2] })],
  [/^字段布局：(\d+)/, m => ({ k: 'layout', n: +m[1] })],
  [/^ {2}(com\.\S+) 第 \d+ 轮：新定 ([1-9]\d*)/, m => ({ k: 'infer', name: m[1], n: +m[2] })],
  [/^ {4}(com\.\S+): 改写 (\d+)/, m => ({ k: 'graft', name: m[1], n: +m[2] })],
];
// 一步至少演多久（毫秒）；一次来很多个时压到 LIMIT 以内
const PACE = { open: 1100, aid: 500, match: 300, data: 100, layout: 300, infer: 55, strip: 160, add: 200, graft: 260 }, LIMIT = { strip: 4500, add: 4000, graft: 6000 };
const pace = e => e.instant ? 0 : Math.min(PACE[e.k] ?? 0, (LIMIT[e.k] ?? Infinity) / e.of);
const ASPECT = .95, FLIGHT = 1.3;                    // 一块飞多久（秒）：再赶也不缩短，只缩短出发的间隔

let worker, jobs = 0;
const pending = new Map();
function partition(...args) {
  if (!worker) {
    worker = new Worker('/js/crystal.js', { type: 'module' });
    worker.onmessage = ({ data: [id, result] }) => { pending.get(id)(result); pending.delete(id); };
  }
  return new Promise(done => { pending.set(++jobs, done); worker.postMessage([jobs, ...args]); });
}

const mix = (a, b, x) => a + (b - a) * x, clamp = x => Math.max(0, Math.min(1, x)), ease = x => x < .5 ? 4 * x ** 3 : 1 - (2 - 2 * x) ** 3 / 2;
const near = (v, to, step) => Math.abs(to - v) < .002 ? to : v + (to - v) * (1 - Math.exp(-step));
let ink = {};
function colors() {
  const css = getComputedStyle(document.documentElement), v = name => css.getPropertyValue(name).trim();
  ink = { text: v('--ink'), soft: v('--ink-3'), old: v('--rose'), now: v('--part-used'), extra: v('--part-keep'), err: v('--err'), pop: v('--pop'), latin: v('--latin'), mono: v('--mono') };
}

const cells = (mods, map, home) => new Map(mods.map(([name, size], i) => [name, { name, size, home, seat: map[name], shade: (i * .618) % 1, lit: 0, role: '' }]));

export class Epitaxy {
  constructor(grown) {
    const link = (key, onclick) => h('button', { type: 'button', class: 'link', onclick }, t('epi.' + key));
    this.step = h('span'); this.note = h('em'); this.canvas = h('canvas', { 'aria-hidden': 'true' }); this.raw = h('pre', { hidden: true }); this.why = h('pre', { class: 'why', hidden: true });
    this.again = link('replay', () => this.replay());
    this.again.hidden = true;
    this.el = h('div', { class: 'epi' }, h('div', { class: 'epihead' }, h('b', null, 'Epitaxy'), this.step, this.note, this.again,
      link('detail', () => { this.raw.hidden = !this.raw.hidden; })), this.why, h('div', { class: 'epibody' }, this.canvas), this.raw);
    this.g = this.canvas.getContext('2d');
    this.live = true; this.past = []; this.queue = []; this.maps = {}; this.cut = new Set(); this.wait = 0; this.last = 0;
    this.canvas.addEventListener('pointermove', e => { this.mouse = [e.offsetX, e.offsetY]; this.wake(); });
    this.canvas.addEventListener('pointerleave', () => { this.mouse = null; this.wake(); });
    new MutationObserver(() => { this.recolor = performance.now() + 1200; this.wake(); })       // 切深浅色有过渡，跟着重画到结束
      .observe(document.documentElement, { attributeFilter: ['data-theme'] });
    new ResizeObserver(() => { this.wake(); grown(); }).observe(this.el);
  }

  /* ---------- 进来的数据 ---------- */
  feed(text, instant) {
    if (text[0] === '\x04') {
      let e;
      try { e = JSON.parse(text.slice(1)); } catch { return; }
      this.event(e, instant);
    } else {
      this.raw.append(text + '\n');
      for (const [re, make] of LINES) {
        const m = text.match(re);
        if (m) return this.event(make(m), instant);
      }
    }
  }
  event(e, instant) {
    if (e.k === 'base' && this.aid) return;               // 底座就是 aid 说的那份，已经排好了
    this.past.push(e);
    if (e.k === 'open') this.first(e);
    if (e.k === 'plan') [this.carry, this.drop] = [e.carry, e.strip];
    if (e.k === 'aid') {
      this.aid = e;
      partition(e.src.mods, ASPECT).then(map => { this.maps.aid = map; this.wake(); });
    }
    if ((e.k === 'plan' || e.k === 'aid') && this.carry && this.aid) this.second({ strip: [...new Set([...this.aid.strip, ...this.drop])], extra: this.aid.extra });
    if (e.k === 'base') this.second(e);
    if (e.k === 'done' || e.k === 'fail') this.live = false;
    this.enqueue(e, instant || calm());
    this.wake();
  }
  enqueue(e, instant) {
    if (e.k === 'cut') {
      if (!this.cut.has(e.name)) this.queue.push({ ...e, k: 'strip', instant });
      this.cut.add(e.name);
    } else if (e.k === 'base' || e.k === 'aid' || e.k === 'plan') {
      if (e.k === 'aid') this.queue.push({ ...e, instant, of: 1 });
      const strip = (e.k === 'aid' ? [...e.strip, ...this.drop ?? []] : e.strip).filter(name => !this.cut.has(name));
      strip.forEach(name => { this.cut.add(name); this.queue.push({ k: 'strip', name, instant, of: strip.length }); });
    } else this.queue.push({ ...e, instant, of: (e.k === 'add' ? this.aid?.extra : this.carry)?.length ?? 1 });
  }
  // 阶段结束了还没演完：要么被停了，要么没来得及说就没了
  end() {
    if (this.live) this.event({ k: 'stop' }, true);
  }
  async first(e) {
    this.data = e;
    const seat = mods => partition(mods, ASPECT);
    [this.maps.old, this.maps.now] = await Promise.all([seat(e.old.mods), seat(e.new.mods)]);
    this.fresh();
  }
  // 真正的成品：剥掉旧的、加上先搬进来的和这次要搬的，重新排一张（窄的给嫁接时用，宽的给合拢后用）
  async second({ strip, extra }) {
    const size = Object.fromEntries(this.data.old.mods), gone = new Set(strip), carry = (this.carry ?? []).filter(b => size[b]);
    const mods = [...this.data.new.mods.filter(([b]) => !gone.has(b)), ...extra, ...carry.map(b => ['+' + b, size[b]])];
    while (!this.maps.now) await new Promise(done => setTimeout(done, 30));
    const seats = strip.map(b => this.maps.now[b]?.c).filter(Boolean), start = Object.fromEntries(Object.entries(this.maps.now).map(([b, v]) => [b, v.c])), r = random(5);
    [...carry].sort((a, b) => size[b] - size[a]).forEach((b, i) => {
      const at = seats[i % (seats.length || 1)] ?? [ASPECT * .3, .5];
      start['+' + b] = [clamp(at[0] / ASPECT + (r() - .5) * .08) * ASPECT, clamp(at[1] + (r() - .5) * .08)];
    });
    const mid = await partition(mods, ASPECT, { start, rounds: 45 });
    const box = this.canvas.getBoundingClientRect(), wide = Math.max(1, Math.min(2.7, box.width * .9 / Math.max(1, box.height - 78)));
    const last = await partition(mods, wide, { start: Object.fromEntries(Object.entries(mid).map(([b, v]) => [b, [v.c[0] / ASPECT * wide, v.c[1]]])), rounds: 45 });
    this.extra = new Set(extra.map(([b]) => b));
    Object.assign(this.maps, { mid, last, wide });
    this.wake();
  }

  /* ---------- 场景 ---------- */
  fresh() {
    const { old, new: now, same } = this.data;
    const s = this.scene = { old: cells(old.mods, this.maps.old, 'old'), now: cells(now.mods, this.maps.now, 'now'), aid: new Map(), aside: 0, docked: new Map(), threads: [], falling: [], flying: [], rings: [],
      crack: 0, cracked: false, settle: 0, settling: false, join: 0, joining: false, mark: 0, count: 0, countTo: 0, edits: 0, moved: 0, dim: 1, sweep: -1, broken: 0, k: '' };
    const r = random(old.mods.length);
    s.pairs = [...s.old.values()].map(a => [a, s.now.get(same[a.name] ?? a.name)]).filter(p => p[1]).map(p => [r(), ...p]).sort((a, b) => a[0] - b[0]);
    this.wake();
  }
  replay() {
    this.fresh();
    this.queue = []; this.cut.clear(); this.wait = 600; this.replaying = true; this.last = performance.now();
    this.past.forEach(e => this.enqueue(e, false));
    this.again.hidden = true;
    this.say('', '');
  }
  say(step, note) { this.step.textContent = step; this.note.textContent = note; }

  link(count, instant) {
    for (const [phase, a, b] of this.scene.pairs.splice(0, count)) this.scene.threads.push({ a, b, phase, t: instant ? 1 : -phase * .6 });
  }
  // 数据没齐就先等：返回 false 不出队
  ready(e) {
    const s = this.scene;
    if (e.k === 'open' || e.k === 'stop' || e.k === 'fail') return true;
    if (!e.instant && s.crack < 1) return false;
    if (e.k === 'strip') return true;
    if (e.k === 'aid') return !!this.maps.aid;
    if (e.k === 'add' && !e.instant && s.aside < 1) return false;
    if (e.k === 'add' || e.k === 'graft') return !!this.maps.last;
    return e.k !== 'done' || !s.flying.length && !s.falling.length && !!this.maps.last;
  }
  play(e) {
    const s = this.scene, now = e.instant;
    s.k = e.k;
    s.cracked = true;
    if (now) s.crack = 1;
    if (e.k === 'open') return this.say(t('epi.pair'), `${e.old.mods.length} + ${e.new.mods.length}`);
    if (e.k === 'match') {
      s.countTo = e.n;
      if (now) s.count = e.n;
      this.link(9, now);
    } else if (e.k !== 'stop' && e.k !== 'fail') this.link(s.pairs.length, now);
    if (e.k === 'aid') {                                    // 另一份来源从右边进来，底座让到中间
      s.aid = cells(e.src.mods, this.maps.aid, 'aid');
      if (now) s.aside = 1;
      for (const a of s.aid.values()) {
        const b = s.now.get(e.same[a.name] ?? a.name);
        if (b) s.threads.push({ a, b, phase: a.shade, t: now ? 1 : -1 - a.shade * .6 });
      }
      return this.say(t('epi.aid'), `${e.src.version}  ${e.src.board}`);
    }
    if (e.k === 'data') s.now.forEach(c => { if (c.shade < e.n / 100) c.lit = Math.max(c.lit, .4 * c.shade); });
    if (e.k === 'infer') this.source(e.name, .45 + e.n / 60);
    if (e.k === 'strip') {
      const cell = s.now.get(e.name);
      if (cell) {
        if (!now) s.falling.push({ ...cell, from: cell, t: 0, spin: (cell.shade - .5) * 3 });
        cell.role = 'hole';
      }
    }
    if (e.k === 'add' || e.k === 'graft') {
      const add = e.k === 'add', key = add ? e.name : '+' + e.name, from = add ? s.aid.get(e.name) : this.source(e.name, 0);
      s.settling = true;
      if (now) s.settle = 1;
      if (e.why) {
        if (from) from.role = 'missed';
        return this.say(t('epi.miss'), `${short(e.name)}  ${e.why.split('\n')[0]}`);
      }
      s.edits += e.n; s.moved++;
      if (from) from.role = 'gone';
      if (this.maps.mid[key]) {
        const to = { name: e.name, key, size: from?.size ?? 0, shade: from?.shade ?? .5, lit: now ? 0 : 1, role: add ? 'add' : 'dock' };
        if (now || !from) this.dock(to, now);
        else s.flying.push({ from, to, n: e.n, t: 0, bend: from.shade - .5 });
      }
    }
    if (e.k === 'done') {
      s.joining = s.settling = true;
      if (now) s.join = s.settle = s.mark = 1;
      this.again.hidden = false;
      return this.say(t('epi.done'), t('epi.sum', { k: s.moved, n: num(s.edits) }));
    }
    if (e.k === 'fail' || e.k === 'stop') {
      this.say(t('epi.' + e.k), '');
      this.el.classList.add('bad');
      this.why.textContent = (e.why ?? '').trim();
      s.broken = 1;
      const open = () => { this.why.hidden = !this.why.textContent; this.raw.hidden = !this.why.hidden; this.el.classList.add('open'); };
      return now ? open() : setTimeout(open, 1100);             // 先看见碎，再换成报错
    }
    this.say(t('epi.' + e.k), [e.name && (e.k === 'data' ? e.name : short(e.name)), e.k === 'data' ? e.n + '%' : e.n != null && (e.k === 'infer' ? '+' : '') + num(e.n)].filter(Boolean).join('  '));
  }
  source(name, lit) {
    const cell = this.scene.old.get(name);
    if (cell) { cell.role ||= 'native'; cell.lit = Math.max(cell.lit, Math.min(1, lit)); }
    return cell;
  }
  dock(cell, quiet) {
    this.scene.docked.set(cell.key, cell);
    if (!quiet) this.scene.rings.push({ cell, t: 0 });
  }

  /* ---------- 时间 ---------- */
  wake() { this.frame ??= requestAnimationFrame(now => this.tick(now)); }
  tick(now) {
    this.frame = null;
    if (!this.scene || !this.el.isConnected) return;
    if (this.last && now - this.last > 1000) this.queue.forEach(e => { e.instant ||= e.k !== 'done'; });       // 页面刚回到前台：这段时间攒下的直接到位
    const more = this.advance(Math.min(.05, (now - this.last) / 1000 || .016));
    this.last = now;
    const box = this.canvas.getBoundingClientRect(), dpr = devicePixelRatio || 1;
    if (box.width && box.height) {
      const w = Math.round(box.width * dpr), hh = Math.round(box.height * dpr);
      if (this.canvas.width !== w || this.canvas.height !== hh) Object.assign(this.canvas, { width: w, height: hh });
      [this.W, this.H] = [box.width, box.height];
      this.g.setTransform(dpr, 0, 0, dpr, 0, 0);
      colors();
      this.draw(now);
    }
    if (more || now < this.recolor) this.wake();
  }
  advance(dt) {
    const hurry = this.replaying ? 1 : Math.max(1, Math.min(2, this.queue.reduce((sum, e) => sum + pace(e), 0) / 600));      // 落后越多，一个接一个出发得越密
    const s = this.scene, run = (list, rate, end) => list.filter(x => (x.t += dt * rate) < 1 || end?.(x));
    if (s.cracked) s.crack = Math.min(1, s.crack + dt * .8);
    if (s.aid.size) s.aside = Math.min(1, s.aside + dt * .8);
    if (s.settling) s.settle = near(s.settle, 1, dt * 2.4);
    s.count = Math.abs(s.countTo - s.count) < 1 ? s.countTo : near(s.count, s.countTo, dt * 7);
    s.dim = near(s.dim, s.k === 'open' || s.k === 'match' ? 1 : s.k === 'data' || s.k === 'layout' ? .5 : .16, dt * 3);
    for (const list of [s.old, s.aid, s.now, s.docked]) for (const c of list.values()) c.lit = near(c.lit, 0, dt * 1.8);
    for (const th of s.threads) th.t = Math.min(1, th.t + dt * 1.5);
    s.falling = run(s.falling, 1);
    s.flying = run(s.flying, 1 / FLIGHT, f => this.dock(f.to));
    s.rings = run(s.rings, 1.7);
    if (s.joining && !s.flying.length) {
      const before = s.join;
      s.join = near(s.join, 1, dt * 2.6);
      if (before < .9 && s.join >= .9) s.sweep = -.2;
    }
    if (s.join >= .98) s.mark = Math.min(1, s.mark + dt * .7);
    if (s.sweep > -1) { s.sweep += dt * .8; if (s.sweep > 1.3) s.sweep = -1; }
    this.wait -= dt * 1000 * hurry;
    while (this.queue.length && (this.queue[0].instant || this.wait <= 0) && this.ready(this.queue[0])) {
      const e = this.queue.shift();
      this.play(e);
      this.wait = pace(e);
    }
    return this.live || this.queue.length || s.joining && (s.join < 1 || s.mark < 1 || s.sweep > -1) || s.rings.length || s.flying.length || s.falling.length;
  }

  /* ---------- 画 ---------- */
  // 一块晶体放在哪：按图自己的宽高比等比缩放
  frameOf(which) {
    const aspect = which === 'last' ? this.maps.wide : ASPECT, aside = ease(this.scene.aside), most = this.W * (which === 'last' ? .92 : mix(.36, .265, aside)), k = Math.min(this.H - 78, most / aspect);
    const x = which === 'last' ? this.W / 2 : this.W * (which === 'old' ? mix(.23, .17, aside) : which === 'aid' ? mix(1.2, .83, aside) : mix(.77, .5, aside));
    return { x: x - aspect * k / 2, y: 46 + (this.H - 60 - k) / 2, k, aspect };
  }
  place(seat, box, spread) {
    const mid = [box.aspect / 2, .5], c = seat.c;
    return { x: box.x + (c[0] + (c[0] - mid[0]) * spread) * box.k, y: box.y + (c[1] + (c[1] - mid[1]) * spread) * box.k, k: box.k };
  }
  // 碎片此刻的位置和形状；没有图上的位置时返回 null
  geometry(cell, isOld) {
    const s = this.scene, c = cell.seat?.c ?? [0, .5], aid = isOld && cell.home === 'aid', far = Math.min(...(aid ? [0] : isOld ? [ASPECT] : s.aid.size ? [0, ASPECT] : [0]).map(x => Math.hypot(c[0] - x, c[1] - .5)));
    const open = ease(clamp((aid ? s.aside : s.crack) * 2.2 - far)) * (isOld ? 1 : 1 - s.join) + s.broken * .5 * (cell.shade ?? 0), spread = .13 * open;      // 从朝向对方的一侧裂开
    const whole = (seat, name) => ({ ...this.place(seat, this.frameOf(name), spread), pts: seat.poly.map(p => [p[0] - seat.c[0], p[1] - seat.c[1]]), rays: () => seat.rays ??= radii(seat) });
    const key = cell.key ?? cell.name, chain = isOld ? [[cell.seat, cell.home]] : [[cell.seat, 'now', 0], [this.maps.mid?.[key], 'mid', s.settle], [this.maps.last?.[key], 'last', s.join]];
    let at = null;
    for (const [seat, name, t = 1] of chain) {
      if (!seat || at && !t) continue;
      const to = whole(seat, name);
      if (!at || t >= 1) at = to;
      else {
        const from = at, k = mix(from.k, to.k, t), points = between(from.rays(), to.rays(), t);
        at = { x: mix(from.x, to.x, t), y: mix(from.y, to.y, t), k, pts: points, rays: () => from.rays().map((r, i) => mix(r, to.rays()[i], t)) };
      }
    }
    if (!at) return null;
    const shrink = at.k * (1 - .06 * open);
    return { x: at.x, y: at.y, open, scale: at.k, rays: at.rays, pts: at.pts.map(p => [p[0] * shrink, p[1] * shrink]) };
  }
  trace(pts, x, y, spin = 0) {
    const c = Math.cos(spin), s = Math.sin(spin);
    this.g.beginPath();
    for (const [px, py] of pts) this.g.lineTo(x + px * c - py * s, y + px * s + py * c);
    this.g.closePath();
  }
  paint(color, fill, line, alpha = 1) {
    const g = this.g;
    g.fillStyle = g.strokeStyle = color;
    g.globalAlpha = fill * alpha; g.fill();
    g.globalAlpha = Math.min(1, line) * alpha; g.lineWidth = 1; g.stroke();
  }
  text(text, x, y, color, alpha, font = `11px ${ink.mono}`) {
    const g = this.g;
    g.font = font; g.textAlign = 'center'; g.fillStyle = color; g.globalAlpha = alpha;
    const half = g.measureText(text).width / 2;
    g.fillText(text, Math.max(half + 6, Math.min(this.W - half - 6, x)), y);
  }
  // 机型。mark：成品已经是老设备的内核了，斜线划掉底座的机型，旁边写上老设备的
  board(name, x, y, alpha, mark) {
    const g = this.g, font = `10px ${ink.mono}`, mine = this.data.old.board, cut = mine && mine !== name ? ease(clamp(mark * 2.2)) : 0, up = ease(clamp(mark * 2.2 - 1.2));
    this.text(name, x, y, ink.soft, alpha * (1 - .45 * cut), font);
    if (!cut) return;
    const half = g.measureText(name).width / 2, [x0, y0, x1, y1] = [x - half - 3, y + 2.5, x + half + 3, y - 9.5];
    g.beginPath(); g.moveTo(x0, y0); g.lineTo(mix(x0, x1, cut), mix(y0, y1, cut));
    g.strokeStyle = ink.old; g.lineWidth = 1.4; g.lineCap = 'round'; g.globalAlpha = alpha; g.stroke(); g.lineCap = 'butt';
    if (up) this.text(mine, x + half + 9 + g.measureText(mine).width / 2, y + 7 * (1 - up), ink.old, alpha * up, font);
  }
  draw(now) {
    const { g, W, H, scene: s } = this, away = 1 - s.join, latin = size => `italic 500 ${size}px ${ink.latin}`;
    let under = null;
    g.clearRect(0, 0, W, H);
    for (const th of s.threads) {
      if (th.t <= 0 || away < .01) continue;
      const a = this.geometry(th.a, true), b = th.b.role !== 'hole' && this.geometry(th.b, false), e = ease(clamp(th.t));
      if (!a || !b) continue;
      const m = (a.x + b.x) / 2, at = u => { const v = 1 - u; return [v ** 3 * a.x + 3 * v * u * m + u ** 3 * b.x, v * v * (v + 3 * u) * a.y + u * u * (u + 3 * v) * b.y]; };
      g.beginPath();
      for (let i = 0; i <= 18; i++) g.lineTo(...at(e * i / 18));
      const hue = g.createLinearGradient(a.x, 0, b.x, 0);
      hue.addColorStop(0, th.a.home === 'aid' ? ink.extra : ink.old); hue.addColorStop(1, ink.now);
      g.strokeStyle = hue; g.lineWidth = .8; g.globalAlpha = .32 * s.dim * away; g.stroke();
      const [px, py] = at((now / 2600 + th.phase) % 1 * e);
      g.fillStyle = ink.text; g.globalAlpha = .6 * s.dim * away;
      g.beginPath(); g.arc(px, py, 1.1, 0, 7); g.fill();
    }
    const solid = (which, color) => {                       // 还没裂开：只有外形
      const f = this.frameOf(which);
      this.trace(outline(ASPECT).map(p => [p[0] * f.k, p[1] * f.k]), f.x, f.y);
      this.paint(color, 0, .5 * clamp(1 - s.crack * 2));
    };
    if (s.crack < .5) { solid('old', ink.old); solid('now', ink.now); }
    if (s.aid.size && s.aside < .5) solid('aid', ink.extra);
    const shard = (cell, isOld) => {
      const alpha = isOld ? away : 1, p = alpha > .01 && this.geometry(cell, isOld);
      if (!p) return;
      this.trace(p.pts, p.x, p.y);
      if (cell.role === 'gone' || cell.role === 'hole') {
        if (cell.role === 'hole' && s.settle >= 1) return;
        g.setLineDash([2, 4]); this.paint(ink.soft, 0, .35 * (isOld ? 1 : 1 - s.settle), alpha); g.setLineDash([]);
        return;
      }
      if (this.mouse && g.isPointInPath(this.mouse[0] * (devicePixelRatio || 1), this.mouse[1] * (devicePixelRatio || 1))) under = cell;
      const own = cell.role === 'native' || cell.role === 'dock', color = s.broken || cell.role === 'missed' ? ink.err : own || isOld ? (cell.home === 'aid' ? ink.extra : ink.old) : this.extra?.has(cell.name) ? ink.extra : ink.now;
      const wave = s.sweep >= 0 && !isOld ? Math.max(0, 1 - Math.abs((p.x / W) * .8 + (p.y / H) * .2 - s.sweep) * 6) * .45 : 0, edge = isOld ? clamp(p.open * 4) : clamp(p.open * 4 + s.join);
      this.paint(color, (own ? .3 : .05) + cell.shade * .1 + cell.lit * .5 + wave + (under === cell ? .2 : 0), ((own ? .85 : .38) + cell.lit * .5) * edge, alpha);
      if (!isOld && s.join > .6) {
        const name = short(cell.name).replace(/^Apple(?=[A-Z])/, ''), xs = p.pts.map(q => q[0]), room = Math.max(...xs) - Math.min(...xs);
        g.font = `10px ${ink.mono}`;
        if (g.measureText(name).width < room * .86) this.text(name, p.x, p.y + 3, own ? ink.text : ink.soft, clamp((s.join - .6) * 2.5), g.font);
      }
    };
    s.old.forEach(c => shard(c, true));
    s.aid.forEach(c => shard(c, true));
    s.now.forEach(c => shard(c, false));
    if (!this.aid && this.extra?.size && s.settle > 0) for (const b of this.extra) shard(s.docked.get(b) ?? s.docked.set(b, { name: b, key: b, size: 0, shade: .4, lit: .6, role: '' }).get(b), false);
    s.docked.forEach(c => { if (c.role) shard(c, false); });
    for (const f of s.falling) {
      const p = this.geometry(f, false);
      if (!p) continue;
      this.trace(p.pts, p.x + 26 * f.t, p.y + 420 * f.t * f.t - 40 * f.t, f.spin * f.t); this.paint(ink.now, .3, .8, 1 - f.t);
      this.text(short(f.name), p.x + 26 * f.t, p.y + 420 * f.t * f.t - 40 * f.t - 16, ink.soft, 1 - f.t);
    }
    for (const f of s.flying) {
      const a = this.geometry(f.from, true), b = this.geometry(f.to, false), e = ease(f.t), arch = Math.sin(Math.PI * e), color = f.to.role === 'add' ? ink.extra : ink.old, grow = mix(a.scale, b.scale, e) * (1 + arch * .5);
      const pts = between(a.rays(), b.rays(), e).map(p => [p[0] * grow, p[1] * grow]), x = mix(a.x, b.x, e), y = mix(a.y, b.y, e) + arch * f.bend * H * .5;
      g.shadowColor = color; g.shadowBlur = 22 * arch;
      this.trace(pts, x, y); this.paint(color, .55 + .3 * arch, 1);
      g.shadowBlur = 0;
      const half = Math.max(...pts.map(q => q[1])), shown = clamp(arch * 2);
      this.text(short(f.to.name), x, y - half - 8, ink.text, shown);
      if (f.n) this.text(t('epi.edits', { n: num(Math.round(f.n * clamp(e * 1.6))) }), x, y + half + 14, color, shown, `10px ${ink.mono}`);      // 改写就发生在路上
    }
    for (const r of s.rings) {
      const p = this.geometry(r.cell, false), k = 1 + r.t * .9;
      this.trace(p.pts.map(q => [q[0] * k, q[1] * k]), p.x, p.y);
      g.strokeStyle = r.cell.role === 'add' ? ink.extra : ink.old; g.lineWidth = 1.5; g.globalAlpha = (1 - r.t) * .8; g.stroke();
    }
    // 版本号：裂开前在正中，裂开后让到上面
    const up = ease(clamp(s.crack * 1.6)), lift = 12 + .065 * up * away * this.frameOf('now').k;
    for (const [side, which, color, alpha] of [[this.data.old, 'old', ink.old, away], [this.data.new, 'now', ink.now, 1], ...(s.aid.size ? [[this.aid.src, 'aid', ink.extra, away]] : [])]) {
      const f = this.frameOf(which), end = which === 'now' && this.maps.last ? this.frameOf('last') : f, x = mix(f.x + ASPECT * f.k / 2, W / 2, which === 'now' ? s.join : 0), top = mix(f.y, end.y, which === 'now' ? s.join : 0);
      this.text(side.version, x, mix(f.y + f.k / 2 + 14, top - lift, up), color, alpha, latin(mix(42, 24, up)));
      if (up > .5) this.board(side.board, x + g.measureText(side.version).width / 2 + 26, top - lift - 1, alpha * (up - .5) * 2, which === 'now' ? s.mark : 0);
    }
    if (s.count > 0) this.text(num(Math.round(s.count)), W * mix(.5, .335, ease(s.aside)), H / 2 + 8, ink.text, .92 * away * clamp((s.dim - .2) * 2), latin(W < 560 ? 24 : 34));
    if (under && this.mouse) {
      const label = under.name + (under.size ? `  ${num(Math.ceil(under.size / 1024))} KB` : ''), [mx, my] = this.mouse;
      g.font = `11px ${ink.mono}`;
      const w = g.measureText(label).width + 16, x = Math.min(W - w - 4, Math.max(4, mx - w / 2)), y = my > 40 ? my - 32 : my + 18;
      g.globalAlpha = .96; g.fillStyle = ink.pop; g.beginPath(); g.roundRect(x, y, w, 22, 6); g.fill();
      this.text(label, x + w / 2, y + 15, ink.text, 1);
    }
    g.globalAlpha = 1;
  }
}
