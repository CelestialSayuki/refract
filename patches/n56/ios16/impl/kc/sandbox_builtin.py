"""tvOS 16.6 Sandbox 内置 profile 集合缺 iPhone 专有守护进程的 profile，找不到时按无 profile 放行。

hook..execve 读 seatbelt-profiles / sandbox.profile:embedded 拿到名字后，按名字在内置集合里查
（0xfffffff0065e0a38，查不到返回 EINVAL=0x16）。tvOS 集合里没有 healthd、CommCenter、nfcd、
routined、sleepd、wcd、ptpd、siriactionsd、fileproviderd、sensorkitd 等，exec 被杀
（"failed to assign builtin profile"，launchd 记 OS_REASON_EXEC code 8）。

改法：查不到（0x16）时跳到"没有 profile"的分支（和不带沙盒权限的平台二进制走同一条路），
其他错误仍按原逻辑杀进程（报错文本借用相邻的 "failed to allocate sandbox"）。
"""
import json
import struct
from pathlib import Path

from patches.n56.shared.impl.common.macho import Kernel

NO_PROFILE = 0xfffffff0065dab2c   # x1 == 0 分支：无 profile
KILL = 0xfffffff0065daf9c         # adrp/add x8 报错文本 → 杀进程
# 0xfffffff0065dabe4: mov x26, x0 保留；后面三条改写
SITE = 0xfffffff0065dabe8
OLD = (0xd0ffa748,                # adrp x8, 0xfffffff005ac4000
       0x9103d908,                # add  x8, x8, #0xf6 ("failed to assign builtin profile")
       0x140000ed)                # b    0xfffffff0065dafa4


def _bcond(pc, target, cond):
    return 0x54000000 | ((((target - pc) >> 2) & 0x7ffff) << 5) | cond


def _b(pc, target):
    return 0x14000000 | (((target - pc) >> 2) & 0x3ffffff)


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    off = kernel.offset(SITE, 12)
    if struct.unpack_from("<3I", data, off) != OLD:
        raise ValueError("Sandbox 内置 profile 查找失败分支变化")
    new = (0x7100581f,                          # cmp  w0, #0x16
           _bcond(SITE + 4, NO_PROFILE, 0),     # b.eq 无 profile 分支
           _b(SITE + 8, KILL))                  # b    原杀进程路径
    struct.pack_into("<3I", data, off, *new)
    out = work / "kc.sandbox-builtin.raw"
    out.write_bytes(data)
    report = dict(site=hex(SITE), words=[hex(w) for w in new], output_kernel=str(out))
    (work / "sandbox-builtin.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
