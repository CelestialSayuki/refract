"""J81 的机型文件：新系统的镜像里没有，从 J81 自己的 15.8.8 系统卷取；其余用同系统另一台 iPad 的（清单的 jetsam_base：16 是 iPad 5，17 是 iPad 6）。

16 把音量、提示音那批表从 MediaToolbox/<机型> 挪到了 MediaExperience/<机型>。J81 和 iPad 5 在同一系统里只有两张不同
（扬声器音量上限、提示音音量修正），用 J81 的；其余是各机型通用表，用新系统那台的（多了新增的项）。
导出预设同理：15.8.8 的 J81 表少 16 新增的预设，用新系统那台的；播放、剪辑的规格限制用 J81 的。
jetsam 用 iPad 5 的 16 版：内存、屏幕、机型类别都和 J81 相同，15 的表是旧的进程名单和优先级刻度。
相机、相册的能力表（共享缓存）见 system/ios16、ios17 的 avgestalt.py。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model

FROM_15 = (
    "usr/share/firmware/multitouch/J81.mtprops",
    "usr/share/firmware/wifi/C-4350__s-C2",             # 56 个文件的摘要 tvOS 16.6 内核的 Hashstore 里都有
    "Library/Audio/Tunings/J81",
    "System/Library/ThermalMonitor/J81AP-Info.plist",   # 温控类和产品号 0x428f1 还在 16.7.16 的 thermalmonitord 里
    "System/Library/PrivateFrameworks/CMCapture.framework/J81",
    "System/Library/PrivateFrameworks/H6ISPServices.framework/adc-athena.bin.gz",  # H6 相机插件按路径读；iPad 5/6 只带 poseidon
    "System/Library/PrivateFrameworks/ACTFramework.framework/J81",
    "System/Library/ProductDocuments/RegulatoryImages/RegulatoryInfo-J81AP_2only_@2x~ipad.png",
    "System/Library/ProductDocuments/RegulatoryImages/RegulatoryInfo-J81AP_dark_2only_@2x~ipad.png",
)
TOOLBOX, EXPERIENCE = "System/Library/Frameworks/MediaToolbox.framework", "System/Library/PrivateFrameworks/MediaExperience.framework"
JETSAM = "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist"
VOLUMES = ("SystemSoundMaximumVolume.plist", "SystemSoundVolumeAdjustment.plist")
EXPORTS = ("AVAssetExportPresets.plist", "AVExportBitRate.plist")


class ModelFiles(SourceOverlay):
    note = "触控、Wi-Fi 固件、音频、温控、相机、jetsam 等 J81 机型文件"
    avgestalt = None            # 各系统填：system/<系统>/rootfs/avgestalt.py

    def items_for(self, ctx):
        """derive:native/… 取自 15.8.8 的系统卷，derive:donor/… 取自新系统的镜像。"""
        native, donor, board = Path(ctx.mount_rootfs(ctx.native)), Path(ctx.mount_userland()), ctx.t["jetsam_base"]

        def item(root, source, dest):
            return SourceItem(source=f"derive:{root}/{source}", dest=dest, op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0)
        files = [path for relative in FROM_15 for path in ([relative] if (native / relative).is_file() else
                                                           sorted(str(p.relative_to(native)) for p in (native / relative).rglob("*") if p.is_file()))]
        toolbox = {p.name for p in (donor / TOOLBOX / board).iterdir()}
        return (
            *(item("native", path, path) for path in files),
            # 新系统那台没有的：已挪到 MediaExperience，或 16 不再用
            *(item(*(("donor", f"{TOOLBOX}/{board}/{name}") if name in EXPORTS else ("native", f"{TOOLBOX}/J81/{name}")), f"{TOOLBOX}/J81/{name}")
              for name in sorted(p.name for p in (native / TOOLBOX / "J81").iterdir()) if name in toolbox),
            *(item(*(("native", f"{TOOLBOX}/J81/{name}") if name in VOLUMES else ("donor", f"{EXPERIENCE}/{board}/{name}")), f"{EXPERIENCE}/J81/{name}")
              for name in sorted(p.name for p in (donor / EXPERIENCE / board).iterdir())),
            item("donor", JETSAM.format(board), JETSAM.format("J81")),
        )

    def derive(self, ctx, name, item):
        root, _, path = name.partition("/")
        return str(Path(ctx.mount_rootfs(ctx.native) if root == "native" else ctx.mount_userland()) / path)

    def cache_edits(self, ctx, cache):
        return self.avgestalt.cache_edits(cache, device_model(ctx))
