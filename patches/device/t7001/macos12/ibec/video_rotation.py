"""开机 logo 横屏：iBEC 的「显示旋转」平台属性固定为 R=360-DISPLAY_ROTATION。

显示旋转（取属性函数 0x870033af0，键 0x2005600）只有两处读取：
- 0x870034610：填 boot_args 时写入 Video.v_depth 的旋转字节，iBEC 再按它写 DT /chosen display-rotation
  （0x87000f4f0，值 = 字节×90），触摸插件读它换算坐标；桌面横屏由 SkyLight 自己转（impl/rootfs/native_rotation.py）。
- 0x870033bf4：画 logo 时角度 = 显示旋转 + 开机旋转，开机旋转保持原值 0，logo 照样横过来。
iBoot 角度是顺时针（源图顶边转到面板右边）；DISPLAY_ROTATION=90 是界面顶边在面板左边，故取 360 减它。
内核只把 v_rotate 用于进度圈，verbose 文字控制台不认旋转。
"""
import struct

from core.patch import Patch
from patches.device.t7001.macos12.impl.rootfs.ipados import DISPLAY_ROTATION

BASE = 0x870000000
PANEL_ROTATION = (360 - DISPLAY_ROTATION) % 360      # 90 → 270
SITES = ((0x870034610, 0x97FFFD38), (0x870033BF4, 0x97FFFFBF))   # bl 0x870033af0（w0=0x2005600）


class VideoRotation(Patch):
    id = "ibec.video_rotation"
    layer = "ibec"
    feature = "macos"
    note = "显示旋转属性固定为横屏（logo 横过来，DT display-rotation 给触摸插件）"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        for address, old in SITES:
            offset = address - BASE
            if struct.unpack_from("<I", data, offset)[0] != old:
                raise ValueError(f"iBEC 显示旋转读取处不符 {address:#x}")
            struct.pack_into("<I", data, offset, 0x52800000 | PANEL_ROTATION << 5)   # mov w0, #PANEL_ROTATION
        out = ctx.wk("iBEC.rotation.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
