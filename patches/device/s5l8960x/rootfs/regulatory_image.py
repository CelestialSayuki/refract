"""A7 iPad 的监管图：补一张深色版；14 起不让页面随卡片放大。

深色版 12 没有，按 J81 / J96 两张图的对应关系换颜色：黑和深灰变白，浅灰变 (73, 73, 77)，彩色不动，彩色边缘混的黑改成混白。
图是 PNG，设置里这一页 13 按原尺寸显示，14 起拉到和卡片一样宽：590 像素宽的图横屏放大 2 倍，而且横竖屏差 1.5 倍（J81、J96 自带的也是 590 宽）。
14 / 15 把页面的默认上下边距改成左右各 -MARGIN 点，图两侧补同样多的透明边：竖屏（卡片约 408 点）正好原尺寸，横屏（608 点）约 1.2 倍，仍然居中。
16 起没改页面，只补透明边到 895（苹果给 Apple Pencil Pro 做的图宽度等于竖屏右侧栏，J72 的屏 1536 减去侧栏 640 和分隔线 1）。
"""
from pathlib import Path
import struct

MARGIN, TOP = 300, 32                                           # 点；上下边距原来是默认的 16
WIDTHS = {13: 590, 14: 2016, 15: 2016}                          # 像素；其余 895
COLORS = ((0, 102, 179), (236, 28, 35), (245, 34, 52))         # 图里用到的纯色


def names(model):
    """（浅色, 深色）两张图的文件名。"""
    return f"RegulatoryInfo-{model}AP_2only_@2x~ipad.png", f"RegulatoryInfo-{model}AP_dark_2only_@2x~ipad.png"


def _dark(image):
    import numpy as np
    from PIL import Image
    pixels = np.array(image).astype(float)
    rgb, spread = pixels[..., :3], np.ptp(pixels[..., :3], axis=2)
    grey = 255 - (rgb.max(axis=2) - 102).clip(0, 107) / 107 * 182       # ≤102 → 255，≥209 → 73
    out = np.stack([grey, grey, grey + (255 - grey) / 182 * 4], axis=2)
    colors = np.array(COLORS, dtype=float)
    unit = lambda v: v / np.linalg.norm(v, axis=-1, keepdims=True).clip(1)
    chroma = unit(rgb - rgb.min(axis=2, keepdims=True)) @ unit(colors - colors.min(axis=1, keepdims=True)).T
    pure = colors[chroma.argmax(axis=2)]
    part = (spread / np.ptp(pure, axis=2)).clip(0, 1)[..., None]        # 彩色占多少，其余原来是黑
    colored = spread > 24
    out[colored] = (pure * part + 255 * (1 - part))[colored]
    return Image.fromarray(np.dstack([out, pixels[..., 3]]).round().clip(0, 255).astype("uint8"), "RGBA")


def build(source, directory, version, model):
    """source = 12.5.8 的 RegulatoryImages 目录；把两张图写进 directory，返回路径。"""
    from PIL import Image
    name, dark = names(model)
    image = Image.open(Path(source) / name).convert("RGBA")
    canvas = Image.new("RGBA", (WIDTHS.get(version, 895), image.height), (0, 0, 0, 0))
    canvas.paste(image, ((canvas.width - image.width) // 2, 0))
    image = canvas
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for file, picture in ((name, image), (dark, _dark(image))):
        picture.save(directory / file, optimize=True)
    return [directory / name, directory / dark]


# LegalAndRegulatorySettingsPrivate 里 padding(.vertical)：(bl Edge.Set.vertical.getter, 它的目标, movi v0, 0, 写“没给边距”标志的 sturb 和它的寄存器, 头部空位)
PAGES = {14: (0x1a2867c04, 0x1a286c5a4, 0x1a2867c34, 0x1a2867c40, 22, 0x1a2861740),
         15: (0x1af2be758, 0x1af2c3480, 0x1af2be778, 0x1af2be788, 8, 0x1af2b7740)}


def cache_edits(version):
    """padding(.vertical) → padding(EdgeInsets(top: TOP, leading: -MARGIN, bottom: TOP, trailing: -MARGIN))。"""
    if version not in PAGES:
        return ()
    call, target, zero, flag, register, spare = PAGES[version]
    word = lambda value: struct.pack("<I", value)
    return [(call, word(0x94000000 | (target - call >> 2 & 0x3ffffff)), word(0x528001e0)),          # mov w0, #0xf（四边）
            (zero, word(0x4f00e400), word(0x9c000000 | (spare - zero >> 2 & 0x7ffff) << 5)),        # ldr q0, spare
            (flag, word(0x381a03a0 | register), word(0x381a03bf)),                                  # sturb wzr, [x29, #-0x60]
            (spare, bytes(16), struct.pack("<dd", TOP, -MARGIN))]
