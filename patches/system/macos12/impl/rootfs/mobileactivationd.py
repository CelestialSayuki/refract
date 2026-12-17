"""mobileactivationd 在没有 BootPolicy/OIC 的机器上不崩，按原版自带的 hactivation 路径当"已激活"。

dealwith_activation 取 OIC（libbootpolicy：IOKit 服务 + SEP 命令 38）。A8X 没有这条通路，返回
"Failed to retrieve OIC: 2"（错误码 -9），main 对 -9 直接 os_crash（brk），launchd 反复拉起、连崩 87 次。
akd 登录时的 signWithBAAHeaders（设备证明）没人应，要等满 60 秒 CFNetwork 超时才出密码框。
（目录问题另有处理：Hardware 卷由 firstboot 的 com.refract.hardware-volume 挂到 /System/Volumes/Hardware。）

原版给"没有 OIC 的设备"留了出口：-[…should_hactivate] 为真时 dealwith_activation 记
"Hactivation is enabled, short circuiting activation state to Activated."，DCRT OOB 记
"Skipping DCRT OOB as device is hactivated and OIC is missing."，不再走"校验 OIC 失败 → 停用设备"。
所以两处：
  1. 0x100009440（should_hactivate 取值的小函数，7 处调用方共用）：整个函数改成 mov w0,#1; ret；
  2. 0x1000224fc：取 OIC 失败后 isError(err, domain, -9) 命中就跳去 os_crash，这条在 should_hactivate 判断之前，必须去掉。
位置是 21G115 的 arm64e 切片（改写前）上的 VA，与改写后的 arm64 一致。
"""
import struct

BASE = 0x100000000
CRASH_ON_OIC = 0x1000224FC          # cbnz w0, <os_crash>（错误码 == -9）
CRASH_ON_OIC_OLD = 0x35004860
SHOULD_HACTIVATE = 0x100009440      # pacibsp; stp x20, x19, [sp, #-0x20]!
SHOULD_HACTIVATE_OLD = (0xD503237F, 0xA9BE4FF4)
NOP = 0xD503201F
MOV_W0_1 = 0x52800020
RET = 0xD65F03C0


def mobileactivationd(data):
    word = lambda va: struct.unpack_from("<I", data, va - BASE)[0]
    if word(CRASH_ON_OIC) != CRASH_ON_OIC_OLD \
            or (word(SHOULD_HACTIVATE), word(SHOULD_HACTIVATE + 4)) != SHOULD_HACTIVATE_OLD:
        raise ValueError("mobileactivationd 不是 21G115 版本")
    struct.pack_into("<I", data, CRASH_ON_OIC - BASE, NOP)
    struct.pack_into("<2I", data, SHOULD_HACTIVATE - BASE, MOV_W0_1, RET)


FIXUPS = {"usr/libexec/mobileactivationd": mobileactivationd}
