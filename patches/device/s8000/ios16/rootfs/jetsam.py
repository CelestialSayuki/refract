"""N66 的 jetsam 表：2 GB 内存，只取原机的机型信息、几个全局内存参数和网页进程的上限，见 shared/rootfs/jetsam.py。"""
from patches.shared.rootfs import jetsam

GLOBAL = ("System", "Override", "Global")


class Jetsam(jetsam.Jetsam):
    id = "rootfs.jetsam"
    capacity = "2048"
    values = (
        ("PListDevice",),
        *((*GLOBAL, name) for name in ("KernelHighWaterMark", "DarkBootSystemUIHardLimit", "UserReclaimableLimit")),
        *(path for path in jetsam.NATIVE_VALUES if path[0] == "XPCService"),
    )
