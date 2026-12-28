"""15.8.8 的 backupd 改哪里，做法见 shared/rootfs/backupd_empty_snapshot.py。"""
from patches.shared.rootfs import backupd_empty_snapshot


class BackupdEmptySnapshot(backupd_empty_snapshot.BackupdEmptySnapshot):
    id = "rootfs.backupd_empty_snapshot"
    site = (0xed48, "400800b4")
