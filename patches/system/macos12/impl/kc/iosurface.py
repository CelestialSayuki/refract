"""按 macOS 的名字改 iOS 内核里的服务名/类名（macOS 框架按名字找服务，名字对不上就当没有）。原地改，长度不变（后补 0）。

1. IOSurface 根服务：iOS 版 IOSurfaceRoot::start 用 setName("IOCoreSurfaceRoot")，macOS 的 IOSurface.framework
   按 IOServiceNameMatching("IOSurfaceRoot") 找，找不到就每秒重试、约 4 分钟后断言退出（WindowServer 建第一个
   窗口的 backing store 时卡在这里）。按名字找它的 kext（IOSurface、IOAcceleratorFamily2、IOMobileGraphicsFamily、
   JPEG/AVE/VXD/Scaler/Camera 驱动）各带一份字符串，全部改，两边一致。
2. 加速器基类：iOS 叫 IOAcceleratorES，macOS 叫 IOAccelerator。macOS Metal 的 +[MTLIOAccelDevice registerDevices]
   按 IOServiceMatching("IOAccelerator") 找 GPU，匹配不到就零设备（不打日志），WindowServer 等 30 秒 abort。
   类名字符串只有 OSMetaClass 构造/serviceMatching 用（IOAcceleratorFamily2、AppleEmbeddedTempSensor、AppleSMC），
   改了继承链就和 macOS 一致；kalloc 站点名 "site.IOAcceleratorES"、plist 的 IOMatchCategory 不是类名，不动。
   移植进来的 IOGraphicsFamily 自带同名基类 IOAccelerator（GPU 驱动不继承它），不改它 OSMetaClass 判重 panic，
   先把它改名 IOAccelLegacy（整个 KC 只有它一份）。
"""
import json
from pathlib import Path

from patches.lib.kernel import Kernel

RENAMES = (
    (b"\0IOAccelerator\0", b"\0IOAccelLegacy"),
    (b"IOCoreSurfaceRoot\0", b"IOSurfaceRoot"),
    (b"\0IOAcceleratorES\0", b"\0IOAccelerator"),
)


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    report = {}
    for old, new in RENAMES:
        new = new.ljust(len(old), b"\0")
        hits = []
        at = data.find(old)
        while at >= 0:
            data[at:at + len(old)] = new
            hits.append(hex(at))
            at = data.find(old, at + len(old))
        if not hits:
            raise ValueError(f"没找到 {old!r}")
        report[old.strip(b"\0").decode()] = hits
    out = work / "kc.iosurface.raw"
    out.write_bytes(data)
    report["output_kernel"] = str(out)
    (work / "iosurface.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
