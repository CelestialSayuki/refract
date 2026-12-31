"""移植进来的 macOS 蓝牙驱动（mac_kexts_extra 带了串口传输时）：等固件灌完再占串口，不读写 NVRAM。

NVRAM 与 iOS 共用、common 分区只有约 2KB，还存着 sep.art：驱动里的 "/options" 路径改掉后取不到节点，
各处（18 处 fromPath）都有空指针判断，等同没有这些变量。用户态 bluetoothd 的写入另由它自己的文件处理。

传输驱动启动和重试时会先断芯片电源 200ms 再上电（SetBTRS），关闭时断电（SetBTPD）：Mac 的芯片固件在 ROM 里，
这里的固件却是 BlueTool 刚灌进 RAM 的，断电后芯片退回 115200 的空 ROM，3M 的 HCI Reset 只换来一串 00
（iPad mini 2 / BCM4324B5 串口日志）。光是在 start() 里创建 function-power_enable 也会断电：PMU 的 GPIO 函数
初始化时先写一次默认值，这里是 0。所以把名字改掉不让它创建，三个上下电函数直接返回成功，电源只由 BlueTool 管。
"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel, write_output
from patches.system.macos12.kc.kextport.build import UART_BLUETOOTH
from patches.system.macos12.kc.syscalls import ENTRY, sysent

SOURCE = Path(__file__).with_name("bluetooth_ready.c")
CALL = 8                    # old creat，两边都没有
PREFIX = "com.apple.iokit.IOBluetooth"
OPTIONS = b"\0/options\0"
POWER = b"\0function-power_enable\0"
PACIBSP = 0xd503237f
# 都在 HostControllerTransport 里，+0x138 是 function-power_enable
POWER_CYCLE = struct.pack("<3I", 0xf9409c00, 0xb4000500, 0xb9000fff)  # SetBTRS：ldr x0,[x0,#0x138]; cbz; str wzr,[sp,#0xc]
POWER_ON = struct.pack("<2I", 0xb81fc3a8, 0xf9409c00)                 # SetBTPU：stur w8,[x29,#-4]; ldr x0,[x0,#0x138]
POWER_OFF = struct.pack("<2I", 0xb81fc3bf, 0xf9409c00)                # SetBTPD：stur wzr,[x29,#-4]; ldr x0,[x0,#0x138]
RETURN_SUCCESS = struct.pack("<2I", 0x52800000, 0xd65f03c0)          # mov w0,#0; ret


def enclosing_function(code, words):
    """特征所在函数在代码里的起始偏移（开头的 pacibsp）。"""
    at = code.find(words)
    if at < 0 or code.find(words, at + 1) >= 0:
        raise ValueError("蓝牙电源函数的特征不是恰好一处")
    start = code.rfind(struct.pack("<I", PACIBSP), 0, at)
    if start < 0 or at - start > 0x20:
        raise ValueError("找不到蓝牙电源函数的开头")
    return start


class Bluetooth(Patch):
    id = "kc.bluetooth"
    layer = "kc"
    feature = "macos"
    after = ("kc.audit_sessions",)
    note = "macOS 串口蓝牙驱动：固件就绪后再匹配（系统调用 8），不碰 NVRAM，不断芯片电源"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        if UART_BLUETOOTH not in kernel.kexts:
            return art
        data = bytearray(kernel.data)
        changed = 0
        for name, info in kernel.kexts.items():
            if not name.startswith(PREFIX):
                continue
            size = info["_PrelinkExecutableSize"]
            start = kernel.offset(info["_PrelinkExecutableLoadAddr"], size)
            at = kernel.data.find(OPTIONS, start, start + size)
            if at >= 0:
                data[at + 2] = ord("-")                       # "/-ptions"
                changed += 1
                if kernel.data.find(OPTIONS, at + 1, start + size) >= 0:
                    raise ValueError(f"{name}：/options 不止一处")
        if changed != 4:                                      # Family、PacketLogger、Transport、UARTTransport
            raise ValueError(f"蓝牙驱动的 /options 找到 {changed} 处，应为 4")

        info = kernel.kexts[PREFIX + "HostControllerTransport"]
        size = info["_PrelinkExecutableSize"]
        start = kernel.offset(info["_PrelinkExecutableLoadAddr"], size)
        if kernel.data.count(POWER, start, start + size) != 1:
            raise ValueError("function-power_enable 不是恰好一处")
        data[kernel.data.find(POWER, start, start + size) + 1] = ord("-")   # "-unction-power_enable"

        text = next(s for s in kernel.ksegments(PREFIX + "HostControllerTransport")
                    if s["name"] == "__TEXT_EXEC")
        at = kernel.offset(text["vm"], text["fs"])
        code = bytes(data[at:at + text["fs"]])
        for words in (POWER_CYCLE, POWER_ON, POWER_OFF):
            start = at + enclosing_function(code, words)
            data[start:start + 8] = RETURN_SUCCESS

        symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
        objs = kcc.compile_sources([SOURCE], ctx.wk("bluetooth"))
        code, data_size, _ = kcc.link(objs, 0xfffffff000000000, 0, symbols)
        if data_size:
            raise ValueError("bluetooth_ready.c 不应有可写状态")
        base = allocate_prelink(kernel, len(code))
        code, _, labels = kcc.link(objs, base, 0, symbols)
        entry = next(v for k, v in labels.items() if k.lstrip("_") == "refract_bluetooth_ready")

        table, call = sysent(kernel)
        ret = struct.unpack("<2I", kernel.read(call(CALL), 8))[1]
        if call(CALL) != call(0) and ret != 0xd65f03c0:
            raise ValueError(f"系统调用 {CALL} 不是空桩")
        at = kernel.offset(table + CALL * ENTRY, ENTRY)
        struct.pack_into("<Q", data, at, entry)
        struct.pack_into("<hH", data, at + 20, 0, 0)
        off = kernel.offset(base, len(code))
        data[off:off + len(code)] = code
        return write_output(ctx.wk("bluetooth"), "kc.bluetooth.raw", data)
