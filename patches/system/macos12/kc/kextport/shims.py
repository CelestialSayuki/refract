"""iOS 内核（xnu-8020 embedded 配置）没有、macOS kext 要用的接口：小段桩函数，接在移植 kext 的代码后。

每项是指令序列：int 为指令字，("bl"/"b", 内核符号) 为到 iOS 内核的调用。语义对齐 macOS：
- csr_check：与内核 csrctl（kc/xnu/csr.c）同一活动配置 0xfef（不含 APPLE_INTERNAL），
  不含的位返回 EPERM；两边不一致时 launchd 会把所有系统服务当成非系统服务。
- _MALLOC/_FREE（macOS 老接口，embedded 已删）：kalloc_data / kfree_data_addr（按地址释放，不需要大小）；
  M_NOWAIT=1、M_ZERO=4 与 Z_NOWAIT/Z_ZERO 同值。
- csproc_disable_enforcement / csfg_get_supplement_*：embedded 没有补充签名，返回空。
- AMFI 的 proc 版接口（iOS AMFI 没导出）：用内核的 task 级 entitlement 接口实现；isHardeningEnabled /
  isCodeDirectoryHashInJitCache 恒 false。
"""
import struct

from patches.lib.epitaxy import isa

RET = 0xd65f03c0
PROLOGUE = [0xa9be7bfd, 0x910003fd, 0xa90153f3]          # stp x29,x30,[sp,#-32]!; mov x29,sp; stp x19,x20,[sp,#16]
EPILOGUE = [0xa94153f3, 0xa8c27bfd, RET]                 # ldp x19,x20,[sp,#16]; ldp x29,x30,[sp],#32; ret

SHIMS = {
    "_csr_check": [0x5281fde1, 0x6a210001, 0x52800020, 0x1a8003e0, RET],   # mov w1,#0xfef; bics w1,w0,w1; mov w0,#1; csel w0,wzr,w0,eq
    "__MALLOC": [0x528000a1, 0x0a010041, ("b", "_kalloc_data_external")],           # mov w1,#5; and w1,w2,w1
    "__FREE": [("b", "_kfree_data_addr_external")],
    "_csproc_disable_enforcement": [RET],
    "_csfg_get_supplement_cdhash": [0xd2800000, RET],                                # mov x0,#0
    "_csfg_get_supplement_platform_binary": [0x52800000, RET],
    # AMFIEntitlementGetBool(proc, key, bool *out) → IOReturn：*out = IOTaskHasEntitlement(proc_task(proc), key)
    "__ZN24AppleMobileFileIntegrity22AMFIEntitlementGetBoolEP4procPKcPb":
        PROLOGUE + [0xaa0103f3, 0xaa0203f4, ("bl", "_proc_task"), 0xaa1303e1,       # mov x19,x1; mov x20,x2; …; mov x1,x19
                    ("bl", "_IOTaskHasEntitlement"), 0x39000280, 0x52800000] + EPILOGUE,   # strb w0,[x20]; mov w0,#0
    # copyEntitlement(proc, key) → 带引用的 OSObject
    "__ZN24AppleMobileFileIntegrity15copyEntitlementEP4procPKc":
        PROLOGUE + [0xaa0103f3, ("bl", "_proc_task"), 0xaa1303e1,
                    ("bl", "__ZN12IOUserClient21copyClientEntitlementEP4taskPKc")] + EPILOGUE,
    "__ZN24AppleMobileFileIntegrity18isHardeningEnabledEv": [0x52800000, RET],
    "__ZN24AppleMobileFileIntegrity29isCodeDirectoryHashInJitCacheEP4procPKh": [0x52800000, RET],
}

# iOS 14 的内核没有 IOTaskHasEntitlement：copyClientEntitlement(task, key) == kOSBooleanTrue，再虚调用 release
GET_BOOL = "__ZN24AppleMobileFileIntegrity22AMFIEntitlementGetBoolEP4procPKcPb"
GET_BOOL_14 = PROLOGUE + [
    0xaa0103f3, 0xaa0203f4, ("bl", "_proc_task"), 0xaa1303e1,
    ("bl", "__ZN12IOUserClient21copyClientEntitlementEP4taskPKc"),
    ("ldr8", "_kOSBooleanTrue"), 0xf9400108,                        # x8 = 引用 → 变量；ldr x8, [x8]
    0xeb08001f, 0x1a9f17e8, 0x39000288,                             # cmp x0, x8; cset w8, eq; strb w8, [x20]
    0xb4000080, 0xf9400008, 0xf9401508, 0xd63f0100,                 # cbz x0, +16; x0->release()
    0x52800000] + EPILOGUE


def assemble(name, at, ksyms):
    out = b""
    code = GET_BOOL_14 if name == GET_BOOL and "_IOTaskHasEntitlement" not in ksyms else SHIMS[name]
    for item in code:
        pc = at + len(out)
        if isinstance(item, int):
            out += struct.pack("<I", item)
            continue
        op, sym = item
        if op == "ldr8":
            va = ksyms[sym]
            out += struct.pack("<II", isa.adrp(pc, va, 8), 0xf9400108 | (va & 0xfff) // 8 << 10)
            continue
        out += struct.pack("<I", (isa.bl if op == "bl" else isa.b)(pc, ksyms[sym]))
    return out
