"""lsd 补 com.apple.security.iokit-user-client-class = [AppleMobileFileIntegrityUserClient]。

lsd（不进沙盒、无该授权）读 System/Library/xpc/extensions.plist 时要开 AMFI user client 查 trust cache，
平台 profile 对不进沙盒的进程按这项授权放行 user client 类，N56 上被拒
（"System Policy: lsd deny(1) iokit-open-user-client AppleMobileFileIntegrityUserClient"）→ 扩展点 cache 读不到
（extensionKit Code=12）→ 建 LaunchServices 库时 framework 声明的扩展点全缺，417 个 appex 被忽略
（含 com.apple.posterkit.provider → PosterBoard 无海报、Setup 无壁纸）。
misagent / cryptexd / launchd_cache_loader 就是这样声明 AMFI user client 的。只加这一项，其余原样。

已有 Data16 要让 lsd 重建库（删 LaunchServices csstore）；新建的 Data16 首次开机自然重建。
"""
from pathlib import Path
import plistlib
import subprocess

from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch

LSD = "usr/libexec/lsd"
ENTITLEMENT = {"com.apple.security.iokit-user-client-class": ["AppleMobileFileIntegrityUserClient"]}


class Lsd(SourceOverlay):
    id = "rootfs.lsd"
    feature = "core"
    note = "lsd 声明 AMFI user client（扩展点缓存可读，壁纸扩展可用）"
    items = (SourceItem(source="patch:lsd", dest=LSD, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("lsd")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes((Path(ctx.mount_userland()) / LSD).read_bytes())
        own = plistlib.loads(subprocess.run(["codesign", "-d", "--entitlements", ":-", str(output)], capture_output=True, check=True).stdout)
        entitlements = output.with_suffix(".entitlements")
        entitlements.write_bytes(plistlib.dumps(own | ENTITLEMENT))
        # identifier、requirements、flags 沿用原件，entitlements 换成补过的（含 DER）
        macho_patch.sign(output, "--preserve-metadata=identifier,requirements,flags", "--generate-entitlement-der", *macho_patch.PAGE_4K,
                         entitlements=entitlements, verify=True)
        return str(output)
