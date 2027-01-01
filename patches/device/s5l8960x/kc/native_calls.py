"""J72：12.5.8 驱动里推断不出接收者的虚调用。地址都是 12.5.8 的，供 native.py 合并。

前半是 12 那些代码自己的事实（谁是谁），与目标版本无关；后半 TARGET 按目标版本分。
"""
import struct

from core import firmware
from patches.device.s5l8960x.kc.native_source import K12_PATH
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes import steps
from patches.lib.kernel.merged_kc import MergedKC

_K = 0xfffffff000000000
_all = lambda cls, *rows: {_K | a: cls for a in rows}
_fields = lambda cls, *rows: {(owner, off): cls for owner, off in rows}

VXE = "com.apple.driver.AppleVXE380"
AGX, ADBE, DPTX = "com.apple.AGXG3", "com.apple.driver.AppleH6ADBE0", "com.apple.driver.AppleSamsungDPTX"
SMARTIO = "com.apple.driver.AppleS5L8960XSmartIO"
CLPC = "com.apple.driver.AppleS5L8960XCLPC"
SHIM, SHIM_KEXT = "AppleBCMWLANBusInterfaceHSICShim", "com.apple.driver.AppleBCMWLANBusInterfaceHSICShim"
FACTORY = "plain@0xfffffff0074f2ef8"                                            # 显示管线的部件工厂（非 OSObject）
BUF, MMU = "plain@heap:0x1", "plain@heap:0x2"                                          # 视频编码里的两个结构（H264IOSurfaceBuf、AppleVXE380MMUManager），不是对象
PRIVATE = "plain@0x0"                                                           # 显示驱动自己的非 OSObject 类，槽不移位（近亲同处也不移）；本机工厂返回 NULL

FIELD_SEEDS = {
    # DP 控制器的事件日志（16 起日志类和命令门移位不同，标成命令门会把“清空”调成“初始化”，读 ioreg 就 panic）
    **_fields("IODPEventLog", ("IOAVController", 0xf0)),
    # 显示
    **_fields("IOCommandGate", ("IOMobileFramebuffer", 0xb78)),
    **_fields("IONotifier", ("AppleDisplayPipe", 0xb90), ("AppleDisplayPipe", 0xd220)),
    **_fields(PRIVATE, ("AppleDisplayPipe", 0x1130), ("AppleDisplayPipe", 0x1138), ("IOMFBColorManagerDriver_Impl", 0x438), ("IOMFBColorManagerDriver_Impl", 0x440)),
    **_fields("ADBE0Driver", ("IOMFBColorManagerDriverH6", 0x458)),
    **_fields("IOMFBColorManagerDriverH6", ("AppleDisplayPipe", 0xeb0)),
    # GPU：资源、映射
    **_fields("AGXResource", *(("AGXRenderTargetMemory", x) for x in (0x100, 0x110, 0x128, 0x140, 0x158)), ("AGXParameterManagement", 0x40)),
    **_fields("AGXParameterBufferBlockPhysical", ("AGXParameterManagementPhysical", 0x100), ("AGXParameterBufferBlockPhysical", 0x10)),        # 块链表
    **_fields("AGXSharedGartTableBackingG3ThruG9", ("AGXAccelerator", 0x18e8)),
    **_fields("AGXFastRenderTargetG3_B0", ("AGXCommandQueue", 0x698), ("AGXGLContext", 0x10d8)),
    **_fields("AGXTimeStampQueue", ("AGXCommandQueue", 0x6b0), ("AGXGLContext", 0x10f8)),
    **_fields("AGXAllocationList", ("AGXGLContext", 0x1830)),
    **_fields("AGXMemoryMap", ("AGXAccelerator", 0xce8), ("AGXAccelerator", 0xd00), ("AGXAccelerator", 0x1b48), ("AGXAccelerator", 0x1b50), ("AGXPerfCtrSamplerPreG10", 0x50),
              ("AGXShared", 0x130), ("AGXResource", 0x40), ("AGXParameterManagementPhysical", 0x220), ("plain@0xfffffff007595570", 0x18),
              *(("AGXFirmware", x) for x in (0x28, 0x98, 0x108, 0x298, 0x3b8, *range(0xa30, 0xa90, 8)))),
    **_fields("AGXParameterManagement", ("AGXAccelerator", 0xc88)),               # 链表头，下一个在 +0x1f8
    **_fields("IONotifier", ("AGXAccelerator", 0xd30)),
    **_fields("AppleARMFunction", ("AGXFirmware", 0x640)),
    **_fields("AppleARMIODevice", ("IOGraphicsAccelerator2", 0x2f0)),
    # 视频编码、USB
    **_fields("IOSurfaceRoot", ("AppleVXE380Driver", 0xb8)), **_fields("AppleVXE380Driver", ("AppleVXE380UserClient", 0xd8)),
    **_fields("IOUSBHostDevice", ("AppleBCMWLANHSICDevice", 0x88)), **_fields("IOUSBHostInterface", (SHIM, 0x90)),
    **_fields("IOSurface", (BUF, 0x20)), **_fields("IOMemoryDescriptor", (BUF, 0x28)), **_fields("IOMemoryMap", (BUF, 0x30)),
    **_fields("IORangeAllocator", (MMU, 0x30)), **_fields("IODMACommand", (MMU, 0x38)),
    # SmartIO：+0x4c8 是 provider（AppleA7IOPNub）+0x88 里的那个；DMA 控制器的 +0x4a0 是 nub 给的 AppleSmartIO
    **_fields("AppleA7IOP", ("AppleSmartIO", 0x4c8)),
    **_fields("AppleSmartIOFirmware", ("AppleSmartIO", 0x4d0)),
    **_fields("AppleSmartIO", ("AppleSmartIODMAController", 0x4a0), ("AppleSmartIOEndpoint", 0x48)),
    **_fields("AppleSmartIODMAController", ("AppleSmartIODMA", 0x22c8)),
    **_fields("AppleSmartIOAESAccelerator", ("AppleSmartIOAES", 0x19b0)),
    # DP 控制器自己的：链路校准表、按频率调时钟的平台函数
    **_fields("AppleSamsungDPTXLinkCalibration", ("AppleSamsungDPTXController", 0x158)),
    **_fields("AppleARMFunction", ("AppleSamsungDPTXControllerS5L8940X", 0x400)),
    # 参数队列。显示管线那个没找到存入处，按两处用法认的（26 号从指针带回积压数、30 号返回错误码，都和这个类的一样）
    **_fields("IOMFBParamFIFODriver", ("IOMFBParamFIFO", 0x210), ("AppleDisplayPipe", 0xef8)),
    # Wi-Fi：日志流（总线接口 +0xa8 那个）、命令器的总线接口
    **_fields("CCLogStream", ("AppleBCMWLANCore", 0x1db0)),
    **_fields("AppleBCMWLANBusInterface", ("AppleBCMWLANCommander", 0xd8)),
}
SLOT_RET = {
    (FACTORY, 0x68): "IOMFBColorManagerDriverH6", (FACTORY, 0x90): PRIVATE, (FACTORY, 0x98): PRIVATE,
    ("IOSurface", 0xc8): "IOMemoryDescriptor",
    ("IOUSBHostInterface", 0x5f8): "IOUSBHostDevice",
    ("AGXAccelerator", 0x930): "AGXSharedGartTableBackingG3ThruG9",
    ("AGXAccelerator", 0x938): "AGXFastRenderTargetG3_B0",
}
EXT_RET = {
    0xfffffff008130dd8: "IOAVCommandGate", 0xfffffff0081311c4: "IOAVAsyncEventSource", 0xfffffff007c775f8: "IODMAEventSource",
    0xfffffff00873eddc: "AGXAllocation", 0xfffffff00873f0c4: "AGXAllocation", 0xfffffff008732ea0: "AGXMemoryMap",
}
SITE_SEEDS = {                                                                  # 取槽那条 ldr → 接收者
    **_all("IOMemoryMap", 0x8155b3c, 0x8224f80, 0x8207cb4, 0x8207ea0, 0x8745350, 0x874b688, 0x874c364, 0x8757284, 0x86ee78c, 0x86eb7cc, 0x86f5ab0, 0x86f62b0),
    **_all("IOBufferMemoryDescriptor", 0x8207e84, 0x8209ab0),
    **_all("IOFilterInterruptEventSource", 0x8209c44, 0x8209ccc, 0x815621c, 0x8747b8c, 0x874989c, 0x87498b4, 0x8749980),     # GPU 的在 AGXAccelerator+0xd78 数组里
    **_all("OSIterator", 0x8155fbc), **_all("IOAVAsyncEventSource", 0x81567d8, 0x815687c, 0x815690c),
    **_all("AppleARMFunction", 0x821f150, 0x821f248, 0x821f3f8, 0x821f418),
    **_all("ALSS", 0x821d7d4, 0x8221c08),
    **_all("PixelBacklightModulator", 0x82199ec, 0x8219a0c, 0x8219a2c, 0x8219a4c, 0x821b88c, 0x821b8f8, 0x821b92c, 0x821b970),      # AppleCLCD+0xc458
    **_all("ADBEParamFIFODriver", 0x8227570),                                   # 刚 new 出来的
    **_all("Block", 0x8229874, 0x8229884),                                      # 读写寄存器，槽 22、23
    **_all("IONotifier", 0x82209c8),                                            # 匹配通知回调的最后一个参数，remove
    **_all("AGXMemoryMap", 0x87573d4, 0x8757458, 0x8757480, 0x876390c),
    **_all("AGXResource", 0x87548d8, 0x87548ec, 0x8755164, 0x8755178, 0x87555a0, 0x87555b4, 0x8755be4, 0x8755bf8, 0x8778c6c, 0x87693f4, 0x876961c, 0x8769fec),    # 队列的资源数组、渲染目标的
    **_all("AGXParameterManagement", 0x8749a08),
    **_all("IOService", 0x877d6cc),
    **_all("AppleCLPC", 0x854d6d0, 0x854f858, 0x854ff64, 0x8554d08, 0x8555ec0, 0x855f0e8),   # 各部件 +0x30 存的主对象
    **_all("AppleVXE380UserClient", 0x86f3f04), **_all("AppleVXE380Driver", 0x86f3d1c), **_all("IOCommandGate", 0x86f22fc),
    **_all("IOSurface", 0x86f29a4, 0x86fcee4, 0x86fcf24),                       # 用户客户端按编号查到的，用完放掉
    **_all("IOSurface", 0x855011c),                                             # 性能控制：换帧时框架递来的图层，查它是不是系统界面的（CAWindowServerSurface）
    **_all("IOMemoryDescriptor", 0x86ee7ac),                                    # 内存信息 +0、+8
    **_all("AppleSmartIOAESAccelerator", 0x83eea9c),
    **_all("ApplePMGR", 0x848304c, 0x8483058),                                  # 在命令门里跑的转发函数
    **_all("AppleBaseband", 0x848e1e8, 0x848e244, 0x848e138, 0x848e184, 0x848e194, 0x848e1a4, 0x848e1c0, 0x848e1d4, 0x848e1fc, 0x848e20c, 0x848e228),                              # 用户客户端的分派目标
    **_all("CCLogStream", 0x805e2ac), **_all("CCLogPipe", 0x805dfc8), **_all("AppleBCMWLANCoreFirmwareLoader", 0x8017a2c),
    **_all("AppleBCMWLANBusInterface", 0x806c4b0),
    **_all("IOSerialStreamSync", 0x8070384, 0x80704bc, 0x80705f4, 0x807060c, 0x8070624, 0x8071810, 0x8071874, 0x8071900, 0x8071930),      # 蓝牙串口，占用、放开、发事件
    **_all("IOMemoryDescriptor", 0x80a96dc, 0x80a990c),                         # 收发函数的缓冲区，getLength
    **_all("IOAccelSubmitter2", 0x874d4d8, 0x874d54c),
    **_all("AGXParameterBufferBlockPhysical", 0x87758c8, 0x8775c94, 0x8776934),
    **_all("IOAccelBlockFencePort2", 0x877e740), **_all("IOAccelDeviceShmem2", 0x874faa4, 0x874fab8, 0x874fd4c),
}
LOAD_SEEDS = {                                                                  # 从结构、数组里取出对象的 ldr → 类
    **_all("AGXMemoryMap", 0x8762450, 0x8762484, 0x87625cc, 0x87627b4, 0x87627e8, 0x8762930, 0x8762b18, 0x8762b4c, 0x8762c94),   # 块列表 +0x10
}
CALL_SEEDS = {                                                                  # bl/blr → 返回的类
    **_all("OSArray", 0x820ce50, 0x820ce68, 0x820ce80),
    **_all("IOService", 0x82241dc, 0x877d6e8),
    **_all("IOMemoryMap", 0x877c31c), **_all("OSSerialize", 0x877da4c),
}
RECEIVER_SEEDS = {                                                              # 函数 → {参数下标: 类}
    DPTX: {0xfffffff008160ebc: {1: "IODPDevice"}, 0xfffffff008160428: {2: "IOAVDMACommand"}},
    ADBE: {0xfffffff00820e854: {0: "OSArray"}, 0xfffffff00820fb20: {0: "IOSurface"}, 0xfffffff008217e60: {0: "AppleDisplayPipe"}, 0xfffffff008217eac: {0: "AppleDisplayPipe"}},
    AGX: {0xfffffff008776838: {0: "AGXParameterManagementPhysical"}, 0xfffffff008776f30: {1: "AGXMemoryMap"}, 0xfffffff008777110: {1: "AGXMemoryMap"},
          0xfffffff00877edac: {1: "AGXParameterBufferBlock"}, 0xfffffff008782f98: {1: "AGXRenderTargetMemory"}},
    SHIM_KEXT: {0xfffffff0080a9074: {0: SHIM}, 0xfffffff0080a90d0: {0: SHIM}, 0xfffffff0080a9d74: {0: SHIM}},
    VXE: {0xfffffff0086f3a4c: {0: "AppleVXE380Driver"}, 0xfffffff0086f57c0: {0: BUF, 1: "IOSurface"}, 0xfffffff0086f5f9c: {0: BUF, 2: "IOSurfaceRoot"},
          **{_K | f: {0: BUF} for f in (0x86f5b6c, 0x86f5d04, 0x86f5e90, 0x86f631c, 0x86f6464)},             # 最后一个取编号，17 里从 +0xc 挪到 +0x10
          0xfffffff0086f5294: {0: MMU, 1: "IOMemoryDescriptor"}, 0xfffffff0086f5364: {0: MMU, 1: "IOMemoryDescriptor"}, 0xfffffff0086f564c: {0: MMU}},
    SMARTIO: {0xfffffff0083e6eec: {0: "AppleSmartIO"}, 0xfffffff0083e7b90: {0: "AppleSmartIO"}},
}
# 看着像取虚槽、其实不是对象：MIEDriver+0x10 是 Block::init 存的寄存器映射地址
SETTLED = {_K | a: "MIEDriver+0x10 是寄存器映射的虚拟地址" for a in (
    0x8228714, 0x822872c, 0x8228c10, 0x8228c30, 0x8228e7c, 0x8228e88, 0x8228e94, 0x8228ea4, 0x82291bc, 0x82291d4)}

SETTLED_CALLS = {0xfffffff008218fdc: "PLCHandler+0x18 没人写过，它的初始化函数一律返回不支持"}

IDLE = {"com.apple.iokit.IOAcceleratorFamily": "旧加速器家族：没有 IOKitPersonalities，基类 IOGraphicsAccelerator 是抽象类而 12 里没有子类，也没有别的 kext 调进来"}
# IOSurface、IOSurfaceRoot 从 14 起成了普通函数的虚函数（12 的槽号）；common.py 里没有、视频编码要用的：
# 19 加锁、20 解锁、41 按名字取属性（多了一个参数、结果要放掉，见 PROPERTY）、68 设备加锁、69 设备解锁（按函数内容逐条对过）；IOSurfaceRoot 170 新建（苹果留的同参数包装）
SURFACE = {14: {19: 0x6083048, 20: 0x60834a8, 41: 0x608526c, 68: 0x60853d4, 69: 0x6085430}, 15: {19: 0x5ef7e24, 20: 0x5ef82a8, 41: 0x5efa250, 68: 0x5efa3b0, 69: 0x5efa40c},
           16: {19: 0x670f440, 20: 0x670f92c, 41: 0x6712854, 68: 0x67129b4, 69: 0x6712a10}, 17: {19: 0x668573c, 20: 0x6685c40, 41: 0x6688ed4, 68: 0x6688f70, 69: 0x6688fc8}}
CREATE = {14: 0x608bb70, 15: 0x5f013cc, 16: 0x671c0f8, 17: 0x6692a24}
# AppleA7IOP 的槽：各版自带的 AppleT7000SmartIO 有同样的调用，逐处对过（14 的 0x66d878c、0x66d8f54，15 的 0x65d584c、0x65d58b4、0x65d636c、0x65d6018 等）。
# 15 起的版本差异表把收发那几个排错了位，没对过的一并撤掉
IOP = {14: {167: 168, 182: 183}, **dict.fromkeys((15, 16, 17), {167: 168, 168: 170, 169: 171, 170: 172, 175: 178, 176: 179, 182: 188})}
IOP_UNSURE = {14: (), **dict.fromkeys((15, 16, 17), (177, 178, 179, 180, 181, 183, 184))}
# DP 设备的 196 在 14 起没了，原来只是补上 x1=1 再调 197（14、15 是 204，16、17 是 205）
WORDS = {v: {0xfffffff008161118: (0xf9431108, (load, 0x52800021))} for v, load in {14: 0xf9433108, 15: 0xf9433108, 16: 0xf9433508, 17: 0xf9433508}.items()}
# 17 的 IOSlaveProcessor 不再自己建工作循环：+0x90 改放命令门，start 里用 getWorkLoop 的结果去挂它。
# SmartIO 的 getWorkLoop 原来直接取 +0x90，会把命令门当工作循环交出去；改成和自带的 AppleT7000SmartIO 一样，用 provider 的（IOService 的缺省做法）
WORK_LOOP = (0xa9bf7bfd, 0x910003fd, 0xf9400008, 0xf941b908, 0xd63f0100,         # getProvider
             0xb4000080, 0xf9400008, 0xf941bd08, 0xd63f0100, 0xa8c17bfd)         # 有就调它的 getWorkLoop
# 按名字取属性：旧的只收名字，返回的不用放；新的还要一个写版本号的地方，返回的多持有一次引用。这里只看有没有，看完放掉
PROPERTY = {0xfffffff008550120: ((0xaa0203e0, 0xd10043ff, 0x910003e2), 0),                         # mov x0, x2; sub sp, sp, #0x10; mov x2, sp
            0xfffffff008550128: ((0xf90003e0, 0xb4000080, 0xf9400008, 0xf9401508, 0xd63f0100,       # str x0, [sp]; 不空就 release
                                  0xf84107e0, 0xf100001f), 0)}                                      # ldr x0, [sp], #0x10; cmp x0, #0
HOOKS = {**{v: {CLPC: PROPERTY} for v in (14, 15, 16, 17)}, 17: {CLPC: PROPERTY, SMARTIO: {0xfffffff0083e8000: (WORK_LOOP, 0)}}}
HOOKED = {17: {0xfffffff0083e8000: "整条换掉了，见 HOOKS"}}

# 15 的日志流只剩一个指针，日志选项从 +0x138 搬到了 [+0x90]+0x58（common.py 的 INNER）。12 的 Wi-Fi 驱动每打一条日志都直接读它看级别，
# 接收者大多推不出来（取自各种私有结构），所以按写法认：取 +0x138，接着读结果的 +8（级别）、+0x20～0x23（标志）。选项结构本身各版没变
LOGGERS = ("com.apple.driver.AppleBCMWLANCoreLegacy", "com.apple.driver.AppleBCMWLANBusInterfaceHSIC", SHIM_KEXT)


def log_options():
    """{取日志选项的 ldr: (原指令, 分两级取的两条)}。"""
    kernel, out = Kernel(firmware.get(K12_PATH)), {}
    merged = MergedKC(kernel)
    for bundle in LOGGERS:
        stub = merged.stub_of(bundle)
        code = struct.unpack(f"<{stub.size // 4}I", merged.code(stub))
        for i, x in enumerate(code):
            if x & 0xfffffc00 == 0xf9409c00 and _reads_options(code, i + 1, x & 31):                # ldr xT, [xN, #0x138]
                t = x & 31
                out[stub.code + 4 * i] = x, (0xf9404800 | x & 0x3ff, 0xf9402c00 | t << 5 | t)
    return out


def _reads_options(code, i, t):
    """顺着往下看，xT 头一次被用到是不是读日志选项的字段。"""
    for _ in range(14):
        x = code[i]
        if x >> 26 == 5:                                                                            # b
            i = isa.branch_target(x, 4 * i) // 4
            continue
        if x & 0x3b000000 == 0x39000000 and x >> 5 & 31 == t:                                       # 带立即数的 ldr/str，基址是 xT
            return x >> 22 & 3 == 1 and (x >> 10 & 0xfff) << (x >> 30) in (8, *range(0x20, 0x24))
        if t in (x & 31, x >> 5 & 31, x >> 16 & 31) and x & 0x7f000000 not in (0x34000000, 0x35000000, 0x54000000):
            return False
        i += 1
    return False


def amend(found, gone, direct, version):
    """版本差异表 found 和删掉的槽 gone 里，协处理器基类排错的几段换成对过的；direct 是改成直接调用的。"""
    if version > 14:
        table = found["slots"]["AppleA7IOP"]
        rows = {i: j for i, j in steps.slot_map(table).items() if i not in IOP_UNSURE[version]} | IOP[version]
        found["slots"] = {**found["slots"], "AppleA7IOP": {**table, "map": [[i, j, 1] for i, j in sorted(rows.items())]}}
    if version == 17:  # 清空事件缓冲（12 的槽 23）对不上：17 把清成员对象的虚调用改成了直接清三个字段
        table = found["slots"]["IODPEventLog"]
        found["slots"] = {**found["slots"], "IODPEventLog": {**table, "map": sorted(table["map"] + [[23, 25, 1]])}}
    gone.setdefault("AppleA7IOP", set()).update(IOP_UNSURE[version])
    gone["AppleA7IOP"].difference_update(IOP[version])
    direct.update({**{("IOSurface", s): _K | a for s, a in SURFACE[version].items()}, ("IOSurfaceRoot", 170): _K | CREATE[version]})


def apply(out, version):
    for name in ("SLOT_RET", "EXT_RET", "SITE_SEEDS", "LOAD_SEEDS", "CALL_SEEDS", "SETTLED", "SETTLED_CALLS", "IDLE"):
        out[name] = {**out.get(name, {}), **globals()[name]}
    receivers = out["RECEIVER_SEEDS"] = {b: dict(v) for b, v in out["RECEIVER_SEEDS"].items()}
    for b, rows in RECEIVER_SEEDS.items():
        for f, args in rows.items():
            receivers.setdefault(b, {})[f] = {**receivers.get(b, {}).get(f, {}), **args}
    kept = {"AppleA7IOP": IOP[version]}
    out["KEPT_VSLOTS"] = {**out["KEPT_VSLOTS"], **{cls: {**out["KEPT_VSLOTS"].get(cls, {}), **rows} for cls, rows in kept.items()}}
    out["WORDS"] = {**out["WORDS"], **WORDS.get(version, {})}
    out["HOOKS"] = {**out["HOOKS"], **{b: {**out["HOOKS"].get(b, {}), **rows} for b, rows in HOOKS.get(version, {}).items()}}
    out["SETTLED"].update(HOOKED.get(version, {}))
    if version == 15:
        out["WORDS"] = {**out["WORDS"], **log_options()}
        out["TRAMPS"] = {LOGGERS[0]: 3072}
