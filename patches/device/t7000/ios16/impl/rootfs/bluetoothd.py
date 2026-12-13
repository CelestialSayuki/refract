"""16.7.16 bluetoothd 认 N56（借 BCM_4350C2 组，枚举 1）并不下发 WCM 的 MWS 配置；BlueTool 用 12 原生的。

做法与 15（patches/device/t7000/ios15/impl/rootfs/bluetoothd.py）相同，只是偏移换成 8 Plus 20H392：
- 芯片组：0x10029ad10 ldr q0 ← 0x679eb0 存 [x29-0x90]，0x10029ad18 mov/movk 尾巴存 [x29-0x80]，
  匹配后 mov w1,#1（4350C2 组）。两段一起换成 N56 的 device type。
- 机型：0x1002fbd98 第 0 项，q0 ← 0x67b294 存 [sp]，0x1002fbda8 尾巴存 [sp+0x10]，匹配后 w8=0。
- MWS：WCM 分发器（0x1005c9024 起）尾调用的四个处理函数入口改成 mov w0,#1; ret。
BlueTool 取设备 s1（12.5.8 系统）上的原件，宿主 codesign 保留元数据重签（补 DER entitlements）。
"""
from patches.device.t7000.ios16.impl.rootfs.common import OUT, os_root, put, sign, system_a

# 蓝牙产品类型（20 字节）。N56 = BCM_4350C2 组，枚举 1；N61 同一颗芯片，只是身份字节不同。
# 设备清单可用 bluetooth_product_type 覆盖；尾部四条指令由最后 4 字节现算。
N56_DEVICE_TYPE = bytes.fromhex("21a4d740953b746cec1360a18c6ad1bcff246dd0")
RETURN_HANDLED = bytes.fromhex("20008052c0035fd6")  # mov w0,#1; ret

# (偏移, 原字节, 目标类型)：前两项与后两项分别写产品类型的前 16 字节与尾巴
TAIL_SLOTS = ((0x29AD18, bytes.fromhex("68549e52a885a272")),
              (0x2FBDA8, bytes.fromhex("a81a8e52888bb572")))
TYPE_SLOTS = ((0x679EB0, bytes.fromhex("94005630427bf66340961950594dfdca")),
              (0x67B294, bytes.fromhex("f2281db3d48d320762314a16f0b2d337")))
MWS_SLOTS = (
    (0x5CA470, bytes.fromhex("ff4301d1f65702a9")),  # MWS Channel Parameters
    (0x5CA5F4, bytes.fromhex("ff0303d1f85f08a9")),  # MWS External Frame Config
    (0x5CA898, bytes.fromhex("ff0301d1f44f02a9")),  # MWS Signaling
    (0x5CB164, bytes.fromhex("ff4302d1f85f05a9")),  # MWS Scan Freq Table
)


def encode_tail(product):
    """产品类型最后 4 字节 → mov w8,#low16 ; movk w8,#high16,lsl#16。"""
    low = int.from_bytes(product[16:18], "little")
    high = int.from_bytes(product[18:20], "little")
    return ((0x52800008 | low << 5).to_bytes(4, "little")
            + (0x72A00008 | high << 5).to_bytes(4, "little"))


def patches_for(product):
    tail = encode_tail(product)
    return ([(off, before, product[:16]) for off, before in TYPE_SLOTS[:1]]
            + [(TAIL_SLOTS[0][0], TAIL_SLOTS[0][1], tail)]
            + [(off, before, product[:16]) for off, before in TYPE_SLOTS[1:]]
            + [(TAIL_SLOTS[1][0], TAIL_SLOTS[1][1], tail)]
            + [(off, before, RETURN_HANDLED) for off, before in MWS_SLOTS])


def patch_data(source, product=N56_DEVICE_TYPE):
    data = bytearray(source)
    for offset, before, after in patches_for(product):
        if data[offset:offset + len(before)] != before:
            raise ValueError(f"bluetoothd patch before 不匹配: 0x{offset:x}")
        data[offset:offset + len(after)] = after
    return data


def build(ctx):
    OUT.mkdir(parents=True, exist_ok=True)
    daemon = OUT / "bluetoothd"
    hex_ = ctx.t["device"].get("bluetooth_product_type") or N56_DEVICE_TYPE.hex()
    daemon.write_bytes(patch_data((os_root() / "usr/sbin/bluetoothd").read_bytes(),
                                  bytes.fromhex(hex_)))
    tool = OUT / "BlueTool"
    tool.write_bytes(system_a(ctx, "usr/sbin/BlueTool"))
    hashes = {name: sign(path) for name, path in (("bluetoothd", daemon), ("BlueTool", tool))}
    (OUT / "bluetoothd.cdhashes").write_text("".join(f"{h}\n" for h in hashes.values()))
    return hashes


def deploy(rd, mnt):
    for name in ("bluetoothd", "BlueTool"):
        put(rd, OUT / name, f"{mnt}/usr/sbin/{name}")
