"""iOS 16：底表是 System16 自带的 8 Plus（D21）表。合成规则见 patches.device.t7000.impl.rootfs.jetsam。"""
import plistlib

from patches.device.t7000.impl.rootfs.jetsam import PLIST, deploy


def apply(rd, mnt, model="N56"):
    return deploy(rd, mnt, plistlib.loads(rd.sh(f'cat "{mnt}/{PLIST.format("D21")}"')),
                  model=model)
