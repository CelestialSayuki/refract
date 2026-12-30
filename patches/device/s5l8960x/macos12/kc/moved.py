"""J85 的内核（J96 15.8.8 + 12.5.8 搬来的 A7 驱动）里，不能从 iPad Air 2 的（ipad5b）换算的地址（见 patches/lib/kernel/same_build.py）。

键是 Air 2 的地址。只有 GPU 和显示驱动：A7 用 AGXG3、AppleH6ADBE0，是另一份代码，挂钩点的原指令也不同，见 xnu_sites.py。
值按搬完驱动的内核写（kc/base.py）。
"""
_VTABLE, _NEW_VTABLE = 0xfffffff006f31d28, 0xfffffff007a39f68       # AGXSharedUserClient，ZTV+0x10

MOVED = {
    0xfffffff00668259c: 0xfffffff00574e5e0,       # AGXDevice::getTargetAndMethodForIndex
    0xfffffff0066a5e60: 0xfffffff005776380,       # AGXSharedUserClient::externalMethod
    0xfffffff00667d0dc: 0xfffffff006670db4,       # 命令队列的 externalMethod：A7 用 IOAcceleratorFamily2 里的
    0xfffffff006cb50d0: 0xfffffff006847400,       # getBlock：A7 用 IOMobileFramebufferLegacy 的
    0xfffffff006cb425c: 0xfffffff00560b548,       # AppleH6ADBE0::setDigitalOutMode
    **{_VTABLE + 8 * slot: _NEW_VTABLE + 8 * slot for slot in (0, 14, 168)},
    0xfffffff0054b0157: 0xfffffff004da4157,       # AMFI 授权名字符串：搬驱动时 __PRELINK_TEXT 整段下移过
}
