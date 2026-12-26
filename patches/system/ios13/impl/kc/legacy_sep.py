"""旧 SEP 协议兼容：APFS 的 class-M 升级和密钥请求。"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel, write_output

# 密钥请求改走内核保留的旧编码器：第一条是一段转发代码，其余是调用它的地方
DATA = (
    (0xfffffff005f31c40, bytes(316),
     "ff8300d1fd7b01a9fd430091e30305aae40306aae50307aae61f42a9e82743a9e82700a90ab32294fd7b41a9ff830091c0035fd6ff8300d1fd7b01a9fd430091e50307aae61f"
     "42a9e82743a9e82700a91fb42294fd7b41a9ff830091c0035fd6ff0301d1fd7b03a9fdc30091e40306aae50307aae61f4829e8a744a9eaaf45a9ec3740f9e82700a9ea2f01a9"
     "ec1300f93aa52294fd7b43a9ff030191c0035fd6ff0301d1fd7b03a9fdc30091e30305aae40306aae50307aae64340b9e72740f9e82745a9ea6340b9ebb346a9ed3f40f9e827"
     "00a9ea1300b9ebb301a9ed1700f935a72294fd7b43a9ff030191c0035fd6ff4301d1fd7b04a9fd030191e40306aae50307aae62b40f9e75b40b9e82746a9ea2f47a9ec3748a9"
     "ee3f49a9e82700a9ea2f01a9ec3702a9ee3f03a9fba72294fd7b44a9ff430191c0035fd6"),
    (0xfffffff0067d1048, "d32a0094", "2683dd97"),
    (0xfffffff0067d11a8, "8d2b0094", "e282dd97"),
    (0xfffffff0067d13d8, "f3270094", "3282dd97"),
    (0xfffffff0067d1474, "cc270094", "0b82dd97"),
    (0xfffffff0067d1c00, "c0040054", "26000014"),
    (0xfffffff0067d354c, "5e2d0094", "bd79dd97"),
    (0xfffffff0067d360c, "342e0094", "9a79dd97"),
    (0xfffffff006904154, "1c000094", "20008052"),
    (0xfffffff00690429c, "caffff97", "20008052"),
)


def build(input_path, work):
    kernel = Kernel(input_path)
    patches = [
        # Finish the optional class-M upgrade through the existing APFS cleanup.
        (0xfffffff0069123d8, bytes.fromhex('686a40f9088d42f9'),
         struct.pack('<II', 0x52800008, 0x14000069)),
        # The installed SEP has no locker capability variable 7.
        (0xfffffff006a14d7c, bytes.fromhex('ff8300d1fd7b01a9'),
         struct.pack('<II', 0x52800000, 0xd65f03c0)),
    ]
    # Retain the existing DataB RPC compatibility hooks and their trampoline.
    patches.extend((a, b if isinstance(b, bytes) else bytes.fromhex(b), bytes.fromhex(c)) for a, b, c in DATA)
    data = bytearray(kernel.data)
    for address, before, after in patches:
        offset = kernel.offset(address, len(before))
        if data[offset:offset + len(before)] != before:
            raise ValueError(f"{address:#x} 原字节不符")
        data[offset:offset + len(after)] = after
    return write_output(work, "kc.legacy-sep.raw", data)


class KcLegacySep(Patch):
    id = "kc.legacy_sep"
    layer = "kc"
    feature = "core"
    requires = ('kc.j96_clean',)
    after = (
        'kc.native_drivers',
        'kc.wifi',
    )
    note = "旧 SEP 协议兼容"

    def apply(self, ctx, art):
        return build(art, ctx.wk("legacy-sep"))
