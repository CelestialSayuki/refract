"""iCloud 登录页显示键名：13.7 的 CoreCDP 按“对方设备 + 密码类型”拼键，但 iPhone / iPad 只有数字密码（PASSCODE）的文案。

对方设备用的是普通密码时查 PASSWORD 键就落空。缺的 PASSWORD 键直接用同一语言的 PASSCODE 文案（占位符一致），不自己翻译。
"""
import plistlib
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay

FRAMEWORK = "System/Library/PrivateFrameworks/CoreCDP.framework"
PREFIXES = ("REMOTE_SECRET_ENTRY_TITLE_SPECIFIC_", "REMOTE_SECRET_ENTRY_MESSAGE_OTHER_", "REMOTE_SECRET_ENTRY_MESSAGE_SAME_")


def complete(table):
    """返回补好的表；已有的键一律不动。"""
    added = {key.replace("PASSCODE", "PASSWORD"): value for key, value in table.items()
             if key.startswith(PREFIXES) and "PASSCODE" in key}
    return {**added, **table}


class CDPStrings(SourceOverlay):
    id = "rootfs.cdp_strings"
    feature = "core"
    note = "补齐 iCloud 登录页缺的密码文案"

    def _tables(self, ctx):
        root = Path(ctx.mount_rootfs("j96"))
        return {str(path.relative_to(root)): path for path in sorted((root / FRAMEWORK).glob("*.lproj/Localizable.strings"))}

    def items_for(self, ctx):
        return [SourceItem(source="derive:strings", dest=dest, op="copy", depends_on_signing=False,
                           mode=0o644, uid=0, gid=0, check={"plist": True}) for dest in self._tables(ctx)]

    def derive(self, ctx, name, item):
        output = Path(ctx.wk("cdp-strings")) / item.dest
        output.parent.mkdir(parents=True, exist_ok=True)
        table = plistlib.loads(self._tables(ctx)[item.dest].read_bytes())
        output.write_bytes(plistlib.dumps(complete(table), fmt=plistlib.FMT_BINARY))
        return str(output)
