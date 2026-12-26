"""16.7.16 bluetoothd 认 N56（借 BCM_4350C2 组，枚举 1）并不下发 WCM 的 MWS 配置；BlueTool 用 12 原生的。

做法与 15（patches/device/t7000/ios15/rootfs/bluetoothd.py）相同，只是偏移换成 8 Plus 20H392：
- 芯片组：0x10029ad10 ldr q0 ← 0x679eb0 存 [x29-0x90]，0x10029ad18 mov/movk 尾巴存 [x29-0x80]，
  匹配后 mov w1,#1（4350C2 组）。两段一起换成 N56 的 device type。
- 机型：0x1002fbd98 第 0 项，q0 ← 0x67b294 存 [sp]，0x1002fbda8 尾巴存 [sp+0x10]，匹配后 w8=0。
- MWS：WCM 分发器（0x1005c9024 起）尾调用的四个处理函数入口改成 mov w0,#1; ret。
BlueTool 取设备 s1（12.5.8 系统）上的原件，宿主 codesign 保留元数据重签（补 DER entitlements）。
"""
from core.patch import Patch
from patches.device.t7000.impl.rootfs.bluetoothd import N56_DEVICE_TYPE, RETURN_HANDLED, device_type, identity_edits
from patches.system.ios16.impl.rootfs.common import put, sign, source, system, system_a
from patches.lib.userland import macho_patch

MWS_SLOTS = (
    (0x5CA470, bytes.fromhex("ff4301d1f65702a9")),  # MWS Channel Parameters
    (0x5CA5F4, bytes.fromhex("ff0303d1f85f08a9")),  # MWS External Frame Config
    (0x5CA898, bytes.fromhex("ff0301d1f44f02a9")),  # MWS Signaling
    (0x5CB164, bytes.fromhex("ff4302d1f85f05a9")),  # MWS Scan Freq Table
)


def patch_data(source, product=N56_DEVICE_TYPE):
    return macho_patch.edit(source, identity_edits((0x679EB0, 0x29AD18), (0x67B294, 0x2FBDA8), product)
                            + tuple((offset, before, RETURN_HANDLED) for offset, before in MWS_SLOTS), "bluetoothd")


def build(ctx, src):
    daemon = src.out / "bluetoothd"
    daemon.write_bytes(patch_data((src.os_root() / "usr/sbin/bluetoothd").read_bytes(), device_type(ctx)))
    tool = src.out / "BlueTool"
    tool.write_bytes(system_a(ctx, "usr/sbin/BlueTool"))
    hashes = {name: sign(path) for name, path in (("bluetoothd", daemon), ("BlueTool", tool))}
    (src.out / "bluetoothd.cdhashes").write_text("".join(f"{h}\n" for h in hashes.values()))
    return hashes


def deploy(rd, mnt, src):
    for name in ("bluetoothd", "BlueTool"):
        put(rd, src.out / name, f"{mnt}/usr/sbin/{name}")


class Bluetoothd(Patch):
    id = "rootfs.bluetoothd"
    layer = "rootfs"
    role = "overlay"
    feature = "bluetooth"
    requires = ("rootfs.base_stream",)
    note = "bluetoothd 认 N56 + 12 原生 BlueTool"

    def apply(self, ctx, art=None):
        src = source(ctx)
        ctx.patch_reports[self.id] = build(ctx, src)
        deploy(ctx.ssh, system(ctx), src)
