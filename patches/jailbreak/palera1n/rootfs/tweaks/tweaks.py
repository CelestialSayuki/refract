"""tweak 注入（15 起，rootless 和 rootful）：systemhook（DYLD_INTERPOSE 传播）+ launchd 弱加载它 + ellekit 运行时。底料见 inject.py。

systemhook 和改过的 launchd 在 System。ellekit 和 TweakInject 在越狱目录：rootful 是 System 根，rootless 是 Data 的 jb/（15 不同，见 ios15）。
--safe-mode（refract_safe=1）时 systemhook 不加载 tweak，可以进系统卸掉有问题的。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.jailbreak.palera1n.rootfs.tweaks import inject as common
from patches.lib.userland import macho_patch

LAUNCHD = "sbin/launchd"
INJECT = "usr/lib/TweakInject"
DEB = "usr/lib/refract-ellekit.deb"            # 在 System，各版本的开机脚本配好 dpkg 后跑 rc.d，由它装上
REGISTER = "etc/rc.d/refract-ellekit"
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
    versions = ("ios15", "ios16", "ios17")
    role = "finalize"
    feature = mode = "rootless"
    requires = ("rootfs.rootless_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootless_bootstrap",)
    prefix = "/var/jb"
    note = "tweak 注入：systemhook + launchd 弱加载 + ellekit"
    items = (SourceItem(source="patch:systemhook", dest=common.SYSTEMHOOK_SYS, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
             SourceItem(source="patch:launchd", dest=LAUNCHD, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
             SourceItem(source="patch:deb", dest=DEB, op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0))

    def patch(self, ctx, name, item):
        work = Path(ctx.wk("tweaks"))
        if name == "systemhook":
            return str(common.build_systemhook(work, self.prefix, sign)[0])
        if name == "deb":
            return str(common.build_deb(work, self.prefix, common.stage_ellekit(work, self.prefix, sign)))
        work.mkdir(parents=True, exist_ok=True)
        output = work / "launchd"
        output.write_bytes(common.patch_launchd((Path(ctx.mount_userland()) / LAUNCHD).read_bytes()))
        sign(output)
        return str(output)

    def base(self, ctx):
        """越狱目录现在的位置。"""
        if self.mode == "rootful":
            return "/mnt6"
        ctx.installation.mount_data()
        return ctx.data_mount + "/jb"

    def register(self, ssh, base):
        script = (f"#!{self.prefix}/bin/sh\n"
                  f"dpkg-query -W -f='${{Status}}' {common.PACKAGE} 2>/dev/null | grep -q 'install ok installed' || dpkg -i /{DEB}\n")
        path = f"{base}/{REGISTER}"
        ssh.sh(f'mkdir -p "{base}/etc/rc.d" && cat > "{path}" && /usr/sbin/chown 0:0 "{base}/etc/rc.d" "{path}" && '
               f'chmod 755 "{base}/etc/rc.d" "{path}"', data=script.encode())

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        ssh, base = ctx.ssh, self.base(ctx)
        for local, dest in common.stage_ellekit(Path(ctx.wk("tweaks")), self.prefix, sign):
            ssh.sh(f'mkdir -p "{base}/{Path(dest).parent}"')
            ssh.deploy_path(str(local), f"{base}/{dest}", uid=0, gid=0)
            ssh.sh(f'chmod 755 "{base}/{dest}"')
        ssh.sh(f'mkdir -p "{base}/{INJECT}"')
        root_only(ssh, base, FOLDERS if self.mode == "rootless" else (INJECT,))
        self.register(ssh, base)
        ssh.sync()


class TweaksRootful(Tweaks):
    id = "rootfs.tweaks_rootful"
    feature = mode = "rootful"
    requires = ("rootfs.rootful_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootful_bootstrap",)
    prefix = ""
