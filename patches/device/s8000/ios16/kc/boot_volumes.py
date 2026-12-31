"""iPad 5（J71s）16.7.16 的 APFS 2142.140.9：按设备树的显式路径选 System/Data 卷，做法见 shared/kc/boot_volumes.py。"""
from patches.shared.kc import boot_volumes
from patches.shared.kc.boot_volumes import Layout


class BootVolumes(boot_volumes.BootVolumes):
    id = "kc.boot_volumes"
    layout = Layout("2142.140.9", 0xfffffff0065e0560, 0xaa1703e0,           # x23
                    role_lookup=0xfffffff00657495c, containers=(0xfffffff0065e020c, 0xfffffff0065e026c),
                    get_property=0xfffffff006574d98,
                    ready=0xfffffff0065e04a8, error=0xfffffff0065e0438,
                    entry=0xaa1903e0, buffer=0xaa1c03e2, release=(0xd2800019,),   # x25；x28；x25
                    regions=((0xfffffff0065e0014, 0x6fc, "77243dec102bb89c9c191e8d44cf91feebb8cb29aa4b16d9db8420f55dd36f78"),
                             (0xfffffff006574d98, 0x100, "ed339d925bef68758bd162aa9db34069a2ba0012870dd6b74c1d8ccf22b1dfd4"),
                             (0xfffffff00657495c, 0x60, "a2b8f6255b18c9d77ed6186cd16f9ec19bf77c028c845a2d9a09e2940f97e034")))
