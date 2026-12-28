"""Refract 开机图（设置 refract_boot_logo，默认开，关掉用苹果原标）与 iBootIm 编解码。图在 boot_art/。

iBootIm：0x40 字节头（magic、adler32、'lzss'、像素格式、宽、高、x/y 偏移、压缩长度）+ LZSS 数据。
adler32 覆盖 0x0C 起到末尾。argb 像素是 B,G,R,A，A 取反（0 = 不透明）；iBoot 把图居中画，比屏幕大就拒收。
"""
import os
import struct
import zlib

# 只影响启动链的开关（系统记录里覆盖）：改了不用重跑 patch-rootfs，下次启动自动重建 logo 组件
SETTING = "refract_boot_logo"
SETTINGS = {SETTING: True}
# 机型 → 面板原生（竖屏）尺寸
PANELS = {"n56": (1080, 1920), "n61": (750, 1334), "j71": (1536, 2048), "j72": (1536, 2048), "j85": (1536, 2048), "j81": (1536, 2048)}


def enabled(t):
    """这个目标启动时用不用 Refract 图。原机 iOS 12（version=native）没有这个设置，始终是苹果原标。"""
    return bool(t.get(SETTING, t.get("version") != "native" and SETTINGS[SETTING]))


def art_path(device_id, rotated=False):
    """rotated：macOS 的横版图。源图保持正着看的方向，旋转由打过补丁的 iBEC（ibec.video_rotation）在画的时候做，
    这里不预先旋转（否则转两次）。"""
    width, height = PANELS[device_id]
    if rotated:
        width, height = height, width
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "boot_art", f"{width}x{height}.png")


def lzss_compress(data):
    """iBoot 用的 LZSS（4096 窗口、匹配 3~18 字节）。只引用已经输出过的字节，与窗口初值无关。"""
    out, n, i, last = bytearray(), len(data), 0, {}
    while i < n:
        flag_at, flags = len(out), 0
        out.append(0)
        for bit in range(8):
            if i >= n:
                break
            key, limit, best, src = data[i:i + 3], min(18, n - i), 0, 0
            # 候选：前一字节、前一像素（纯色和渐变），以及上次出现同样三个字节的位置
            for j in (i - 1, i - 4, last.get(key, -1)):
                if j < 0 or i - j > 4078 or best == limit:
                    continue
                length = 0
                while length < limit and data[j + length] == data[i + length]:
                    length += 1
                if length > best:
                    best, src = length, j
            last[key] = i
            if best >= 3:
                pos = (4078 + src) & 0xFFF          # 解码端环形缓冲里的位置
                out += bytes((pos & 0xFF, (pos >> 4) & 0xF0 | (best - 3)))
                i += best
            else:
                flags |= 1 << bit
                out.append(data[i])
                i += 1
        out[flag_at] = flags
    return bytes(out)


def lzss_decompress(data):
    ring, r, out, i, flags = bytearray(b" " * 4096), 4078, bytearray(), 0, 0
    while i < len(data):
        flags >>= 1
        if not flags & 0x100:
            flags = data[i] | 0xFF00
            i += 1
            if i >= len(data):
                break
        if flags & 1:
            chunk, pos = data[i:i + 1], None
            i += 1
        else:
            pos = data[i] | (data[i + 1] & 0xF0) << 4
            length = (data[i + 1] & 0x0F) + 3
            i += 2
        for k in range(1 if pos is None else length):
            c = chunk[0] if pos is None else ring[(pos + k) & 0xFFF]
            out.append(c)
            ring[r] = c
            r = (r + 1) & 0xFFF
    return bytes(out)


def encode(width, height, pixels, fmt=b"argb", x=0, y=0):
    packed = lzss_compress(pixels)
    body = struct.pack("<4s4sHHhhI", b"sszl", fmt[::-1], width, height, x, y, len(packed)).ljust(0x34, b"\0") + packed
    return b"iBootIm\0" + struct.pack("<I", zlib.adler32(body)) + body


def decode(blob):
    """→ (宽, 高, 格式, x, y, 像素)。"""
    magic, check, comp, fmt, width, height, x, y, size = struct.unpack_from("<8sI4s4sHHhhI", blob)
    if magic != b"iBootIm\0" or comp != b"sszl" or check != zlib.adler32(blob[0x0C:0x40 + size]):
        raise ValueError("不是 lzss 压缩的 iBootIm")
    return width, height, fmt[::-1], x, y, lzss_decompress(blob[0x40:0x40 + size])


def png_pixels(path):
    """PNG → (宽, 高, argb 像素：B,G,R,A，全不透明即 A=0)。"""
    from PIL import Image
    image = Image.open(path).convert("RGB")
    r, g, b = image.split()
    return (*image.size, Image.merge("RGBA", (b, g, r, Image.new("L", image.size, 0))).tobytes())
