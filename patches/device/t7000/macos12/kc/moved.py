"""iPad mini 4 的 15.8.8 内核（ipad5）里，不能从 iPad Air 2 的（ipad5b）换算的地址（见 patches/lib/kernel/same_build.py）。

只有 GPU 和显示两个驱动：A8X 用 AGXG4G、AppleH7GADBE0，A8 用 AGXG4P、AppleH7ADBE0，源码相同、各编一次。
函数按指令特征找（跳转、adrp、add/ldr 的立即数不比）：入口起 80 条全部相同，而且是唯一的一处。
虚表从 AGXSharedUserClient 的两处构造函数（0xfffffff006680454、0xfffffff0066b4670）的 adrp/add 解出，
它的第 14 槽（free）、第 168 槽（externalMethod）正好是换算出来的 IOAccelSharedUserClient2::free 和下面的 externalMethod。
"""
_VTABLE, _NEW_VTABLE = 0xfffffff006f31d28, 0xfffffff006f35650       # AGXSharedUserClient，ZTV+0x10

MOVED = {
    0xfffffff00668259c: 0xfffffff00669063c,       # AGXDevice::getTargetAndMethodForIndex
    0xfffffff0066a5e60: 0xfffffff0066b3870,       # AGXSharedUserClient::externalMethod
    0xfffffff00667d0dc: 0xfffffff00668b17c,       # AGXCommandQueue::externalMethod
    0xfffffff006cb50d0: 0xfffffff006cb10d0,       # AppleMobileADBE0::getBlock
    0xfffffff006cb425c: 0xfffffff006cb025c,       # AppleMobileADBE0::setDigitalOutMode
    **{_VTABLE + 8 * slot: _NEW_VTABLE + 8 * slot for slot in (0, 14, 168)},
}
