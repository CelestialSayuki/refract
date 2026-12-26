// 按目标面积分块（power diagram）：每个模块一块碎片，面积跟着代码大小走
export function random(seed) {
  return () => {                                  // mulberry32：同样的数据每次裂得一样
    seed = seed + 0x6D2B79F5 | 0;
    let v = Math.imul(seed ^ seed >>> 15, 1 | seed);
    v ^= v + Math.imul(v ^ v >>> 7, 61 | v);
    return ((v ^ v >>> 14) >>> 0) / 4294967296;
  };
}
export const outline = a => [[.07 * a, 0], [.9 * a, .015], [a, .12], [.985 * a, .9], [.92 * a, 1], [.1 * a, .985], [0, .86], [.015 * a, .1]];      // 削了角的一块，宽 a 高 1

function measure(poly) {
  let area = 0, x = 0, y = 0;
  poly.forEach((p, i) => {
    const q = poly[(i + 1) % poly.length], k = p[0] * q[1] - q[0] * p[1];
    area += k; x += (p[0] + q[0]) * k; y += (p[1] + q[1]) * k;
  });
  return area ? { area: Math.abs(area / 2), c: [x / 3 / area, y / 3 / area] } : { area: 0, c: poly[0] };
}
function cell(sites, i, near, frame) {
  const a = sites[i];
  let poly = frame;
  for (const j of near) {
    const b = sites[j], dx = b.x - a.x, dy = b.y - a.y, gap = Math.hypot(dx, dy) || 1e-9;
    const reach = poly.reduce((m, p) => Math.max(m, Math.hypot(p[0] - a.x, p[1] - a.y)), 0);
    if ((gap * gap + a.w - b.w) / (2 * gap) >= reach) { if (gap > 3 * reach + .2) break; continue; }
    const c = (b.x ** 2 + b.y ** 2 - a.x ** 2 - a.y ** 2 + a.w - b.w) / 2, side = p => p[0] * dx + p[1] * dy - c;
    poly = poly.flatMap((p, k) => {
      const q = poly[(k + 1) % poly.length], u = side(p), v = side(q), t = u / (u - v);
      return [...u <= 0 ? [p] : [], ...(u <= 0) !== (v <= 0) ? [[p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t]] : []];
    });
    if (poly.length < 3) return null;
  }
  return poly;
}
// mods: [[名字, 字节数]]；start: {名字: [x, y]} 沿用上一张图的位置。返回 {名字: {poly, c}}
export function partition(mods, aspect, { start = {}, rounds = 60, seed = 7 } = {}) {
  const r = random(seed), frame = outline(aspect), size = mods.map(([, n]) => Math.sqrt(Math.max(n, 3000))), sum = size.reduce((a, b) => a + b, 0);
  const full = measure(frame).area, want = size.map(s => s / sum * full);
  const sites = mods.map(([name], i) => ({ x: start[name]?.[0] ?? aspect * (.08 + .84 * r()), y: start[name]?.[1] ?? .08 + .84 * r(), w: want[i] / 4 }));
  let polys = [];
  for (let round = 0; round < rounds; round++) {
    const near = sites.map((a, i) => sites.map((b, j) => [(a.x - b.x) ** 2 + (a.y - b.y) ** 2, j]).filter(([, j]) => j !== i).sort((p, q) => p[0] - q[0]));
    polys = sites.map((_, i) => cell(sites, i, near[i].map(n => n[1]), frame));
    if (round === rounds - 1) break;
    sites.forEach((s, i) => {
      const m = polys[i] && measure(polys[i]);
      if (m) [s.x, s.y] = m.c;
      const room = near[i][0]?.[0] ?? 1, scale = m ? Math.max(.8, Math.min(1.25, Math.sqrt(want[i] / m.area))) : 1.3;
      s.w = Math.max(1e-6, Math.min(room * .98, s.w * scale * scale));
    });
  }
  return Object.fromEntries(mods.map(([name], i) => [name, { poly: polys[i] ?? [], c: polys[i] ? measure(polys[i]).c : [sites[i].x, sites[i].y] }]));
}

// 多边形按同样的角度取半径，形状就能连续变过去
const RAYS = 36, WAYS = Array.from({ length: RAYS }, (_, i) => [Math.cos(i / RAYS * 2 * Math.PI), Math.sin(i / RAYS * 2 * Math.PI)]);
export function radii({ poly, c }) {
  return WAYS.map(([dx, dy]) => {
    let best = 0;
    poly.forEach((p, j) => {
      const q = poly[(j + 1) % poly.length], ex = q[0] - p[0], ey = q[1] - p[1], det = ex * dy - ey * dx;
      if (Math.abs(det) < 1e-12) return;
      const px = p[0] - c[0], py = p[1] - c[1], u = (dx * py - dy * px) / det;
      if (u >= -1e-6 && u <= 1 + 1e-6) best = Math.max(best, (ex * py - ey * px) / det);
    });
    return best;
  });
}
export const between = (a, b, t) => WAYS.map(([x, y], i) => { const r = a[i] + (b[i] - a[i]) * t; return [x * r, y * r]; });

// 算一张图要几百毫秒，放到后台线程；页面里 import 本文件的不受影响
if (typeof WorkerGlobalScope !== 'undefined') onmessage = ({ data: [id, ...args] }) => postMessage([id, partition(...args)]);
