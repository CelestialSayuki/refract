"""A8 iPhone 的相机：原机的能力表放进 CMCapture。

13 从 MediaToolbox.framework/<机型>/ 读能力表，rootfs.model_files 已补在那里。14 起改由 CMCapture 按机型名读自己框架里的目录，
目录不存在就用 Default；Default 只有旧式预设、没有 MultiStream 格式表，相机 App 报 unsupported session preset、加不上输入。

15 还要查 AVGestalt 的机型表（_devices），里面没有 N56 / N61：相机 App 只剩前置，也不能录像。
借 N66 那一项：名字换成本机，能力改成 A8 / 800 万像素实际有的（iPhone 6 与 6 Plus 相同）。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model
from patches.lib.userland.camera import DEST, FILENAMES, SOURCE, convert

_N66, _MAX = 0x1a387a870, (2**63 - 1).to_bytes(8, "little")
AVGESTALT = (
    (_N66 + 0x02, b"\1", b"\0"),                                    # CameraFrontFlashCapability
    (_N66 + 0x14, b"\1", b"\0"),                                    # FrontFacingCameraAutoHDRCapability
    (_N66 + 0x17, b"\1", b"\0"),                                    # FrontFacingCameraHDRCapability
    (_N66 + 0x23, b"\1", b"\0"),                                    # PipelinedStillImageProcessingCapability
    (_N66 + 0x32, b"\1", b"\0"),                                    # SphereCapability
    (_N66 + 0x33, b"\1", b"\0"),                                    # SupportsIrisCapture
    (_N66 + 0xa0, (120).to_bytes(8, "little"), _MAX),               # RearFacingCameraHFRVideoCapture1080pMaxFPS
    (_N66 + 0xc8, (30).to_bytes(8, "little"), _MAX),                # RearFacingCameraVideoCapture4kMaxFPS
)


class Camera(SourceOverlay):
    id = "rootfs.camera"
    versions = ("ios14", "ios15")
    note = "本机相机能力表放进 CMCapture"

    def items_for(self, ctx):
        dest, plist = DEST.format(device_model(ctx)), dict(op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0, check={"plist": True})
        return (SourceItem(source="derive:session", dest=f"{dest}/{FILENAMES[0]}", **plist),
                SourceItem(source=f"device_s1:{SOURCE.format(device_model(ctx))}/{FILENAMES[1]}", dest=f"{dest}/{FILENAMES[1]}", **plist))

    def derive(self, ctx, name, item):
        output = Path(ctx.wk("camera")) / FILENAMES[0]
        output.parent.mkdir(parents=True, exist_ok=True)
        source = Path(ctx.donor_dir or ctx.mount_rootfs(ctx.native)) / SOURCE.format(device_model(ctx)) / FILENAMES[0]
        output.write_bytes(convert(source.read_bytes()))
        return str(output)

    def cache_edits(self, ctx, cache):
        if ctx.t["version"] != "ios15":
            return ()
        return ((0x1a3888b19, b"N66-N66m", f"{device_model(ctx)}-N66m".encode()), *AVGESTALT)       # _devices 名字
