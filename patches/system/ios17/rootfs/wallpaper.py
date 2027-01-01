"""17 自带的壁纸在 Wallpaper.plist 里列了支持的机型（productTypes），列表里没有本机时整张不加载，默认壁纸退到纯黑
（WallpaperKit 的 400 "Solid Black"）：设置界面、锁屏、桌面全黑。给借用镜像那台机型（iPad 6）能用的壁纸补上本机。"""
from pathlib import Path
import plistlib

from core.overlay import SourceItem, SourceOverlay

ROOT = "Library/Wallpaper/Collections"
DONOR = "iPad7,5"


class Wallpaper(SourceOverlay):
    id = "rootfs.wallpaper"
    note = "自带壁纸的支持机型补上本机"

    def items_for(self, ctx):
        base = Path(ctx.mount_userland())
        paths = [path.relative_to(base).as_posix() for path in sorted(base.glob(f"{ROOT}/*/Wallpapers/*/Wallpaper.plist"))
                 if DONOR in plistlib.loads(path.read_bytes()).get("productTypes", ())]
        if not paths and (base / ROOT).is_dir():        # 没挂镜像时（离线检查）是空清单
            raise ValueError(f"系统镜像里没有支持 {DONOR} 的壁纸")
        return tuple(SourceItem(source=f"patch:{path}", dest=path, op="patch", depends_on_signing=False, mode=0o644, uid=0, gid=0)
                     for path in paths)

    def patch(self, ctx, name, item):
        data = (Path(ctx.mount_userland()) / name).read_bytes()
        table = plistlib.loads(data)
        table["productTypes"] = [*table["productTypes"], ctx.t["device"]["product"]]
        output = Path(ctx.wk("wallpaper")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        fmt = plistlib.FMT_BINARY if data.startswith(b"bplist") else plistlib.FMT_XML
        output.write_bytes(plistlib.dumps(table, fmt=fmt))
        return str(output)
