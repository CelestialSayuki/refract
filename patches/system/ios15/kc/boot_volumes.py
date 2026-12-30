"""15.8.8 的 APFS 1934.142.1：按设备树的显式路径选 System/Data 卷，做法见 shared/kc/boot_volumes.py。"""
from patches.shared.kc import boot_volumes
from patches.shared.kc.boot_volumes import Layout


class BootVolumes(boot_volumes.BootVolumes):
    id = "kc.boot_volumes"
    layout = Layout("1934.142.1", 0xfffffff0067b234c, 0xaa1703e0,           # x23
                   role_lookup=0xfffffff00674dad4, containers=(0xfffffff0067b2060, 0xfffffff0067b2124),
                   get_property=0xfffffff00674de9c,
                   ready=0xfffffff0067b2424, error=0xfffffff0067b24e0,
                   entry=0xaa1b03e0, buffer=0xaa1903e2, release=(0xd280001a,),   # x27；x25；x26
                   regions=((0xfffffff0067b1e6c, 0x71c, "698bb49a7ad453c4ebac7bce1084daa1d70c89da870ae75aa25cc8a8ebc81d4c"),
                            (0xfffffff00674de9c, 0x100, "98e7c35e29b85d92336565e31f110816c8c37242613a09c7b1c3cc4bf0a0bf29"),
                            (0xfffffff00674dad4, 0x60, "364aa246bdda826ba609f27ef2833e4d44976797649eee18fe77e2a3828c09e2")))
