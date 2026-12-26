"""16.7.16 thermalmonitord 加回原机型温控模型（做法同 15 rootfs/thermal）。

8 Plus 16 的 thermalmonitord 没有 N56/N61 的产品类（tm2d98… / tmc29d…），Info.plist 在也只会
"No sensors found"。把 12.5.8 原生 ThermalMonitor 里该机型类的三个方法导入进来，在产品工厂
入口先比对机型的产品 ID 再选这个类——全部复用 15 的 thermal.embed / validate；16 只差
工厂尾部用 objc_msgSend$sel 存根（native.discover / msgsend_target 已兼容）。

机型差异（都取自 12.5.8 原生二进制，不是推测）：
  N56  iPhone 6 Plus  产品 0x427ac  比较 b.eq  3 个滤波状态字
  N61  iPhone 6       产品 0x43a35  比较 b.ne  2 个滤波状态字
两者共用同一份 16H88 ThermalMonitor（sha256 e183e798…），只有配置 bundle 不同。

产物和 thermal.cdhashes 在 ipsw/cache/derived/ios16-20H392/rootfs/，probe.build_tc 会并入 TC。
"""

from core.patch import Patch
from patches.shared.impl.model import hw
from patches.system.ios16.impl.rootfs.common import native as native_root, put, sign, source as userland, system

DAEMON = "usr/libexec/thermalmonitord"
NATIVE = "System/Library/Watchdog/ThermalMonitor.bundle/ThermalMonitor"


def native_model(ctx):
    """ctx 的目标机型 → 温控机型短名（n61ap → N61）。"""
    from patches.system.ios16.impl.rootfs.common import device_model
    model = device_model(ctx)
    hw(model)
    return model


def build(model, src, root):
    """root：原机系统卷。"""
    from patches.device.t7000.impl.rootfs.thermal_import.build import NATIVE_SHA256, sha, validate
    from patches.device.t7000.impl.rootfs.thermal_import.embed import embed
    native = (root / NATIVE).read_bytes()
    if sha(native) != NATIVE_SHA256:
        raise ValueError(f"12.5.8 {model} ThermalMonitor 指纹不符")
    source = (src.os_root() / DAEMON).read_bytes()
    data, profile = embed(source, native, model)
    report = validate(source, data, profile)
    out = src.out / "thermalmonitord"
    out.write_bytes(data)          # embed 保留原签名块，_sign 用 preserve-metadata 沿用 identifier/entitlements
    cdhash = sign(out)
    validate(source, out.read_bytes(), profile)
    (src.out / "thermal.cdhashes").write_text(cdhash + "\n")
    return dict(model=model, cdhash=cdhash, **report)


def deploy(rd, mnt, src):
    put(rd, src.out / "thermalmonitord", f"{mnt}/{DAEMON}")


class Thermal(Patch):
    id = "rootfs.thermal"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "thermalmonitord 加回原机型温控模型（N56/N61 按 list system/device 走）"

    def apply(self, ctx, art=None):
        model = native_model(ctx)
        src = userland(ctx)
        ctx.patch_reports[self.id] = build(model, src, native_root(ctx))
        deploy(ctx.ssh, system(ctx), src)
