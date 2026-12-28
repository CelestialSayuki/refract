"""iOS 13 内核启动补丁（替代 Kernel64Patcher 的 -b13 -n）。

-b13：bypassFirmwareValidate（绕过 Image4 固件校验，3 处）；
-n：  disableTouchidSensor（让 AppleBiometricSensor 的 _sepTransactResponse 相关函数直接返回）。
移植自 edwin170/Kernel64Patcher，按内容/xref 定位，与设备无关；对 iOS 13 内核逐字节
对齐该工具。本项目只用到这两个补丁。
"""
from . import patchfinder as pf

_NOP = 0xD503201F
_RET = 0xD65F03C0
_MOV_W0_0 = 0x52800000


def bypass_firmware_validate_13(buf):
    first = buf.find(b"Image4: Encrypted payloads are not supported")
    if first < 0:
        raise ValueError('找不到 "Image4: Encrypted payloads are not supported"')
    ref = pf.xref64_kernel(buf, 0, len(buf), first)
    if not ref:
        raise ValueError("找不到 Image4 加密载荷字符串的 xref")
    pf.w32(buf, ref + 0x50, _NOP)
    pf.w32(buf, ref - 0x50, _NOP)

    second = buf.find(b"Image4: Payload hash check failed")
    if second < 0:
        raise ValueError('找不到 "Image4: Payload hash check failed"')
    ref2 = pf.xref64_kernel(buf, 0, len(buf), second)
    if not ref2:
        raise ValueError("找不到 Image4 哈希校验字符串的 xref")
    pf.w32(buf, ref2 - 0x08, 0x17FFFF96)      # B 回退到成功分支


def disable_touchid_sensor(buf):
    s = buf.find(b"_sepTransactResponse")
    if s < 0:
        raise ValueError('找不到 "_sepTransactResponse"')
    ref = pf.xref64_kernel(buf, 0, len(buf), s)
    if not ref:
        raise ValueError("找不到 _sepTransactResponse 的 xref")
    func = pf.bof64(buf, 0, ref)
    pf.w32(buf, func, _MOV_W0_0)              # mov w0, #0
    pf.w32(buf, func + 0x4, _RET)             # ret


_PATCHES = {
    "-b13": bypass_firmware_validate_13,
    "-n": disable_touchid_sensor,
}


def patch(data, flags):
    """data: 解密后的内核；flags: 如 ["-b13", "-n"]（按序施加）→ 打完补丁的 bytes。"""
    buf = bytearray(data)
    for flag in flags:
        fn = _PATCHES.get(flag)
        if fn is None:
            raise ValueError(f"未实现的内核补丁开关：{flag}")
        fn(buf)
    return bytes(buf)
