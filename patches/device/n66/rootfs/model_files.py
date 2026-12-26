from core.overlay import SourceItem, SourceOverlay
from patches.device.n66.donor_whitelist import PATHS


class ModelFiles(SourceOverlay):
    id = "rootfs.model_files"
    scope = "device"
    note = "只读复制 N66AP 的机型配置、触控、音频和相机资源"
    items = tuple(SourceItem(source="device_s1:" + path, dest=path, op="copy-if-missing",
                             depends_on_signing=False, check={"plist": path.endswith(".plist")})
                  for path in PATHS)
