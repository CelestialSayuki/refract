"""生成全屏 Refract 开机图（本目录的 PNG）。改了设计后在仓库根运行 python3 core/boot_art/render.py。

照 celestialsayuki.com 的 Refract 页面，昼夜各一套（夜间的文件名带 -dark）：昼间是阴天天光和玫瑰花瓣，夜间是暗云和雨丝；
都漂着玻璃碎片，一束白光从左边射进碎晶，折成四条色带出去，下面是 Cormorant Italic 字标。光束和色带的角度、颜色、浓淡取自那页的 refract.js，
crystal.webp 就是那页的碎晶图。iOS / iPadOS 用竖版，macOS 用按横屏单独排的版（和网页桌面端一样的构图）。
全程浮点合成，最后用 8×8 有序抖动量化到 8 位：消色带，又能让 iBoot 的 LZSS 压得动（随机噪声压不动）。
wordmark.txt 是 “Refract” 的字形路径，取自 Cormorant Italic（字重 400），
Copyright 2015 The Cormorant Project Authors，SIL Open Font License 1.1（https://openfontlicense.org）。
"""
import os
import re

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
SS = 4    # 超采样倍数
# 文件名 -> (宽, 高, 单位尺度)：尺度按屏幕物理尺寸定（iPhone 6 = 1）；2048x1536 是 macOS 的横版
SIZES = {"750x1334": (750, 1334, 1.0), "1080x1920": (1080, 1920, 1.42),
         "1536x2048": (1536, 2048, 1.7), "2048x1536": (2048, 1536, 1.7)}
# 网页配色
DAY = {"sky": ((181, 196, 216), (225, 230, 237), (244, 234, 229)), "ink": ((31, 38, 51), (58, 68, 94)),
       "bands": ((236, 120, 152), (238, 166, 88), (72, 184, 164), (116, 136, 234))}
NIGHT = {"sky": ((8, 12, 22), (19, 27, 44), (34, 45, 70)), "ink": ((244, 247, 255), (196, 208, 232)),
         "bands": ((255, 150, 180), (255, 208, 150), (140, 232, 214), (160, 178, 255))}
SHADE, WHITE, GLOW = (163, 178, 200), (255, 255, 255), (255, 240, 225)
NIGHT_CLOUD, NIGHT_SHADE, NIGHT_GLOW, RAIN = (70, 86, 122), (5, 8, 15), (116, 153, 220), (159, 188, 240)
# refract.js 的开场光：碎晶图里光打中的位置（占边长）、入射角、色带中线与各条偏角、半宽
HIT = (612 / 1254, 642 / 1254)
IN, BASE, OFFS, HALF = 6.7, 13.7, (-7.5, -2.5, 2.5, 7.5), 1.7


def mask(size, polys, offset):
    """多边形（像素坐标）→ 抗锯齿覆盖率。逐扫描线按非零环绕数填充：字形里重叠、自交的笔画不挖洞，
    反向的内圈才是洞。"""
    w, h = size[0] * SS, size[1] * SS
    delta = np.zeros((h, w + 1), np.int16)
    for poly in polys:
        pts = (np.array(poly) - offset) * SS
        for (x0, y0), (x1, y1) in zip(pts, np.roll(pts, -1, axis=0)):
            lo, hi = sorted((y0, y1))
            rows = np.arange(max(int(np.ceil(lo - 0.5)), 0), min(int(np.ceil(hi - 0.5)), h))
            if rows.size:
                x = x0 + (rows + 0.5 - y0) * (x1 - x0) / (y1 - y0)
                np.add.at(delta, (rows, np.clip(np.ceil(x - 0.5).astype(int), 0, w)), 1 if y1 > y0 else -1)
    inside = np.cumsum(delta, axis=1)[:, :w] != 0
    return inside.reshape(size[1], SS, size[0], SS).mean((1, 3), dtype=np.float32)


def paint(img, polys, c0, c1, alpha=1.0, axis=1):
    pts = np.array([p for poly in polys for p in poly])
    lo = np.maximum(np.floor(pts.min(0)).astype(int) - 1, 0)
    hi = np.minimum(np.ceil(pts.max(0)).astype(int) + 1, (img.shape[1], img.shape[0]))
    w, h = hi - lo
    cov = mask((int(w), int(h)), polys, lo)[..., None] * alpha
    yy, xx = np.mgrid[lo[1]:hi[1], lo[0]:hi[0]]
    v = (yy, xx)[1 - axis]
    t = np.clip((v - pts[:, axis].min()) / max(np.ptp(pts[:, axis]), 1), 0, 1)[..., None]
    color = np.array(c0, np.float32) * (1 - t) + np.array(c1, np.float32) * t
    part = img[lo[1]:hi[1], lo[0]:hi[0]]
    part += (color - part) * cov


def over(img, color, alpha):
    """把纯色按逐像素不透明度叠上去。"""
    img += (np.asarray(color, np.float32) - img) * np.clip(alpha, 0, 1)[..., None]


def add(img, color, alpha):
    """发光：把颜色加上去（夜间的光）。"""
    img += np.asarray(color, np.float32) * np.clip(alpha, 0, 1)[..., None]


def value_noise(shape, cell, rng):
    """双线性（smoothstep）插值的值噪声，cell 为 (x, y) 格子像素数。"""
    h, w = shape
    y, x = np.arange(h, dtype=np.float32) / cell[1], np.arange(w, dtype=np.float32) / cell[0]
    grid = rng.random((int(y[-1]) + 2, int(x[-1]) + 2), np.float32)
    iy, ix = y.astype(int), x.astype(int)
    fy, fx = ((v - v.astype(int)) ** 2 * (3 - 2 * (v - v.astype(int))) for v in (y, x))
    top = grid[iy][:, ix] * (1 - fx) + grid[iy][:, ix + 1] * fx
    low = grid[iy + 1][:, ix] * (1 - fx) + grid[iy + 1][:, ix + 1] * fx
    return top * (1 - fy[:, None]) + low * fy[:, None]


def sky(width, height, s, night):
    """渐变天空、淡云（域扭曲的分形噪声，左上受光）、左上来的微光与光线。"""
    top, mid, bottom = (NIGHT if night else DAY)["sky"]
    rng = np.random.default_rng(0x5A7A)
    t = (np.arange(height, dtype=np.float32) / (height - 1))[:, None, None]
    ramp = lambda a, b, u: np.array(a, np.float32) + (np.array(b, np.float32) - a) * (u * u * (3 - 2 * u))
    column = np.where(t < 0.55, ramp(top, mid, np.clip(t / 0.55, 0, 1)),
                      ramp(mid, bottom, np.clip((t - 0.55) / 0.45, 0, 1)))
    img = np.repeat(column.astype(np.float32), width, axis=1)

    def fbm(cell):
        total = sum(value_noise((height, width), (cell[0] / 2 ** i, cell[1] / 2 ** i), rng) * 0.5 ** i
                    for i in range(5))
        return total / 1.9375

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    wx, wy = fbm((420 * s, 250 * s)), fbm((420 * s, 250 * s))
    cloud = fbm((300 * s, 170 * s))
    cloud = cloud[np.clip(yy + (wy - 0.5) * 260 * s, 0, height - 1).astype(int),
                  np.clip(xx + (wx - 0.5) * 420 * s, 0, width - 1).astype(int)]
    d = int(16 * s)
    lift = np.pad(cloud, ((d, 0), (d, 0)), mode="edge")[:height, :width]
    shade, lit = np.clip((cloud - 0.48) * 2.6, 0, 1), np.clip((0.56 - lift) * 2.4 + (cloud - lift) * 3, 0, 1)
    over(img, NIGHT_SHADE if night else SHADE, shade * (0.45 if night else 0.30))
    over(img, NIGHT_CLOUD if night else WHITE, lit * 0.42)

    sx, sy = -0.05 * width, -0.08 * height
    dist = np.hypot(xx - sx, yy - sy) / max(width, height)
    if night:
        add(img, NIGHT_GLOW, np.exp(-dist * 2.6) * 0.30)
        edge = np.hypot(xx / width - 0.5, yy / height - 0.5)
        over(img, NIGHT_SHADE, np.clip(edge - 0.35, 0, 1) * 0.9)
        return img
    over(img, GLOW, np.exp(-dist * 2.6) * 0.75)
    angle = np.arctan2(yy - sy, xx - sx)
    ray = (0.5 + 0.5 * np.sin(angle * 23 + 1.3) * np.sin(angle * 11 + 0.4)) ** 3
    over(img, WHITE, ray * np.exp(-dist * 1.7) * 0.26)
    return img


def rain(img, s):
    """夜间的雨丝：越近越长越亮，头淡尾亮。"""
    rng = np.random.default_rng(0x7A1E)
    h, w = img.shape[:2]
    lean = 0.24
    for _ in range(int(150 * w * h / (750 * 1334 * s * s))):
        near = rng.random() ** 2
        x, y, length = rng.uniform(-0.05, 1.05) * w, rng.uniform(-0.05, 1) * h, (26 + 70 * near) * s
        half, strength = (0.45 + 0.45 * near) * s, 0.10 + 0.20 * near
        x0, y0 = max(int(x - half) - 1, 0), max(int(y), 0)
        x1, y1 = min(int(x + lean * length + half) + 2, w), min(int(y + length) + 1, h)
        if x0 >= x1 or y0 >= y1:
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        along = np.clip((yy - y) / length, 0, 1)
        cover = np.clip(half + 0.5 - np.abs(xx - x - (yy - y) * lean), 0, 1)
        add(img[y0:y1, x0:x1], RAIN, cover * along * strength)


def box_blur(a, r):
    r = int(round(r))
    if r < 1:
        return a
    for axis in (0, 1):
        for _ in range(2):
            pad = [(r + 1, r) if i == axis else (0, 0) for i in range(a.ndim)]
            c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float64)
            hi = np.take(c, range(2 * r + 1, c.shape[axis]), axis=axis)
            lo = np.take(c, range(0, c.shape[axis] - 2 * r - 1), axis=axis)
            a = ((hi - lo) / (2 * r + 1)).astype(np.float32)
    return a


def shard(img, center, size, angle, blur, s, seed, night, tint=(236, 242, 255)):
    """一片玻璃：把背后的天空放大错位当折射，亮棱，两侧蓝/玫瑰色散，下方淡影。"""
    rng = np.random.default_rng(seed)
    w = 0.34 + rng.random() * 0.3
    pts = np.array([(rng.uniform(-.2, .2) * w, .5), (w * .5, rng.uniform(.05, .25)),
                    (w * rng.uniform(.3, .5), -rng.uniform(.22, .38)), (w * rng.uniform(0, .3), -.5),
                    (-w * rng.uniform(.3, .5), -rng.uniform(.25, .4)), (-w * .42, rng.uniform(.08, .28))])
    c, sn = np.cos(angle), np.sin(angle)
    pts = pts @ np.array([(c, sn), (-sn, c)]) * size
    pad = int(size * 0.3 + 30 * s)
    lo = np.floor(np.array(center) + pts.min(0)).astype(int) - pad
    wh = np.ceil(np.ptp(pts, axis=0)).astype(int) + 2 * pad
    local = np.array(center) + pts - lo
    cover = lambda shift: mask((int(wh[0]), int(wh[1])), [local + shift], np.zeros(2))
    body = cover(0)
    edge = np.clip(body - np.minimum(cover((2.6 * s, 2.6 * s)), cover((-2.6 * s, -2.6 * s))), 0, 1)
    shadow = box_blur(cover((10 * s, 18 * s)), 12 * s) * (1 - body)
    # 画布外的部分按边缘像素补齐
    ys = np.clip(np.arange(wh[1]) + lo[1], 0, img.shape[0] - 1)
    xs = np.clip(np.arange(wh[0]) + lo[0], 0, img.shape[1] - 1)
    behind = img[ys][:, xs]
    glass = behind.copy()
    zoom = lambda n, k: np.clip(((np.arange(n) - n / 2) * k + n / 2 - 34 * s), 0, n - 1).astype(int)
    for channel, k in enumerate((0.62, 0.66, 0.70)):          # 三个通道放大率不同：色散
        glass[..., channel] = behind[zoom(wh[1], k)][:, zoom(wh[0], k), channel]
    yy, xx = np.mgrid[0:wh[1], 0:wh[0]].astype(np.float32)
    u = np.clip(((xx - pad) * 0.5 + (yy - pad)) / max(wh[1] - 2 * pad + (wh[0] - 2 * pad) * 0.5, 1), 0, 1)
    over(glass, tint, (0.05 + 0.16 * (1 - u) ** 2) if night else (0.18 + 0.34 * (1 - u) ** 2))
    over(glass, (118, 134, 170), (0.10 if night else 0.26) * u ** 2)
    out = behind.copy()
    over(out, NIGHT_SHADE if night else (96, 112, 150), shadow * (0.35 if night else 0.20))
    over(out, (110, 165, 255), np.clip(cover((-3 * s, -1 * s)) - body, 0, 1) * 0.75)
    over(out, (232, 130, 165), np.clip(cover((3 * s, 1 * s)) - body, 0, 1) * 0.65)
    out += (glass - out) * body[..., None]
    over(out, (176, 200, 246) if night else WHITE, edge * (0.95 - 0.5 * u) * (0.8 if night else 1))
    if blur:
        out = box_blur(out, blur * s)
    y0, x0 = max(lo[1], 0), max(lo[0], 0)
    y1, x1 = min(lo[1] + wh[1], img.shape[0]), min(lo[0] + wh[0], img.shape[1])
    img[y0:y1, x0:x1] = out[y0 - lo[1]:y1 - lo[1], x0 - lo[0]:x1 - lo[0]]


def petal(img, center, size, angle):
    t = np.linspace(0, 1, 24)[:, None]
    curve = lambda p: sum(k * np.array(q, float) for k, q in
                          zip(((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t ** 2 * (1 - t), t ** 3), p))
    pts = np.concatenate([curve(((0, -.5), (.48, -.25), (.42, .36), (.08, .5))),
                          curve(((.08, .5), (.04, .44), (-.04, .44), (-.08, .5))),
                          curve(((-.08, .5), (-.42, .36), (-.48, -.25), (0, -.5)))])
    c, sn = np.cos(angle), np.sin(angle)
    paint(img, [pts @ np.array([(c, sn), (-sn, c)]) * size + center], (214, 112, 138), (244, 200, 210), alpha=0.9)


def light(img, hit, unit, portrait, night):
    """入射的白光和折出去的四条色带。hit 是打中碎晶的点，unit 是网页 1 CSS 像素对应的像素数。"""
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dx, dy = xx - hit[0], yy - hit[1]
    spread, half = (1.45, HALF * 1.25) if portrait else (1.0, HALF)
    lay = add if night else over
    for off, color in zip(OFFS, (NIGHT if night else DAY)["bands"]):
        a = np.radians(BASE + off * spread)
        along, across = dx * np.cos(a) + dy * np.sin(a), dy * np.cos(a) - dx * np.sin(a)
        length = min((w - hit[0]) / np.cos(a), (h - hit[1]) / np.sin(a)) * 1.08
        t = along / length
        fade = np.interp(t, (0, 0.7, 1), (1, 0.45, 0))
        for wide, strength in ((2.4, 0.14), (1.0, 0.70 if night else 0.74)):
            cover = np.clip(along * np.tan(np.radians(half * wide)) - np.abs(across) + 0.5, 0, 1)
            lay(img, color, cover * fade * strength * (along > 0))
    a = np.radians(IN)
    along, across = dx * np.cos(a) + dy * np.sin(a), dy * np.cos(a) - dx * np.sin(a)
    beam = tuple((wide, (220, 235, 255), strength) for wide, strength in ((36, 0.06), (14, 0.18), (5, 0.5), (2, 1.0))) if night else (
        (30, (120, 150, 215), 0.07), (12, (130, 160, 225), 0.16), (5, WHITE, 0.85), (2, WHITE, 1.0))
    for wide, color, strength in beam:
        lay(img, color, np.clip(wide * unit / 2 - np.abs(across) + 0.5, 0, 1) * (along < 0) * strength)


def crystal(img, hit, size, night):
    """网页的碎晶图；昼间有投影，夜间是一圈微光。"""
    from PIL import Image as PILImage
    art = PILImage.open(os.path.join(HERE, "crystal.webp")).convert("RGBA")
    art = art.resize((size, size), PILImage.LANCZOS)
    rgba = np.asarray(art, np.float32)
    x, y = int(round(hit[0] - HIT[0] * size)), int(round(hit[1] - HIT[1] * size))

    def lay(color, alpha, x, y):
        x0, y0 = max(x, 0), max(y, 0)
        x1, y1 = min(x + size, img.shape[1]), min(y + size, img.shape[0])
        part = img[y0:y1, x0:x1]
        a = alpha[y0 - y:y1 - y, x0 - x:x1 - x]
        over(part, color if np.ndim(color) == 1 else color[y0 - y:y1 - y, x0 - x:x1 - x], a)

    drop = int(size * 0.022)
    if night:
        glow(img, hit, size * 0.62, size * 0.62, (96, 120, 190), 0.22)
    else:
        lay(np.array((52, 72, 110)), box_blur(rgba[..., 3] / 255, size * 0.016) * 0.32, x, y + drop)
    lay(rgba[..., :3], rgba[..., 3] / 255, x, y)


def glow(img, center, rx, ry, color, strength=1.0):
    yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]].astype(np.float32)
    r = ((xx - center[0]) / rx) ** 2 + ((yy - center[1]) / ry) ** 2
    over(img, color, np.clip(1 - r, 0, 1) ** 3 * strength)


def wordmark_polys():
    """SVG 路径（只有 M/L/H/V/Q/C/Z 绝对坐标）→ 折线。"""
    text = open(os.path.join(HERE, "wordmark.txt")).read()
    polys, cur, pos = [], [], np.zeros(2)
    for cmd, args in re.findall(r"([MLHVQCZ])([^MLHVQCZ]*)", text):
        n = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", args)]
        if cmd == "Z":
            polys.append(cur)
            cur = []
            continue
        if cmd in "HV":
            for v in n:
                pos = np.array((v, pos[1]) if cmd == "H" else (pos[0], v))
                cur.append(pos)
            continue
        step = {"M": 1, "L": 1, "Q": 2, "C": 3}[cmd]
        pts = np.array(n).reshape(-1, 2)
        for i in range(0, len(pts), step):
            ctrl = [pos, *pts[i:i + step]]
            if step == 1:
                cur.append(ctrl[-1])
            else:
                for t in np.linspace(0, 1, 13)[1:]:        # de Casteljau
                    q = ctrl
                    while len(q) > 1:
                        q = [a + (b - a) * t for a, b in zip(q, q[1:])]
                    cur.append(q[0])
            pos = ctrl[-1]
    return polys


# 玻璃与花瓣的位置（屏幕比例）：都靠边，不压主体
# (x, y, 大小, 旋转, 虚化)
PORTRAIT_GLASS = [(0.90, 0.11, 300, 0.55, 0), (0.06, 0.24, 150, -0.7, 3), (0.96, 0.62, 120, -0.35, 2),
                  (0.09, 0.82, 330, 0.85, 0), (0.79, 0.90, 130, -1.0, 1), (0.30, 0.07, 75, 1.9, 2)]
LANDSCAPE_GLASS = [(0.91, 0.17, 320, 0.6, 0), (0.07, 0.19, 170, -0.75, 3), (0.11, 0.85, 300, 0.95, 0),
                   (0.78, 0.89, 140, -1.1, 1), (0.96, 0.54, 100, -0.3, 3), (0.42, 0.08, 80, 1.8, 2)]
PORTRAIT_PETALS = [(0.17, 0.13, 30, 0.8), (0.86, 0.77, 40, -2.2), (0.44, 0.93, 22, 2.4)]
LANDSCAPE_PETALS = [(0.22, 0.11, 30, 0.8), (0.87, 0.74, 40, -2.2), (0.47, 0.91, 24, 2.4)]
BAYER = np.array([[0]])
for _ in range(3):
    BAYER = np.block([[4 * BAYER, 4 * BAYER + 2], [4 * BAYER + 3, 4 * BAYER + 1]])


def render(width, height, s, night=False):
    landscape = width > height
    img = sky(width, height, s, night)
    if night:
        rain(img, s)
    for i, (x, y, size, angle, blur) in enumerate(LANDSCAPE_GLASS if landscape else PORTRAIT_GLASS):
        shard(img, (x * width, y * height), size * s, angle, blur, s, i + 3, night,
              (255, 222, 230) if i == 3 else (236, 242, 255))
    for x, y, size, angle in () if night else LANDSCAPE_PETALS if landscape else PORTRAIT_PETALS:
        petal(img, np.array((x * width, y * height)), size * s, angle)

    polys = wordmark_polys()
    pts = np.concatenate(polys)
    low, span = pts.min(0), np.ptp(pts, axis=0)
    # 网页的排法：碎晶居中偏上，字标在光下面；竖屏时碎晶略偏左，给色带留地方
    size = int(min(width * 1.06, height * 0.48) if not landscape else min(height * 0.68, width * 0.5))
    hit = np.array((width * (0.5 if landscape else 0.47), height * (0.43 if landscape else 0.44)))
    light(img, hit, size / 700, not landscape, night)
    crystal(img, hit, size, night)
    glow(img, hit, size * 0.12, size * 0.12, WHITE, 0.55)
    ws = size * (0.45 if landscape else 0.56) / span[0]
    off = np.array((width / 2 - span[0] * ws / 2, hit[1] + size * 0.33))
    paint(img, [[off + (p - low) * ws for p in poly] for poly in polys], *(NIGHT if night else DAY)["ink"])

    threshold = np.tile((BAYER + 0.5) / 64, (height // 8 + 1, width // 8 + 1))[:height, :width]
    out = np.floor(img + threshold[..., None].astype(np.float32))
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


if __name__ == "__main__":
    for name, args in SIZES.items():
        for suffix, night in (("", False), ("-dark", True)):
            path = os.path.join(HERE, name + suffix + ".png")
            render(*args, night).save(path, optimize=True)
            print(path, os.path.getsize(path))
