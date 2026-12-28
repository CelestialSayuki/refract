"""开机任务 fips（/usr/libexec/cc_fips_test）跑 corecrypto POST；完整性自检对 libcorecrypto 代码段
算 HMAC 比对预存值，指令改写后必然不符（FIPS_POST failed，exit 230）。

cc_fips_test 没有 fips_mode 启动参数时默认模式为 2；改成 0x42（加 -N/--nointegrity 那一位），
其余 KAT 照跑。不用 fips_mode 启动参数：内核 corecrypto 也读它。
"""
import struct

BASE = 0x100000000
SITE = 0x100003694
OLD, NEW = 0x52800048, 0x52800848        # mov w8, #2 → mov w8, #0x42


def cc_fips_test(data):
    at = SITE - BASE
    if struct.unpack_from("<I", data, at)[0] != OLD:
        raise ValueError("cc_fips_test 不是 21G115 版本")
    struct.pack_into("<I", data, at, NEW)


FIXUPS = {"usr/libexec/cc_fips_test": cc_fips_test}
