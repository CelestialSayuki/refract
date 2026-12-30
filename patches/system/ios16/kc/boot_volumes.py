"""tvOS 16.6 的 APFS 2142.140.9：按设备树的显式路径选 System/Data 卷，做法见 shared/kc/boot_volumes.py。"""
from patches.shared.kc import boot_volumes
from patches.shared.kc.boot_volumes import Layout


class BootVolumes(boot_volumes.BootVolumes):
    id = "kc.boot_volumes"
    layout = Layout("2142.140.9", 0xfffffff006bbcec4, 0xaa1703e0,           # x23
                   role_lookup=0xfffffff006b57270, containers=(0xfffffff006bbcb70, 0xfffffff006bbcbd0),
                   get_property=0xfffffff006b576ac,
                   ready=0xfffffff006bbce0c, error=0xfffffff006bbcd9c,
                   entry=0xaa1903e0, buffer=0xaa1c03e2, release=(0xd2800019,),   # x25；x28；x25
                   regions=((0xfffffff006bbc978, 0x6fc, "289cd11da22c51ae2588f4875f4dc722888bccc3a8aae5b26bee9ce33449c63f"),
                            (0xfffffff006b576ac, 0x100, "00226625befccbc3d91c2ab50720fc7ff509a8c2dced19e0cca625492d2c7b60"),
                            (0xfffffff006b57270, 0x60, "a52cc542690acec4857973dc6c7d751c8ce5dc61b5b403826df2f53f3bf0c3c2")))
