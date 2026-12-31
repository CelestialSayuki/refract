"""A7 iPad 装 macOS 12 的收尾：原机固件、SEP 固件与票据、WindowServer 沙盒、CoreAnimation ICC、首次启动设置。"""
import os
import plistlib

from core import log
from core.patch import Patch

ISC_CURRENT = "/mnt6/System/Volumes/iSCPreboot/SFR/current"
HARDWARE_LINK = b"/System/Volumes/Hardware\tSystem/Volumes/Hardware\n"


class Finish(Patch):
    id = "rootfs.finish"
    layer = "rootfs"
    role = "finalize"
    feature = "macos"
    requires = ("rootfs.userland",)
    note = "原机固件、SEP 固件与票据放 iSCPreboot 路径，首次启动设置"

    def apply(self, ctx, art=None):
        from patches.system.macos12.rootfs import firstboot
        installation = ctx.installation
        installation.mount_system()
        session = ctx.ssh

        firmware = os.path.join(ctx.donor_dir, "usr/share/firmware")
        if os.path.isdir(firmware):
            session.deploy_path(firmware, "/mnt6/usr/share/firmware", uid=0, gid=0)
        else:
            log.log("donor 快照没有 usr/share/firmware，跳过原机固件拷贝")

        session.sh(f"mkdir -p {ISC_CURRENT} /mnt6/System/Volumes/xarts")
        donor_sep = os.path.join(ctx.donor_dir, "usr/standalone/firmware/sep-firmware.img4")
        sep_src = donor_sep if os.path.isfile(donor_sep) else session.build_sep_firmware()
        session.deploy_path(sep_src, f"{ISC_CURRENT}/sep-firmware.img4")
        session.deploy_path(ctx.im4m(), f"{ISC_CURRENT}/apticket.der")
        session.sh("/usr/sbin/chown -R 0:0 /mnt6/System/Volumes/iSCPreboot && "
                   f"chmod 644 {ISC_CURRENT}/sep-firmware.img4 {ISC_CURRENT}/apticket.der")

        ws_sb = "/mnt6/System/Library/Sandbox/Profiles/com.apple.WindowServer.sb"
        ws_rule = ('\n;; refract: iOS 内核的触摸屏驱动\n'
                   '(allow iokit-open (iokit-registry-entry-class "AppleMultitouchSPIUserClient"))\n'
                   '(allow iokit-set-properties (iokit-registry-entry-class "AppleMultitouchN1SPI"))\n')
        session.sh(f'if [ -f "{ws_sb}" ] && ! grep -q "AppleMultitouchSPIUserClient" "{ws_sb}"; then '
                   f'cat >> "{ws_sb}"; fi', data=ws_rule.encode())

        ca_prefs = "/mnt6/Library/Preferences/com.apple.coreanimation.plist"
        session.sh(f'mkdir -p /mnt6/Library/Preferences && cat > "{ca_prefs}" && '
                   f'/usr/sbin/chown 0:0 "{ca_prefs}" && chmod 644 "{ca_prefs}"',
                   data=plistlib.dumps({"CAEnableDisplayICC": False}, fmt=plistlib.FMT_BINARY))

        # A7 不支持 IOSurface/帧缓冲压缩（&BGA），QuartzCore 从 kCFPreferencesCurrentApplication（GlobalPreferences）读这两项
        global_prefs = "/mnt6/Library/Preferences/.GlobalPreferences.plist"
        # 在线更新的 Recorder 也能识别这两条读取命令，保留设备上其他全局偏好。
        present = session.sh(f'test -f "{global_prefs}" && echo yes || true').strip() == b"yes"
        existing = session.sh(f'cat "{global_prefs}"') if present else b""
        gp = plistlib.loads(existing) if existing else {}
        gp["CAEnableIOSurfaceCompression"] = False
        gp["CAEnableFramebufferCompression"] = False
        session.sh(f'cat > "{global_prefs}" && /usr/sbin/chown 0:0 "{global_prefs}" && chmod 644 "{global_prefs}"',
                   data=plistlib.dumps(gp, fmt=plistlib.FMT_BINARY))

        firstboot.prepare(ctx, None)
        # A7 的容器没有 Hardware 卷，根卷又只读，mobileactivationd 在这里建不了目录就反复崩：
        # 加一条 firmlink 指到 Data（rootfs.data_volume 照这张表建目录、设 firmlink），路径不变，沙盒照样放行
        links = "/mnt6/usr/share/firmlinks"
        with open(os.path.join(ctx.mount_userland(), "usr/share/firmlinks"), "rb") as f:
            stock = f.read()
        session.sh(f'cat > "{links}" && /usr/sbin/chown 0:0 "{links}" && chmod 644 "{links}"', data=stock + HARDWARE_LINK)
        firstboot.init_data(ctx)
        session.sync()
