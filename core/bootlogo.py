"""Refract 开机图（设置 refract_boot_logo，默认开，关掉用苹果原标）与 iBootIm 编解码。图在 boot_art/，
深浅两套，跟 GUI 当前的配色走（环境变量 REFRACT_THEME，web/runner.py 传来；命令行不设就是浅色）。

iBootIm：0x40 字节头（magic、adler32、'lzss'、像素格式、宽、高、x/y 偏移、压缩长度）+ LZSS 数据。
adler32 覆盖 0x0C 起到末尾。argb 像素是 B,G,R,A，A 取反（0 = 不透明）；iBoot 把图居中画，比屏幕大就拒收。
"""
import os
import struct
import zlib

from . import lz

# 只影响启动链的开关（系统记录里覆盖）：改了不用重跑 patch-rootfs，下次启动自动重建 logo 组件
SETTING = "refract_boot_logo"
SETTINGS = {SETTING: True}
# 机型 → 面板原生（竖屏）尺寸
PANELS = {"n56": (1080, 1920), "n61": (750, 1334), "n66": (1080, 1920), "j71": (1536, 2048), "j72": (1536, 2048),
          "j85": (1536, 2048), "j86": (1536, 2048), "j81": (1536, 2048), "j82": (1536, 2048),
          "j96": (1536, 2048), "j97": (1536, 2048)}


def enabled(t):
    """这个目标启动时用不用 Refract 图。原机 iOS 12（version=native）没有这个设置，始终是苹果原标。"""
    return bool(t.get(SETTING, t.get("version") != "native" and SETTINGS[SETTING]))


def art_path(device_id, rotated=False):
    """rotated：macOS 的横版图。源图保持正着看的方向，旋转由打过补丁的 iBEC（ibec.video_rotation）在画的时候做，
    这里不预先旋转（否则转两次）。"""
    width, height = PANELS[device_id]
    if rotated:
        width, height = height, width
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "boot_art",
                        f"{width}x{height}{'-dark' if os.environ.get('REFRACT_THEME') == 'dark' else ''}.png")


def encode(width, height, pixels, fmt=b"argb", x=0, y=0):
    packed = lz.lzss_compress(pixels)
    body = struct.pack("<4s4sHHhhI", b"sszl", fmt[::-1], width, height, x, y, len(packed)).ljust(0x34, b"\0") + packed
    return b"iBootIm\0" + struct.pack("<I", zlib.adler32(body)) + body


def decode(blob):
    """→ (宽, 高, 格式, x, y, 像素)。"""
    magic, check, comp, fmt, width, height, x, y, size = struct.unpack_from("<8sI4s4sHHhhI", blob)
    if magic != b"iBootIm\0" or comp != b"sszl" or check != zlib.adler32(blob[0x0C:0x40 + size]):
        raise ValueError("不是 lzss 压缩的 iBootIm")
    return width, height, fmt[::-1], x, y, lz.lzss_decompress(blob[0x40:0x40 + size], width * height * len(fmt))


def png_pixels(path):
    """PNG → (宽, 高, argb 像素：B,G,R,A，全不透明即 A=0)。"""
    from PIL import Image
    image = Image.open(path).convert("RGB")
    r, g, b = image.split()
    return (*image.size, Image.merge("RGBA", (b, g, r, Image.new("L", image.size, 0))).tobytes())
