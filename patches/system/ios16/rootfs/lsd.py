"""lsd 补 com.apple.security.iokit-user-client-class = [AppleMobileFileIntegrityUserClient]。

lsd（不进沙盒、无该授权）读 System/Library/xpc/extensions.plist 时要开 AMFI user client 查 trust cache，
平台 profile 对不进沙盒的进程按这项授权放行 user client 类，N56 上被拒
（"System Policy: lsd deny(1) iokit-open-user-client AppleMobileFileIntegrityUserClient"）→ 扩展点 cache 读不到
（extensionKit Code=12）→ 建 LaunchServices 库时 framework 声明的扩展点全缺，417 个 appex 被忽略
（含 com.apple.posterkit.provider → PosterBoard 无海报、Setup 无壁纸）。
misagent / cryptexd / launchd_cache_loader 就是这样声明 AMFI user client 的。只加这一项，其余原样。

已有 Data16 要让 lsd 重建库（删 LaunchServices csstore）；新建的 Data16 首次开机自然重建。
"""
import os
import plistlib
import re
import subprocess
import tempfile

from core.patch import Patch
from patches.system.ios16.impl.rootfs.common import put, source, system

KEY = "com.apple.security.iokit-user-client-class"
CLASS = "AppleMobileFileIntegrityUserClient"


def build(src):
    src.out.mkdir(parents=True, exist_ok=True)
    out = src.out / "lsd"
    out.write_bytes((src.os_root() / "usr/libexec/lsd").read_bytes())
    raw = subprocess.run(["codesign", "-d", "--entitlements", ":-", str(out)],
                         capture_output=True, check=True).stdout
    ents = plistlib.loads(raw)
    ents[KEY] = [CLASS]
    with tempfile.NamedTemporaryFile(suffix=".plist", delete=False) as tmp:
        tmp.write(plistlib.dumps(ents))
    try:
        # A8 内核只认 4K 页签名；identifier/requirements/flags 沿用原件，entitlements 换成补过的（含 DER）
        subprocess.run(["codesign", "-s", "-", "-f", "--pagesize", "4096",
                        "--preserve-metadata=identifier,requirements,flags",
                        "--entitlements", tmp.name, "--generate-entitlement-der", str(out)],
                       check=True, capture_output=True)
    finally:
        os.unlink(tmp.name)
    os.chmod(out, 0o755)
    info = subprocess.run(["codesign", "-dvvv", str(out)], capture_output=True, text=True).stderr
    cdhash = re.search(r"CDHash=([0-9a-f]{40})", info).group(1)
    (src.out / "lsd.cdhashes").write_text(cdhash + "\n")
    return cdhash


def deploy(rd, mnt, src):
    put(rd, src.out / "lsd", f"{mnt}/usr/libexec/lsd")


class Lsd(Patch):
    id = "rootfs.lsd"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "lsd 声明 AMFI user client（扩展点缓存可读，壁纸扩展可用）"

    def apply(self, ctx, art=None):
        src = source(ctx)
        ctx.patch_reports[self.id] = build(src)
        deploy(ctx.ssh, system(ctx), src)
