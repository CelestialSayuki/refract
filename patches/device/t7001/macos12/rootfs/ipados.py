"""从原机 iPadOS 搬来的用户态部件（A8X 显卡驱动与编译器、BlueTool、蓝牙串口软链接、触摸屏插件与固件）覆盖到 System。

故意不声明断点版本（checkpoint_version）：层里有 Library/Preferences 下的配置和
System/Library/CoreServices/CoreTypes.bundle/Contents/Library 下的文件，都是 firmlink 落点，装好的系统上 ramdisk
写不进（EPERM），不能因为代码变了就让 patch-rootfs 在已装的系统上自动重跑。代价：impl/rootfs/ipados.py 及其源码
（touch_plugin.c、agx_shim.c、trackpadd.c…）改了以后，已装的系统不会自动更新；TrustCache 另收着部署时那份的 cdhash
（impl/rootfs/deployed），旧文件照常能用。要用上新的得重装（install），或者先照 rootfs.macos_tools 的做法把
系统卷上非 firmlink 的部分拆出来。开关 disable_background_gpu_analysis 在已装的系统上改了也会让它重跑，部署前的
firmlink 核对会让它停下（已知问题，见 docs/j81/macos12.md）。"""
from core.patch import Patch


class Ipados(Patch):
    id = "rootfs.ipados"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    settings = {"disable_background_gpu_analysis": True}   # 同 impl/rootfs/ipados.py GPU_ANALYSIS_SETTING
    keep_stale_checkpoint = True     # 装好的系统上重跑必然失败（见上），开关改回去要能照旧跳过
    note = "iPadOS 15.8.8 的 A8X Metal 驱动/编译器、BlueTool、触摸屏插件，改成 macOS 平台、4K 重签"

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.ipados import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.ipados import OBSOLETE, build
        from patches.system.macos12.impl.rootfs import deployed
        from patches.system.macos12.impl.rootfs.build_inputs import sidecars
        from patches.system.macos12.impl.rootfs.data_volume import check_layer
        root, hashes = build(ctx)
        ctx.installation.mount_system()
        check_layer(ctx, root, self.id)      # 装好的系统上在这里停下，什么都没写，旧断点才仍然成立
        # 签名时写在程序旁边的权限文件不装到设备（本次的跳过，早先误装的删掉）
        stray = sidecars(root)
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0, skip=stray)
        if stray:
            ctx.ssh.sh("/bin/rm -f " + " ".join(f'"/mnt6/{rel}"' for rel in stray))
        # 早先版本装上去、现在不再产出的文件（如旧的 com.refract.bluetooth-uart.plist）：覆盖层删不掉，这里显式删
        ctx.ssh.sh("/bin/rm -f " + " ".join(f'"/mnt6/{rel}"' for rel in OBSOLETE))
        ctx.ssh.sync()
        deployed.record(ctx, self.id, [(h, 2) for h in hashes])
