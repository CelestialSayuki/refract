"""System 上放一份本次启动用的 KC（complzss）：越狱工具在用户态解析 kernelcache 找内核符号
（AppleOverclock 的 allproc patchfinder），refract 的内核从 USB 发送，设备上原本没有这个文件。
必须是补过的这份而不是原版：kc_expand 等补丁挪了 kext 布局。"""
from core.patch import Patch

DEST = "/System/Library/Caches/com.apple.kernelcaches/kernelcache"


class Kernelcache(Patch):
    id = "rootfs.kernelcache"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14", "ios15", "ios16", "ios17")
    last = True      # all 里 KC 在后台并行构建，尽量晚跑
    resumable = False      # 内核重编后要跟着换
    note = "System 放本次启动用的 KC，供用户态解析内核符号"

    def apply(self, ctx, art=None):
        source = ctx.final_kernel()
        mnt = "/mnt6"
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], mnt)
        dest = mnt + DEST
        ctx.ssh.sh(f'mkdir -p "{dest.rsplit("/", 1)[0]}"')
        ctx.ssh.deploy_path(source, dest)
        ctx.ssh.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod 644 "{dest}" && sync')
