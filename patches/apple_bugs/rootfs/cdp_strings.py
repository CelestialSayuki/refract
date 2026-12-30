"""iCloud 登录页显示键名：CoreCDP 按“对方设备 + 密码类型”拼键，但 iPhone / iPad 等只有数字密码（PASSCODE）的文案。

对方设备用的是普通密码时查 PASSWORD 键就落空。缺的 PASSWORD 键直接用同一语言的 PASSCODE 文案（占位符一致），不自己翻译。
13～15 一种语言一个 Localizable.strings，16 合成一张 Localizable.loctable。
"""
from pathlib import Path
import plistlib

from core.overlay import SourceItem, SourceOverlay

FRAMEWORK = "System/Library/PrivateFrameworks/CoreCDP.framework"
PREFIXES = ("REMOTE_SECRET_ENTRY_TITLE_SPECIFIC_", "REMOTE_SECRET_ENTRY_MESSAGE_OTHER_", "REMOTE_SECRET_ENTRY_MESSAGE_SAME_")


def complete(table):
    """返回补好的表；已有的键一律不动。"""
    added = {key.replace("PASSCODE", "PASSWORD"): value for key, value in table.items()
             if key.startswith(PREFIXES) and "PASSCODE" in key}
    return {**added, **table}


class CDPStrings(SourceOverlay):
    id = "apple.cdp_strings"
    versions = ("ios13", "ios14", "ios15", "ios16")
    note = "补齐 iCloud 登录页缺的密码文案"

    def _tables(self, ctx):
        root = Path(ctx.mount_userland())
        return {str(path.relative_to(root)): path for pattern in ("*.lproj/Localizable.strings", "Localizable.loctable")
                for path in sorted((root / FRAMEWORK).glob(pattern))}

    def items_for(self, ctx):
        return [SourceItem(source="derive:strings", dest=dest, op="copy", depends_on_signing=False,
                           mode=0o644, uid=0, gid=0, check={"plist": True}) for dest in self._tables(ctx)]

    def derive(self, ctx, name, item):
        output = Path(ctx.wk("cdp-strings")) / item.dest
        output.parent.mkdir(parents=True, exist_ok=True)
        table = plistlib.loads(self._tables(ctx)[item.dest].read_bytes())
        if item.dest.endswith(".loctable"):         # {语言: 表}，另有一项记来源
            table = {key: complete(value) if key != "LocProvenance" else value for key, value in table.items()}
        else:
            table = complete(table)
        output.write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
        return str(output)
