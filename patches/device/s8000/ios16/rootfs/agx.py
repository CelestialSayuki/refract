"""A9 的 Metal 驱动 AGXMetalA9：iPhone 8 Plus 的系统镜像只有 A11 的，从同版本 iPad 5 的共享缓存派生成独立库，资源取自它的系统卷。"""
import shutil

from core.patch import Patch
from patches.lib.userland import macho_patch
from patches.system.ios16.rootfs import derive
from patches.system.ios16.rootfs.common import put, record, recorded, source, system

BUNDLE = "System/Library/Extensions/AGXMetalA9.bundle"
LIBRARY = f"/{BUNDLE}/AGXMetalA9"
# ObjC 元数据里相邻的两个 32 位整数，合起来正好像缓存地址
NUMBERS = {0x200000001, 0x200000010, 0x200000018, 0x200000020}


class Agx(Patch):
    id = "rootfs.agx"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "A9 的 Metal 驱动，取自 iPad 5 同版本"

    def signing_inputs(self, ctx):
        return recorded(ctx, "agx")

    def apply(self, ctx, art=None):
        src, pad, rd, dest = source(ctx), source(ctx, "j71s"), ctx.ssh, f"{system(ctx)}/{BUNDLE}"
        work = src.out / "agx"
        library = derive.same_version(pad.shared_cache, src, {LIBRARY: {"numbers": NUMBERS}}, work)[LIBRARY]
        macho_patch.sign(library, *macho_patch.PAGE_4K, *macho_patch.SHA256, identifier="com.apple.AGXMetalA9")
        bundle = work / "bundle"
        shutil.copytree(pad.os_root() / BUNDLE, bundle, ignore=shutil.ignore_patterns("_CodeSignature"))
        rd.sh(f'rm -rf "{dest}"')
        rd.deploy_path(str(bundle), dest, uid=0, gid=0)
        put(rd, library, f"{system(ctx)}{LIBRARY}")
        record(src, "agx", [macho_patch.cdhash(library)])
