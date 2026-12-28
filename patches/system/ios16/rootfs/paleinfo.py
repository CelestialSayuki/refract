"""paleinfo 用户态助手（照 15 rootfs/paleinfo_runtime）：patches/shared/impl/rootfs/paleinfo/paleinfo.c 编成
/usr/libexec/refract-paleinfo 放 System16，cdhash 进 trust cache（rootfs/paleinfo.cdhashes）。

--print / --export / --exec 与 15 相同，数据来自内核 kc.paleinfo_runtime 的 AMFI 私有调用 0x1000。
16 编译差异：Darwin 22；flags 跟越狱布局（rootless 0x82 / rootful 0x81）。
rootless 由 bootstrap-init.sh 开机 --export 后复制到 /var/jb/.palera1n/paleinfo；rootful 由 launchd 任务 --exec 包裹。
"""
import re
import subprocess

from core.jailbreak_mode import selected_mode
from core.patch import Patch
from patches.system.ios16.impl.rootfs.common import REPO, put, source, system

SRC = REPO / "patches/shared/impl/rootfs/paleinfo"
HEADERS = REPO / "tools/palera1n-kpf/include"
DEVICE_PATH = "/usr/libexec/refract-paleinfo"


def build(flags, src, release="22."):
    work = src.out / "paleinfo"
    work.mkdir(parents=True, exist_ok=True)
    obj, output = work / "paleinfo.o", work / "refract-paleinfo"
    sdk = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True).strip()
    subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-ios12.0", "-isysroot", sdk,
                    "-Wno-incompatible-sysroot", "-Wno-deprecated-declarations", "-march=armv8-a",
                    "-mno-outline-atomics", f"-DREFRACT_PALEINFO_FLAGS={flags}", f'-DREFRACT_DARWIN_RELEASE="{release}"',
                    "-O2", "-Wall", "-Wextra", "-Werror", "-c", f"-I{HEADERS}", str(SRC / "paleinfo.c"), "-o", str(obj)], check=True)
    subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-ios12.0", "-nostdlib",
                    "-Wno-incompatible-sysroot", str(obj), str(SRC / "paleinfo-libSystem-ios12.tbd"),
                    "-Wl,-e,_main", "-Wl,-platform_version,ios,12.0,12.0", "-o", str(output)], check=True)
    subprocess.run(["codesign", "-s", "-", "-f", "--timestamp=none", "--identifier", "com.refract.ios16.paleinfo",
                    "--entitlements", str(SRC / "runtime.entitlements"), str(output)], check=True, capture_output=True)
    info = subprocess.run(["codesign", "-d", "-vvvvv", str(output)], capture_output=True, text=True).stderr
    cdhash = re.search(r"CDHash=([0-9a-f]{40})", info).group(1)
    (src.out / "paleinfo.cdhashes").write_text(cdhash + "\n")
    output.chmod(0o755)
    return output, cdhash


def deploy(rd, mnt, flags, src, release="22."):
    output, cdhash = build(flags, src, release)
    put(rd, output, f"{mnt}{DEVICE_PATH}")
    return dict(path=DEVICE_PATH, flags=hex(flags), cdhash=cdhash)


class Paleinfo(Patch):
    id = "rootfs.paleinfo"
    layer = "rootfs"
    role = "overlay"
    feature = "palera1n"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.launchd_cache",)
    note = "paleinfo 助手：内核 AMFI 0x1000 实时导出（照 15）"

    def apply(self, ctx, art=None):
        flags = 0x81 if selected_mode(ctx.t) == "rootful" else 0x82
        ctx.patch_reports[self.id] = deploy(ctx.ssh, system(ctx), flags, source(ctx))
