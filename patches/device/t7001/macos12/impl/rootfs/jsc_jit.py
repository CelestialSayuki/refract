"""JavaScriptCore 的 JIT 区只留一份可写可执行的映射，不再分成"写"和"执行"两份。

arm64e 的 JSC 在 JIT 里生成 BLRAB、RETAB 等带认证的跳转，A8X 没有 PAC，靠内核陷入处理（lse_emul.S 的 .Lpac）：
所在页用户态可写时原地换成等价的原生指令，每处只陷入一次；不可写时只能逐次模拟，约 0.7 微秒一次。

JSC 看到 commpage 报没有快速 JIT 权限切换（APRR），就用 mach_vm_remap 把 JIT 区再映射一份用来写，原来那份改成
r-x/r-x。于是执行的那份永远不可写，JIT 代码里的每次函数调用和返回都要陷入，页面脚本刚被编译时比不编译还慢。

FixedVMPoolExecutableAllocator 的构造函数（0x198837fa8）里，mach_vm_remap 失败时 JSC 自己就有退路：保留原来那份 rwx 的
MAP_JIT 区，直接往里写。这里让它总走这条路。代价是 JIT 区同时可写可执行，少了一层漏洞利用的障碍。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = (
    (0x1988384A8, 0x944D8A36, 0x52800020),     # bl mach_vm_remap → mov w0, #1（KERN_INVALID_ADDRESS，当作失败）
)


def apply(paths):
    return patch_words(paths, SITES)
