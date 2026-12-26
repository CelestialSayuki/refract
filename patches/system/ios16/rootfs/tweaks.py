"""iOS 16 tweak 注入（rootless + rootful）。底料见 patches/lib/jailbreak/tweaks。

内核侧 KPF dyld 模块在 16.7.16 已匹配。16 的 /sbin/launchd 不受 keybag 校验，直接插
LC_LOAD_WEAK_DYLIB + 重签。rootless：ellekit/TweakInject 放 Data16 的 /var/jb；
rootful：放 System16 根（/usr/lib、/）。
"""

from core.patch import Patch
from patches.system.ios16.impl.rootfs.common import data, put, sign, source, system
from patches.lib.jailbreak import tweaks as common

LAUNCHD = "sbin/launchd"


def build(mode, src):
    work = src.out / "tweaks"
    jb_prefix = "/var/jb" if mode == "rootless" else ""
    work.mkdir(parents=True, exist_ok=True)
    hook, hook_cdhash = common.build_systemhook(work, jb_prefix, sign)
    patched = common.patch_launchd((src.os_root() / LAUNCHD).read_bytes())
    launchd = work / "launchd"
    launchd.write_bytes(patched)
    launchd_cdhash = sign(launchd)          # common.sign 保留 launchd 的 identifier/entitlements/flags
    ellekit = common.stage_ellekit(work, jb_prefix, sign)
    (src.out / "tweaks.cdhashes").write_text(f"{hook_cdhash}\n{launchd_cdhash}\n")
    return dict(mode=mode, systemhook_cdhash=hook_cdhash, launchd_cdhash=launchd_cdhash,
                ellekit=[r for _, r in ellekit], jb_prefix=jb_prefix)


def deploy(ctx, rd, system, data, mode, src):
    """mode: rootless|rootful。rootless 的 ellekit/TweakInject 落 Data(/var/jb)，rootful 落 System 根。"""
    report, work = build(mode, src), src.out / "tweaks"
    # System16：systemhook（launchd 加载时可用）+ 打了弱加载补丁的 launchd
    put(rd, work / "refract-systemhook.dylib", f"{system}/{common.SYSTEMHOOK_SYS}", 0o755)
    put(rd, work / "launchd", f"{system}/{LAUNCHD}", 0o755)
    # ellekit 运行时 + TweakInject 目录（Sileo 装 tweak 到这里）
    if mode == "rootless":
        base, mnt = "jb", data       # Data16 上 /var/jb
    else:
        base, mnt = "", system       # rootful：System16 根
    prefix = f"{mnt}/{base}" if base else mnt
    for _src, dst_rel, _id in common.ELLEKIT:
        put(rd, work / "ellekit" / dst_rel, f"{prefix}/{dst_rel}", 0o755)
    # systemhook 只从 root 所有、组/其他不可写的 TweakInject 加载 tweak；ramdisk 的 umask 是 0，
    # mkdir -p 建出来是 0777，所以 chown 之外还要 chmod 755
    rd.sh(f'mkdir -p "{prefix}/usr/lib/TweakInject" && /usr/sbin/chown 0:0 "{prefix}/usr/lib/TweakInject"'
          f' && chmod 755 "{prefix}/usr/lib/TweakInject"')
    return report


class TweaksRootless(Patch):
    """tweak 注入：systemhook（DYLD_INTERPOSE 传播）+ launchd 弱加载 + ellekit 运行时。

    rootless/rootful 各一个门控。
    --safe-mode（refract_safe=1）时 systemhook 惰性，可进系统卸问题 tweak。
    """
    id = "rootfs.tweaks"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    requires = ("rootfs.rootless_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootless_bootstrap",)
    note = "systemhook tweak 注入（DYLD_INTERPOSE）+ launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = deploy(ctx, ctx.ssh, system(ctx), data(ctx), "rootless", source(ctx))


class TweaksRootful(Patch):
    id = "rootfs.tweaks_rootful"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    requires = ("rootfs.rootful_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootful_bootstrap",)
    note = "rootful systemhook tweak 注入 + launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = deploy(ctx, ctx.ssh, system(ctx), data(ctx), "rootful", source(ctx))
