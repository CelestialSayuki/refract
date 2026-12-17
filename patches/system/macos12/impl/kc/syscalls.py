"""iOS 内核 BSD 系统调用表对 macOS 用户态的差异。

iOS 内核没编进去的调用（SysV IPC、identitysvc、sendfile、nfs 等，约 116 项）都指向 nosys，
它先 psignal(SIGSYS) 再返回 ENOSYS；macOS 用户态把这些当作“可能不支持”来探测，被 SIGSYS 直接杀掉。
这里把 nosys 里那条 psignal 调用改成 NOP，只返回 ENOSYS（macOS 上没编的功能也是这个行为）。

审计会话的系统调用与 posix_spawn 的 PSPA_AU_SESSION 由 audit/ 接管；这里提供 sysent 与端口动作
跳转表的定位（spawn_port_actions）。

sysent 按 exit/fork/read/write 的参数字节数特征定位；表项是裸指针，sysent[0]（间接调用）就是 nosys。
"""
import json
import re
import struct
from pathlib import Path

from patches.lib.kernel import Kernel

NOP = 0xd503201f
MOV_W4_SIGSYS = 0x52800184          # mov w4, #SIGSYS(12)
ENTRY = 24                          # sy_call, sy_arg_munge32, sy_return_type, sy_narg, sy_arg_bytes
SYSENT_TAIL = re.compile(rb".{20}\x01\x00\x04\x00.{20}\x00\x00\x00\x00.{20}\x03\x00\x0c\x00"
                         rb".{20}\x03\x00\x0c\x00", re.S)


def sysent(kernel):
    """返回 (表地址, 读第 n 项 sy_call 的函数)。"""
    hits = [m.start() - ENTRY for m in SYSENT_TAIL.finditer(kernel.data) if (m.start() - ENTRY) % 8 == 0]
    if len(hits) != 1:
        raise ValueError(f"sysent 定位到 {len(hits)} 处")
    off = hits[0]
    seg = next(g for g in kernel.segs if g["fo"] <= off < g["fo"] + g["fs"])
    table = seg["vm"] + off - seg["fo"]
    return table, lambda n: struct.unpack_from("<Q", kernel.data, off + n * ENTRY)[0]


SYS_POSIX_SPAWN = 244


def _word(kernel, va):
    return struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0]


def _adr_target(pc, w):
    imm = (((w >> 5) & 0x7ffff) << 2) | ((w >> 29) & 3)
    return pc + ((imm ^ 0x100000) - 0x100000)


def spawn_port_actions(kernel, call):
    """posix_spawn 端口动作 switch：cmp wN,#5; b.hi default; adr 表; nop; adr 基址; ldrsw…"""
    fn = call(SYS_POSIX_SPAWN)
    for pc in range(fn, fn + 0x4000, 4):
        w = _word(kernel, pc)
        if (w & 0xfffffc1f) != 0x7100141f:                  # cmp wN, #5
            continue
        hi, at, nop, bt = (_word(kernel, pc + i) for i in (4, 8, 12, 16))
        if (hi & 0xff00001f) != 0x54000008 or (at & 0x9f000000) != 0x10000000 \
                or nop != NOP or (bt & 0x9f000000) != 0x10000000:
            continue
        default = pc + 4 + ((((hi >> 5) & 0x7ffff) ^ 0x40000) - 0x40000) * 4
        table, base = _adr_target(pc + 8, at), _adr_target(pc + 16, bt)
        entry = struct.unpack_from("<i", kernel.data, kernel.offset(table + 4 * 2, 4))[0]
        if base + entry != default:
            raise ValueError("PSPA_AU_SESSION 已不走 default")
        return dict(switch=pc, table=table, base=base, default=default)
    raise ValueError("posix_spawn 端口动作 switch 没找到")


def quiet_nosys(kernel, data):
    table, call = sysent(kernel)
    nosys = call(0)
    word = lambda va: struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0]
    site = next(pc + 8 for pc in range(nosys, nosys + 0x40, 4)
                if word(pc) == MOV_W4_SIGSYS and word(pc + 8) >> 26 == 0x25)   # mov w4,#12; mov x5,#0; bl
    struct.pack_into("<I", data, kernel.offset(site, 4), NOP)
    users = sum(call(n) == nosys for n in range(558))
    return dict(sysent=hex(table), nosys=hex(nosys), psignal_call=hex(site), entries=users)


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    report = dict(nosys=quiet_nosys(kernel, data))
    out = work / "kc.syscalls.raw"
    out.write_bytes(data)
    report["output_kernel"] = str(out)
    (work / "syscalls.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
