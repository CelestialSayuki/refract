"""J81 装 macOS 的收尾：原机 iPadOS 的固件、出厂数据、SEP 固件与启动票据、首次启动设置。

macOS 镜像里 Mac 的固件不拷（见 system/macos12 的 excluded）；iPad 的从原机 donor 快照带，路径两边相同：
/usr/share/firmware 下 Wi-Fi（BCM4350）、蓝牙（UART）、触控（mtprops）由用户态加载。

SEP 固件：DFU 启动没有 iBoot 预载，设备树 sepfw-load-at-boot=1，由 launchd 的 init_data_protection
（seputil）向 MSUDataAccessor 要路径加载。macOS 版给的是 [iscpreboot]/SFR/current/sep-firmware.img4，
[iscpreboot] 就是字面路径 /System/Volumes/iSCPreboot（不查卷）；J81 没有 iSC 容器，apfs_boot_util 挂不上
会忽略，所以直接放在 System 卷的这个目录里。xarts 同理建空目录。固件从原机 IPSW 按本机 IM4M 个性化。

显示器偏好设置的机器图按本机机身色选（ipados.DISPLAY_PREVIEW）：设备树 /product 的 device-colors 由 iBoot 从
syscfg 填，[4:7] 是机身色（BGR），ramdisk 里读出来把软链改指 <PREVIEW>-<色>.tiff。
"""
import os
import re

from core.apfs import Apfs
from core.patch import Patch

ISC_CURRENT = "/mnt6/System/Volumes/iSCPreboot/SFR/current"
FACTORY = "/System/Volumes/Hardware/FactoryData/System/Library/Caches"
HW_MNT = "/mnt9"
HARDWARE_ROLE = 0x140


class Finish(Patch):
    id = "rootfs.finish"
    layer = "rootfs"
    role = "finalize"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    note = "原机固件（Wi-Fi/蓝牙/触控）、出厂数据、SEP 固件与票据放 iSCPreboot 路径、首次启动"

    def apply(self, ctx, art=None):
        from patches.system.macos12.impl.rootfs import firstboot
        installation = ctx.installation
        installation.mount_system()
        session = ctx.ssh
        # 从 donor 快照取（s1 可能已格式化给别的系统用）
        session.deploy_path(os.path.join(ctx.donor_dir, "usr/share/firmware"), "/mnt6/usr/share/firmware", uid=0, gid=0)

        # 出厂数据（Touch ID 传感器校准 FSCl-<序列号> 等）：15 存在原机 Hardware 卷，s1 那条只是指过去的路径。
        # macOS 的 libamsupport 找 /System/Volumes/Hardware/FactoryData/...，J81 不挂原机 Hardware 卷，拷进 System 卷
        session.sh(f"mkdir -p {HW_MNT} /mnt6{FACTORY}")
        hardware = Apfs(ctx).slice_by_role(HARDWARE_ROLE)      # 原机 Hardware/Update 在 s3、s5 的次序每次刷机不固定，按 role 找
        if hardware is None:
            raise RuntimeError("容器里找不到 role=Hardware 的卷")
        session.mount(hardware, HW_MNT, ro=True)
        session.sh(f"cp -Rp {HW_MNT}/FactoryData/System/Library/Caches/com.apple.factorydata /mnt6{FACTORY}/")
        session.umount(HW_MNT)

        session.sh(f"mkdir -p {ISC_CURRENT} /mnt6/System/Volumes/xarts")
        session.deploy_path(session.build_sep_firmware(), f"{ISC_CURRENT}/sep-firmware.img4")
        session.deploy_path(ctx.im4m(), f"{ISC_CURRENT}/apticket.der")
        session.sh("/usr/sbin/chown -R 0:0 /mnt6/System/Volumes/iSCPreboot && "
                   f"chmod 644 {ISC_CURRENT}/sep-firmware.img4 {ISC_CURRENT}/apticket.der")

        from patches.device.t7001.macos12.impl.rootfs.ipados import DISPLAY_PREVIEW
        colors = re.search(rb'"device-colors" = <([0-9a-f]{14})',
                           session.sh("/usr/sbin/ioreg -p IODeviceTree -n product -r -d1", check=False))
        if colors:
            color = bytes.fromhex(colors[1].decode())[4:7][::-1].hex()
            name = os.path.basename(DISPLAY_PREVIEW)
            session.sh(f"cd /mnt6/{os.path.dirname(DISPLAY_PREVIEW)} && test -f {name}-{color}.tiff && "
                       f"rm -f {name}.tiff && ln -s {name}-{color}.tiff {name}.tiff", check=False)

        firstboot.prepare(ctx, hardware)
        firstboot.init_data(ctx)
        session.sync()
