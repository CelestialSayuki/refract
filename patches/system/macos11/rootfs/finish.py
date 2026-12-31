"""首次开机收尾：单卷铺好 Data 模板，launchd 只开基本服务和 SSH，其余由 rootfs.startup 按次序启动。"""
import os
import plistlib

from core.patch import Patch

# launchd 只从这里和 /Library/LaunchDaemons 取服务，见 fixups.py
SERVICES = "/mnt6/Library/Refract/LaunchDaemons"
# shortcut: 只开这些；全部系统服务一起启动在 1 GB 内存上没试过，核对过再改回 /System/Library/LaunchDaemons
ESSENTIAL = ("com.apple.logd", "com.apple.logd_helper", "com.apple.notifyd", "com.apple.cfprefsd.xpc.daemon", "com.apple.distnoted.xpc.daemon",
             "com.apple.configd", "com.apple.opendirectoryd", "com.apple.MobileFileIntegrity", "com.apple.trustd",
             "com.apple.bsd.dirhelper")   # 建每个用户的缓存目录，WindowServer 没有它就退出

SEP_FIRMWARE = "/usr/standalone/firmware/sep-firmware.img4"
# DFU 启动没有 iBoot 预载 SEP 固件，macOS 的 init_data_protection 又找 Mac 的路径（开机任务表里跳过了）：开机后直接加载
SEP_PLIST = plistlib.dumps({"Label": "com.refract.sep", "RunAtLoad": True, "LaunchOnlyOnce": True,
                            "ProgramArguments": ["/usr/libexec/seputil", "--load", SEP_FIRMWARE]})


class Finish(Patch):
    id = "rootfs.finish"
    layer = "rootfs"
    role = "finalize"
    feature = "macos"
    requires = ("rootfs.userland",)
    note = "Data 模板、最小服务表、SEP 固件、USB SSH"

    def apply(self, ctx, art=None):
        from patches.system.macos12.rootfs import firstboot as fb
        ctx.installation.mount_system()
        session = ctx.ssh

        def put(path, data, mode):
            session.sh(f"umask 077; cat > {path} && /usr/sbin/chown 0:0 {path} && chmod {mode} {path}", data=data)

        # ramdisk 写不了 SIP 属性，cp 会返回非零；内容照样写上
        session.sh("cp -Rpn /mnt6/System/Library/Templates/Data/. /mnt6/ 2>/dev/null; "
                   "test -d /mnt6/private/var/db/dslocal/nodes/Default && test -d /mnt6/private/etc")
        # 开机服务缓存列着全部系统服务，去掉后 launchd 只记一条日志，改按目录找
        session.sh("rm -f /mnt6/System/Library/xpc/launchd.plist /mnt6/System/Library/xpc/launchd.plist.sig")
        etc, ssh = "/mnt6" + fb.SSH_ETC, "/mnt6/private/var/root/.ssh"
        dirs = f"/mnt6/Library/Refract {SERVICES} {fb.DAEMONS} /mnt6/usr/local /mnt6/usr/local/etc {etc}"
        session.sh(f"umask 022; mkdir -p {dirs} {ssh} && /usr/sbin/chown 0:0 {dirs} && chmod 755 {dirs}")
        for name in ESSENTIAL:
            session.sh(f"cp /mnt6/System/Library/LaunchDaemons/{name}.plist {SERVICES}/ && "
                       f"/usr/sbin/chown 0:0 {SERVICES}/{name}.plist && chmod 644 {SERVICES}/{name}.plist")
        with open(fb.ssh_host_key(), "rb") as host, open(fb.ssh_key() + ".pub", "rb") as user:
            put(f"{etc}/ssh_host_ed25519_key", host.read(), 600)
            put(f"{ssh}/authorized_keys", user.read(), 600)
        put(f"{etc}/sshd.sh", fb.SSHD_SH.encode(), 755)
        put(f"{fb.DAEMONS}/com.refract.sshd.plist", fb.SSHD_PLIST.encode(), 644)
        folder = "/mnt6" + os.path.dirname(SEP_FIRMWARE)         # Mac 的固件没拷，目录也就没有
        session.sh(f"umask 022; mkdir -p {folder} && /usr/sbin/chown 0:0 {folder}")
        native = os.path.join(ctx.donor_dir, SEP_FIRMWARE.lstrip("/"))
        session.deploy_path(native if os.path.isfile(native) else session.build_sep_firmware(), f"/mnt6{SEP_FIRMWARE}")
        session.sh(f"/usr/sbin/chown 0:0 /mnt6{SEP_FIRMWARE} && chmod 644 /mnt6{SEP_FIRMWARE}")
        put(f"{fb.DAEMONS}/com.refract.sep.plist", SEP_PLIST, 644)
        # sshd 要查到用户 "sshd"，文件里只有 _sshd（别名由 opendirectoryd 提供）：补一行，opendirectoryd 没起来时也能登录
        for name in ("passwd", "master.passwd"):
            path = f"/mnt6/private/etc/{name}"
            session.sh(f"grep -q '^sshd:' {path} || {{ row=$(sed -n 's/^_sshd:/sshd:/p' {path}); "
                       f"test -n \"$row\" && echo \"$row\" >> {path}; }}")
        session.sh(f"/usr/sbin/chown 0:0 /mnt6/private/var/root {ssh} && chmod go-w /mnt6/private/var/root && chmod 700 {ssh}")
        session.sync()
