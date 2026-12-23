"""系统卷 /usr/libexec 里本项目自己编的小程序：屏幕键盘、Hardware 卷看守、Touch ID 录入、akd 身份 dylib。

以前随收尾 rootfs.finish（firstboot.prepare）一起装。finish 有断点，系统装好以后这些程序的源码再改，patch-rootfs
不会重装；也不能为此在装好的系统上重跑 finish：它往 /Library、/usr/local 这些 firmlink 落点写模板和配置，
设了 firmlink 以后 ramdisk 在里面 mkdir 报 EPERM。所以单拆成一个 overlay，只写系统卷上不经 firmlink 的
usr/libexec/<文件>（launchd 配置等仍由 finish 在首次安装时写）：
- 断点版本是各程序构建缓存键（source_digest）的合并摘要：源码或编译参数一变，patch-rootfs 就重装这几个程序，
  没变就按断点跳过。
- 部署的是各模块 build(ctx) 在工作目录里缓存的同一份产物，TrustCache（impl/rootfs/trustcache.py）收的也是它的
  cdhash：先 build 后 patch-rootfs 或反过来都一样，只要两步都跑了再启动。
- overlay 排在 finalize 之前，首次安装时也是先装程序、再由 finish 写配置，程序只装一次；refract-osk 的旧程序备份
  （.refract-backup）照旧只在设备上已有旧程序时才做。
data_volume 的 refract-systembag 不在这里：它和 apfs_boot_util 的包装由 rootfs.macos_data 一起装（要先把原程序改名）。
"""
from core.patch import Patch

TOOLS = ("hwvol", "oobe_keyboard", "touchid_enroll", "akd_identity")
LIBEXEC = "usr/libexec"


def _modules():
    import importlib
    return [importlib.import_module(f"patches.system.macos12.impl.rootfs.{name}") for name in TOOLS]


def _check_layer(layer):
    """层里只能有 usr/libexec 下的文件（不含子目录，usr/libexec/cups 就是 firmlink）。"""
    import os
    from core import log
    bad = []
    for here, dirs, files in os.walk(layer):
        rel = os.path.relpath(here, layer).replace(os.sep, "/")
        for name in dirs:
            path = name if rel == "." else f"{rel}/{name}"
            if path not in ("usr", LIBEXEC):
                bad.append(path + "/")
        for name in files:
            if rel != LIBEXEC:
                bad.append(name if rel == "." else f"{rel}/{name}")
    if bad:
        log.die(f"rootfs.macos_tools：{layer} 里有 {LIBEXEC} 以外的路径，装好的系统上可能是 firmlink 落点：{bad[:5]}")


class MacosTools(Patch):
    id = "rootfs.macos_tools"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    after = ("rootfs.macos_userland",)
    note = "系统卷 /usr/libexec 的自编程序（屏幕键盘、Hardware 卷、Touch ID 录入、akd 身份）；源码变了 patch-rootfs 重装"

    @property
    def checkpoint_version(self):
        import hashlib
        joined = "".join(f"{m.__name__}={m.source_digest()};" for m in _modules())
        return hashlib.sha256(joined.encode()).hexdigest()[:16]

    def apply(self, ctx, art=None):
        from patches.system.macos12.impl.rootfs import deployed
        ctx.installation.mount_system()
        for module in _modules():
            _check_layer(module.build(ctx)[0])
            module.install(ctx)
        ctx.ssh.sync()
        deployed.record(ctx, self.id, [row for module in _modules() for row in module.cdhashes(ctx)])
