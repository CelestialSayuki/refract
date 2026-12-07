"""16.7.16 bluetoothd 认 N56（借 BCM_4350C2 组，枚举 1）并不下发 WCM 的 MWS 配置；BlueTool 用 12 原生的。

做法与 15（patches/n56/ios15/impl/rootfs/bluetoothd.py）相同，只是偏移换成 8 Plus 20H392：
- 芯片组：0x10029ad10 ldr q0 ← 0x679eb0 存 [x29-0x90]，0x10029ad18 mov/movk 尾巴存 [x29-0x80]，
  匹配后 mov w1,#1（4350C2 组）。两段一起换成 N56 的 device type。
- 机型：0x1002fbd98 第 0 项，q0 ← 0x67b294 存 [sp]，0x1002fbda8 尾巴存 [sp+0x10]，匹配后 w8=0。
- MWS：WCM 分发器（0x1005c9024 起）尾调用的四个处理函数入口改成 mov w0,#1; ret。
BlueTool 取设备 s1（12.5.8 系统）上的原件，宿主 codesign 保留元数据重签（补 DER entitlements）。
"""
from core.native_device import DEVICES, native_device
from patches.n56.ios16.impl.rootfs.common import OUT, os_root, put, sign, system_a

N56_DEVICE_TYPE = bytes.fromhex("21a4d740953b746cec1360a18c6ad1bcff246dd0")
N56_TAIL = bytes.fromhex("e89f8452a80dba72")      # mov w8,#0x24ff; movk w8,#0xd06d,lsl#16
RETURN_HANDLED = bytes.fromhex("20008052c0035fd6")  # mov w0,#1; ret

PATCHES = (
    (0x679EB0, bytes.fromhex("94005630427bf66340961950594dfdca"), N56_DEVICE_TYPE[:16]),  # 芯片组表项
    (0x29AD18, bytes.fromhex("68549e52a885a272"), N56_TAIL),                              # 芯片组尾巴
    (0x67B294, bytes.fromhex("f2281db3d48d320762314a16f0b2d337"), N56_DEVICE_TYPE[:16]),  # 机型表项
    (0x2FBDA8, bytes.fromhex("a81a8e52888bb572"), N56_TAIL),                              # 机型尾巴
    (0x5CA470, bytes.fromhex("ff4301d1f65702a9"), RETURN_HANDLED),  # MWS Channel Parameters
    (0x5CA5F4, bytes.fromhex("ff0303d1f85f08a9"), RETURN_HANDLED),  # MWS External Frame Config
    (0x5CA898, bytes.fromhex("ff0301d1f44f02a9"), RETURN_HANDLED),  # MWS Signaling
    (0x5CB164, bytes.fromhex("ff4302d1f85f05a9"), RETURN_HANDLED),  # MWS Scan Freq Table
)


def patches_for(model="N56"):
    product = DEVICES[model].product_type
    tail = int.from_bytes(product[16:], "little")
    instructions = ((0x52800008 | ((tail & 0xffff) << 5)).to_bytes(4, "little") +
                    (0x72a00008 | ((tail >> 16) << 5)).to_bytes(4, "little"))
    return tuple((offset, before, product[:16] if i in (0, 2) else instructions if i in (1, 3) else after)
                 for i, (offset, before, after) in enumerate(PATCHES))


def patch_data(source, model="N56"):
    data = bytearray(source)
    for offset, before, after in patches_for(model):
        if data[offset:offset + len(before)] != before:
            raise ValueError(f"bluetoothd patch before 不匹配: 0x{offset:x}")
        data[offset:offset + len(after)] = after
    return data


def build(ctx):
    OUT.mkdir(parents=True, exist_ok=True)
    model = native_device(ctx).model
    daemon = OUT / f"bluetoothd.{model.lower()}"
    daemon.write_bytes(patch_data((os_root() / "usr/sbin/bluetoothd").read_bytes(), model))
    tool = OUT / "BlueTool"
    tool.write_bytes(system_a(ctx, "usr/sbin/BlueTool"))
    hashes = {name: sign(path) for name, path in (("bluetoothd", daemon), ("BlueTool", tool))}
    (OUT / "bluetoothd.cdhashes").write_text("".join(f"{h}\n" for h in hashes.values()))
    return hashes


def deploy(ctx, rd, mnt):
    model = native_device(ctx).model
    put(rd, OUT / f"bluetoothd.{model.lower()}", f"{mnt}/usr/sbin/bluetoothd")
    put(rd, OUT / "BlueTool", f"{mnt}/usr/sbin/BlueTool")
