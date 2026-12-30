"""14.8 的 APFS 1677.142.1：按设备树的显式路径选 System/Data 卷，做法见 shared/kc/boot_volumes.py。"""
from patches.shared.kc import boot_volumes
from patches.shared.kc.boot_volumes import Layout


class BootVolumes(boot_volumes.BootVolumes):
    id = "kc.boot_volumes"
    layout = Layout("1677.142.1", 0xfffffff006888af8, 0xaa1803e0,           # x24
                   role_lookup=0xfffffff0068384fc, containers=(0xfffffff0068888f4,),
                   get_property=0xfffffff0068387bc,
                   ready=0xfffffff006888b48, error=0xfffffff006888c40,
                   entry=0xaa1a03e0, buffer=0xf9401fe2)  # x26；[sp, #0x38]
