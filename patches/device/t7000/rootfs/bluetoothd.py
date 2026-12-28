"""bluetoothd 认机型（14/15/16 共用）：把两处现役机型的比较换成本机的 product-id。

两个机型判定都把 20 字节 product-id 拆成两段比较：前 16 字节从表里 ldr q0，末 4 字节由紧邻的 mov/movk 拼出，
写进同一个栈槽，两段必须一起改。借用的是 BCM_4350C2 芯片组的一项（BCM4345 在 14 起没有对应项）和机型表第 0 项（N66），
原字节各版本相同，只有偏移不同。固件由 BlueTool 下载，14 起的 BlueTool 不含 BCM4345B0 Barbera 固件，须同时部署 16H88 的。
"""
import struct

# DeviceTree /product product-id，MobileGestalt 用它识别机型（N56 = product type 0x6795fa5e）。
N56_DEVICE_TYPE = bytes.fromhex("21a4d740953b746cec1360a18c6ad1bcff246dd0")
CHIPSET = bytes.fromhex("94005630427bf66340961950594dfdca"), bytes.fromhex("68549e52a885a272")
MODEL = bytes.fromhex("f2281db3d48d320762314a16f0b2d337"), bytes.fromhex("a81a8e52888bb572")
RETURN_HANDLED = bytes.fromhex("20008052c0035fd6")  # mov w0,#1; ret


def device_type(ctx):
    return bytes.fromhex(ctx.t["device"].get("bluetooth_product_type") or N56_DEVICE_TYPE.hex())


def identity_edits(chipset, model, product=N56_DEVICE_TYPE):
    """chipset / model = (表项偏移, 尾巴偏移)。"""
    low, high = struct.unpack("<HH", product[16:20])
    tail = struct.pack("<II", 0x52800008 | low << 5, 0x72A00008 | high << 5)      # mov w8,#低16 ; movk w8,#高16,lsl#16
    return tuple(edit for (slot, end), (key, rest) in ((chipset, CHIPSET), (model, MODEL))
                 for edit in ((slot, key, product[:16]), (end, rest, tail)))
