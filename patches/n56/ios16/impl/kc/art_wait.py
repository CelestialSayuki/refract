"""AppleSEPARTStorage 等 artr 端点不再 15 秒超时 panic。

N56 的 SEP 固件要等用户态 init_data_protection（seputil load）加载，manager 状态在那之前停在 2，
ARTRequestsService 登记不了；ARTStorage::withEndpoint 只等 15000ms，挂根、跑完前面的启动任务
很可能超过 15 秒，于是 REQUIRE(nullptr != as) panic（第 1~9 轮实测的就是这个）。
把 withEndpoint 里的 15000（mov w1,#0x3a98）改成 0x3a98<<16 ms，等价于一直等。
"""
import json
import struct
from pathlib import Path

from patches.n56.shared.impl.common.macho import Kernel

SITE = 0xfffffff006665234          # AppleSEPARTStorage::withEndpoint: mov w1, #0x3a98
OLD, NEW = 0x52875301, 0x52a75301  # mov w1,#15000 -> movz w1,#0x3a98,lsl #16


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    off = kernel.offset(SITE, 4)
    if struct.unpack_from("<I", data, off)[0] != OLD:
        raise ValueError("ARTStorage 等待点变化")
    struct.pack_into("<I", data, off, NEW)
    out = work / "kc.art-wait.raw"
    out.write_bytes(data)
    report = dict(site=hex(SITE), old=hex(OLD), new=hex(NEW), output_kernel=str(out))
    (work / "art-wait.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
