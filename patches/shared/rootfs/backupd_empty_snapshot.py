"""backupd 的 -[MBServiceCache addBackup:lastModified:] 遇到没有 backupUDID 的记录时走断言。
改为跳到函数收尾：x0 此时是 0，末尾那条 objc_msgSend 发给 nil，直接返回。"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch

SOURCE = "System/Library/PrivateFrameworks/MobileBackup.framework/backupd"


class BackupdEmptySnapshot(SourceOverlay):
    note = "允许旧 MBS 接口返回无备份标识的空记录"
    site = None         # 各系统填：(文件偏移, cbz x0 → 断言)
    after = "a00500b4"  # cbz x0 → 收尾，+0xb4
    items = (SourceItem(source="patch:backupd", dest=SOURCE, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        offset, before = self.site
        output = Path(ctx.wk(name))
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / SOURCE).read_bytes(),
                                            [(offset, bytes.fromhex(before), bytes.fromhex(self.after))], name))
        macho_patch.sign(output, macho_patch.PRESERVE)
        return str(output)
