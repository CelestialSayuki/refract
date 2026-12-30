"""15 rootless 的 tweak 注入：/var/jb 到首次开机才建，ellekit 先放 System 的 STAGE，由 firstboot 拷过去。其余见 jailbreak/palera1n/rootfs/tweaks。"""
from patches.jailbreak.palera1n.rootfs.tweaks import tweaks

STAGE = "usr/lib/refract-tweaks"


class Tweaks(tweaks.Tweaks):
    id = "rootfs.tweaks"

    def base(self, ctx):
        return f"/mnt6/{STAGE}"

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        # 以前装的权限已经盖坏了，firstboot 只拷一次，直接改 Data 上的
        ssh = ctx.ssh
        ctx.installation.mount_data()
        for jb in ssh.sh(f"ls -d {ctx.data_mount}/private/preboot/*/jb-refract-*/procursus 2>/dev/null || true").decode().split():
            tweaks.root_only(ssh, jb, tweaks.FOLDERS)
            self.register(ssh, jb)
        ssh.sync()
