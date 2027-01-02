"""系统镜像写入 System（Ramdisk.write_system），SystemOS / AppOS 两个 cryptex 展平进 Preboot 目录。

拿不到 Cryptex1 票据，不能挂镜像：镜像里 /System/Cryptexes/{OS,App} 指向 ../../private/preboot/Cryptexes/*，内容直接放进去。
/private/preboot 是系统自己的 Preboot 卷（slots_device.create_preboot）：dyld 开机时先按设备树卷表挂上它，再找共享缓存。
容器里原来就有 Preboot 卷的机型不建，也不挂原机的，/private/preboot 是 System 上的普通目录；以前装的系统也是这样。
dyld 在 cryptex 嫁接失败时退回 /System/Library/Caches/com.apple.dyld/，那里建指向展平 cryptex 的链接。
"""
from core import log, rootread
from core.patch import Patch, select, stream_skip
from patches.system.ios16.rootfs import dyld_cache
from patches.system.ios16.rootfs.common import source, system


class BaseStream(Patch):
    id = "rootfs.base_stream"
    layer = "rootfs"
    role = "stream"
    note = "系统镜像 + 展平 cryptex"

    def apply(self, ctx, art=None):
        rootread.require_owner_access()
        mnt, rd, src = system(ctx), ctx.ssh, source(ctx)
        if rd.sh(f"test -f {mnt}/.refract-{ctx.t['version']}-rootfs && echo yes || true").strip() == b"yes":
            return
        log.log(f'写入 {ctx.t["os_version"]} 系统 → s{ctx.t["mounts"]["system_b"]}…')
        cryptexes = {f"private/preboot/Cryptexes/{name}": str(src.image(f"cryptex_{name.lower()}")) for name in ("OS", "App")}
        # 系统有自己的 Preboot 卷时 cryptex 在那个卷上，进不了 System 镜像
        graft = replace = None
        if b" on /mnt6/private/preboot " not in rd.sh("/sbin/mount"):
            graft, replace = cryptexes, self._cache(ctx, src)
        if not rd.write_system(str(src.image("os")), skip=stream_skip(ctx), graft=graft, replace=replace):
            for prefix, root in cryptexes.items():
                rd.deploy_path(root, f"{mnt}/{prefix}", skip=stream_skip(ctx, prefix))
        rd.sh(f"ln -sfn ../../../private/preboot/Cryptexes/OS/System/Library/Caches/com.apple.dyld "
              f"{mnt}/System/Library/Caches/com.apple.dyld && touch {mnt}/.refract-{ctx.t['version']}-rootfs && sync")

    def _cache(self, ctx, src):
        """提前做好改过的共享缓存。做不出来就照旧写原版，rootfs.dyld_cache 再改。"""
        if not any(p.id == "rootfs.dyld_cache" for p in select(ctx.t)["rootfs"]):
            return None
        log.log("先改好共享缓存，随系统一起写…")
        try:
            return dyld_cache.prepare(ctx, src)
        except (Exception, log.Die) as exc:
            log.warn(f"共享缓存没能提前改好，照旧写完系统再改：{exc}")
            return None
