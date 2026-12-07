"""16.7.16 thermalmonitord 加回 N56 温控模型（做法同 15 rootfs/thermal）。

8 Plus 16 的 thermalmonitord 没有 N56 的产品类（tm2d98…），N56AP-Info.plist 在也只会
"No sensors found"。把 12.5.8 原生 ThermalMonitor 里 N56 类的三个方法导入进来，在产品工厂
入口先比对 N56 的产品 ID 再选这个类——全部复用 15 的 thermal.embed / validate；16 只差
工厂尾部用 objc_msgSend$sel 存根（native.discover / msgsend_target 已兼容）。

产物和 thermal.cdhashes 在 ipsw/cache/derived/ios16-20H392/rootfs/，probe.build_tc 会并入 TC。
"""
from core.native_device import native_device
from patches.n56.ios16.impl.rootfs.common import OUT, REPO, os_root, put, rootfs, sign, system_a

DAEMON = "usr/libexec/thermalmonitord"
NATIVE = "System/Library/Watchdog/ThermalMonitor.bundle/ThermalMonitor"
NATIVE_IPSW = REPO / "ipsw/iPhone_5.5_12.5.8_16H88_Restore.ipsw"
NATIVE_ROOTFS = "038-87140-057.dmg"


def _native(ctx=None):
    if ctx is not None and (getattr(ctx, "donor_dir", None) or getattr(ctx, "_ssh", None)):
        return system_a(ctx, NATIVE)
    if ctx is not None:
        dev_ipsw = REPO / "ipsw" / ctx.t["native"]["ipsw"]
        if dev_ipsw.is_file():
            return (rootfs(dev_ipsw, NATIVE_ROOTFS) / NATIVE).read_bytes()
    return (rootfs(NATIVE_IPSW, NATIVE_ROOTFS) / NATIVE).read_bytes()


def build(ctx=None):
    from patches.n56.shared.impl.rootfs.thermal_import.build import NATIVE_SHA256, sha, validate
    from patches.n56.shared.impl.rootfs.thermal_import.embed import embed
    model_name = native_device(ctx).model if ctx is not None else "N56"
    native = _native(ctx)
    if sha(native) != NATIVE_SHA256:
        raise ValueError("12.5.8 ThermalMonitor 指纹不符")
    source = (os_root() / DAEMON).read_bytes()
    data, model = embed(source, native, model=model_name)
    report = validate(source, data, model)
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"thermalmonitord.{model_name.lower()}"
    out.write_bytes(data)          # embed 保留原签名块，_sign 用 preserve-metadata 沿用 identifier/entitlements
    cdhash = sign(out)
    validate(source, out.read_bytes(), model)
    (OUT / "thermal.cdhashes").write_text(cdhash + "\n")
    return dict(cdhash=cdhash, **report)


def deploy(ctx, rd, mnt):
    model_name = native_device(ctx).model
    put(rd, OUT / f"thermalmonitord.{model_name.lower()}", f"{mnt}/{DAEMON}")
