"""tweak 注入（15 起，rootless 和 rootful）：systemhook（DYLD_INTERPOSE 传播）+ launchd 弱加载它 + ellekit 运行时。底料见 inject.py。

systemhook 和改过的 launchd 在 System。ellekit 和 TweakInject 在越狱目录：rootful 是 System 根；rootless 是 /var/jb，
16 直接写 Data 的 jb/，15 的 /var/jb 到首次开机才建，先放 System 的 STAGE，由 firstboot 拷过去。
--safe-mode（refract_safe=1）时 systemhook 不加载 tweak，可以进系统卸掉有问题的。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.jailbreak.palera1n.rootfs.tweaks import inject as common
from patches.lib.userland import macho_patch

LAUNCHD = "sbin/launchd"
STAGE = "usr/lib/refract-tweaks"
INJECT = "usr/lib/TweakInject"
FOLDERS = sorted({"", "usr", "usr/lib", INJECT, *(str(p) for _, dest, _ in common.ELLEKIT for p in Path(dest).parents if str(p) != ".")})


def sign(path):
    macho_patch.sign(path, *macho_patch.PAGE_4K, *macho_patch.SHA256, macho_patch.PRESERVE)
    return macho_patch.cdhash(path)


def root_only(ssh, base, folders):
    """systemhook 只从 root 所有、组和其他人不可写的 TweakInject 加载 tweak；ramdisk 的 umask 是 0，mkdir -p 建出来是 0777。
    上级目录也要改：/var/jb/usr/lib 是 0777 时 PAM 拒绝加载模块，SSH 一认证就断。"""
    for folder in folders:
        path = f"{base}/{folder}".rstrip("/")
        ssh.sh(f'if [ -d "{path}" ]; then /usr/sbin/chown 0:0 "{path}" && chmod 755 "{path}"; fi')


class Tweaks(SourceOverlay):
    id = "rootfs.tweaks"
    versions = ("ios15", "ios16")
    role = "finalize"
    feature = mode = "rootless"
    requires = ("rootfs.rootless_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootless_bootstrap",)
    prefix = "/var/jb"
    note = "tweak 注入：systemhook + launchd 弱加载 + ellekit"
    items = (SourceItem(source="patch:systemhook", dest=common.SYSTEMHOOK_SYS, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
             SourceItem(source="patch:launchd", dest=LAUNCHD, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0))

    def patch(self, ctx, name, item):
        work = Path(ctx.wk("tweaks"))
        if name == "systemhook":
            return str(common.build_systemhook(work, self.prefix, sign)[0])
        work.mkdir(parents=True, exist_ok=True)
        output = work / "launchd"
        output.write_bytes(common.patch_launchd((Path(ctx.mount_userland()) / LAUNCHD).read_bytes()))
        sign(output)
        return str(output)

    def base(self, ctx):
        """越狱目录现在的位置。"""
        if self.mode == "rootful":
            return "/mnt6"
        if ctx.t["version"] == "ios15":
            return f"/mnt6/{STAGE}"
        ctx.installation.mount_data()
        return "/mnt7/jb"

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        ssh, base = ctx.ssh, self.base(ctx)
        for local, dest in common.stage_ellekit(Path(ctx.wk("tweaks")), self.prefix, sign):
            ssh.sh(f'mkdir -p "{base}/{Path(dest).parent}"')
            ssh.deploy_path(str(local), f"{base}/{dest}", uid=0, gid=0)
            ssh.sh(f'chmod 755 "{base}/{dest}"')
        ssh.sh(f'mkdir -p "{base}/{INJECT}"')
        root_only(ssh, base, FOLDERS if self.mode == "rootless" else (INJECT,))
        if self.mode == "rootless" and ctx.t["version"] == "ios15":
            # 以前装的权限已经盖坏了，firstboot 只拷一次，直接改 Data 上的
            ctx.installation.mount_data()
            for jb in ssh.sh("ls -d /mnt7/private/preboot/*/jb-refract-*/procursus 2>/dev/null || true").decode().split():
                root_only(ssh, jb, FOLDERS)
        ssh.sync()


class TweaksRootful(Tweaks):
    id = "rootfs.tweaks_rootful"
    feature = mode = "rootful"
    requires = ("rootfs.rootful_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootful_bootstrap",)
    prefix = ""
