from patches.shared.rootfs import backupd_empty_snapshot


class BackupdEmptySnapshot(backupd_empty_snapshot.BackupdEmptySnapshot):
    id = "rootfs.backupd_empty_snapshot"
    site = (0xbfbc, "800500b4")
    after = "800300b4"  # +0x70
