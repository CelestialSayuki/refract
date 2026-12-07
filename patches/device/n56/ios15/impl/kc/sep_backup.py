"""SKS31 backup rewrap v1 -> v0（iCloud 备份 class A 文件密钥）。

19H422 的 aks_backup_rewrap_key（sel 113）发 SKS31 v1，N56 SEP 回 -13，备份报
"files with missing encryption keys"。v0 编码器（sel 24 路径，14 实际发的）在内核里完整保留。
与 16 同一对编码器、同一 ABI（指令仅日志行号/sysctl 偏移不同），桥照搬 16 的 sks_rpc backup_rewrap_v1。
"""
import hashlib
from pathlib import Path

from .sep_support import allocate, assemble_sep, fix_call, put_branch

V0 = 0xfffffff0065fc8d0           # 前缀 bl（栈检查）之后的入口，与 16 的 0x66981f0 对应
V1 = 0xfffffff0065fca68           # 唯一调用者 0x65ecb88（aks_backup_rewrap_key）
STOCK = bytes.fromhex("ffc304d1fc6f0da9fa670ea9f85f0fa9")


def adapt(kernel, work):
    from .sep_transfer import _ReservedKernel, _exec_padding
    for address in (V0, V1):
        if kernel.read(address, 16) != STOCK:
            raise ValueError(f"SKS31 编码器入口不是原版 @ {address:#x}")
    code, labels = assemble_sep(Path(__file__).with_suffix(".S"), work)
    address = allocate(_ReservedKernel(kernel), len(code))
    _exec_padding(kernel, address, len(code))
    fix_call(code, labels, "call_backup_rewrap_v1", address, V0)
    data = bytearray(kernel.data)
    offset = kernel.offset(address, len(code))
    data[offset:offset + len(code)] = code
    put_branch(data, kernel, V1, address + labels["backup_rewrap_v1"])
    return data, dict(cave=hex(address), size=len(code), hook=hex(V1), v0=hex(V0),
                      sha256=hashlib.sha256(code).hexdigest())
