"""N56 的 Lightning 口按"不支持 USB 受限模式（TRM）"处理，让接电脑时 USB 数据可用。

TRM 状态由 AppleCredentialManager 经 SEP 提供；N56 的旧 SEP 不支持（第 30–32 轮串口 SEP cmd 36 返回 -3、
"Couldn't find ACM TRM state!" / "Couldn't check ACM TRM cache!"），状态机一直停在受限：
IOAccessoryTRM "Setting USB Restricted Mode: YES" → IOAccessoryUSBConnectShim 的 _restrictedMode 把线缆类型
压成 Detached，USB 数据不通（第 32 轮 SN2400 已给出 VBUS=1、CableDetect=1，Mac 仍看不到设备）。

两层都走苹果自己给"不支持 TRM"留的路径：
1. 管理器 IOAccessoryTRM::start（0xfffffff005f66a48）：底座功能位没有 0x2000（TRM）时设
   state/gracePeriodReason=1、supervised* = 0 并发布，不再向 ACM 要状态（与从 ramdisk 启动同一分支）。
   `tbnz w0, #13, <支持 TRM>` 改成 nop。
2. 端口 _isPortFeatureDisabled(TRM)（0xfffffff005f84ac0，只处理 feature 1）：无 trm_enabled /
   trm-disable-port 时的默认值改成"已关闭"，与启动参数 trm_enabled=0 相同。
"""
import json
import struct
from pathlib import Path

from patches.shared.impl.common.macho import Kernel

EDITS = (
    (0xfffffff005f66a48, 0x37680100, 0xd503201f),   # tbnz w0, #13 → nop（管理器按不支持 TRM）
    (0xfffffff005f84f24, 0x52800014, 0x52800034),   # mov w20, #0 → #1（端口 TRM 默认关闭）
)


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    for address, old, new in EDITS:
        off = kernel.offset(address, 4)
        if struct.unpack_from("<I", data, off)[0] != old:
            raise ValueError(f"IOAccessoryManager 指令变化: {address:#x}")
        struct.pack_into("<I", data, off, new)
    out = work / "kc.usb-device.raw"
    out.write_bytes(data)
    report = dict(edits=[hex(a) for a, _, _ in EDITS], output_kernel=str(out))
    (work / "usb-device.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
