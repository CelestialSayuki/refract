"""开机 logo 横屏：iBEC 的「显示旋转」平台属性固定为 R=360-DISPLAY_ROTATION。

（地址是 iPad Air 2 的 iBEC，只作说明：补丁按“以键 0x2005600 调取属性函数”找，见 sites。）
显示旋转（取属性函数 0x870033af0，键 0x2005600）只有两处读取：
- 0x870034610：填 boot_args 时写入 Video.v_depth 的旋转字节，iBEC 再按它写 DT /chosen display-rotation
  （0x87000f4f0，值 = 字节×90），触摸插件读它换算坐标；桌面横屏由 SkyLight 自己转（rootfs/native_rotation.py）。
- 0x870033bf4：画 logo 时角度 = 显示旋转 + 开机旋转，开机旋转保持原值 0，logo 照样横过来。
iBoot 角度是顺时针（源图顶边转到面板右边）；DISPLAY_ROTATION=90 是界面顶边在面板左边，故取 360 减它。
内核只把 v_rotate 用于进度圈，verbose 文字控制台不认旋转。
"""
import struct

from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.system.macos12.rootfs.ipados import DISPLAY_ROTATION

KEY = 0x2005600                                     # 显示旋转属性
PANEL_ROTATION = (360 - DISPLAY_ROTATION) % 360      # 90 → 270
WINDOW = 4                                          # 键最多由调用前这么多条指令拼出来


def _constant(words):
    """顺着几条指令算 w0 的常数；只认 movz、movk、add 立即数，别的指令让它写的寄存器变成未知。"""
    regs = {}
    for w in words:
        rd, rn = w & 31, w >> 5 & 31
        if w & 0xFF800000 == 0x52800000:                                    # movz
            regs[rd] = (w >> 5 & 0xFFFF) << 16 * (w >> 21 & 3)
        elif w & 0xFF800000 == 0x72800000 and regs.get(rd) is not None:      # movk
            shift = 16 * (w >> 21 & 3)
            regs[rd] = regs[rd] & ~(0xFFFF << shift) | (w >> 5 & 0xFFFF) << shift
        elif w & 0xFF800000 == 0x11000000 and regs.get(rn) is not None:      # add（立即数）
            regs[rd] = regs[rn] + ((w >> 10 & 0xFFF) << 12 * (w >> 22 & 1))
        else:
            regs[rd] = None
    return regs.get(0)


def sites(data):
    """以显示旋转的键调取属性函数的两处 bl 的文件偏移。"""
    words = struct.unpack_from(f"<{len(data) // 4}I", data)
    found = {4 * i: isa.branch_target(w, 4 * i) for i, w in enumerate(words)
             if w >> 26 == 0x25 and i >= WINDOW and _constant(words[i - WINDOW:i]) == KEY}
    if len(found) != 2 or len(set(found.values())) != 1:
        raise ValueError(f"iBEC 读显示旋转应恰好两处、同一个函数，找到 {[hex(at) for at in found]}")
    return sorted(found)


class VideoRotation(Patch):
    id = "ibec.video_rotation"
    layer = "ibec"
    feature = "macos"
    note = "显示旋转属性固定为横屏（logo 横过来，DT display-rotation 给触摸插件）"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        for at in sites(data):
            struct.pack_into("<I", data, at, 0x52800000 | PANEL_ROTATION << 5)   # mov w0, #PANEL_ROTATION
        out = ctx.wk("iBEC.rotation.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
