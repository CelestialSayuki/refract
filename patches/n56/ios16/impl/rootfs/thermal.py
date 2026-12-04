"""16.7.16 thermalmonitord 加回 N56 温控模型（做法同 15 rootfs/thermal）。

8 Plus 16 的 thermalmonitord 没有 N56 的产品类（tm2d98…），N56AP-Info.plist 在也只会
"No sensors found"。把 12.5.8 原生 ThermalMonitor 里 N56 类的三个方法导入进来，在产品工厂
入口先比对 N56 的产品 ID 再选这个类——全部复用 15 的 thermal.embed / validate；16 只差
工厂尾部用 objc_msgSend$sel 存根（native.discover / msgsend_target 已兼容）。

产物和 thermal.cdhashes 在 ipsw/cache/derived/ios16-20H392/rootfs/，probe.build_tc 会并入 TC。
"""
import subprocess

from patches.n56.ios16.impl.rootfs.common import OUT, REPO, os_root, put, sign

DAEMON = "usr/libexec/thermalmonitord"
NATIVE = "System/Library/Watchdog/ThermalMonitor.bundle/ThermalMonitor"
NATIVE_IPSW = REPO / "ipsw/iPhone_5.5_12.5.8_16H88_Restore.ipsw"
NATIVE_DIR = OUT / "thermal-native"


def _native():
    path = next(NATIVE_DIR.glob(f"*/{NATIVE}"), None)
    if path is None:
        subprocess.run(["ipsw", "extract", "--files", "--pattern", f".*{NATIVE}$",
                        "-o", str(NATIVE_DIR), str(NATIVE_IPSW)], check=True, capture_output=True)
        path = next(NATIVE_DIR.glob(f"*/{NATIVE}"))
    return path.read_bytes()


def build():
    from patches.n56.shared.impl.rootfs.thermal_import.build import NATIVE_SHA256, sha, validate
    from patches.n56.shared.impl.rootfs.thermal_import.embed import embed
    native = _native()
    if sha(native) != NATIVE_SHA256:
        raise ValueError("12.5.8 N56 ThermalMonitor 指纹不符")
    source = (os_root() / DAEMON).read_bytes()
    data, model = embed(source, native)
    report = validate(source, data, model)
    out = OUT / "thermalmonitord"
    out.write_bytes(data)          # embed 保留原签名块，_sign 用 preserve-metadata 沿用 identifier/entitlements
    cdhash = sign(out)
    validate(source, out.read_bytes(), model)
    (OUT / "thermal.cdhashes").write_text(cdhash + "\n")
    return dict(cdhash=cdhash, **report)


def deploy(rd, mnt):
    put(rd, OUT / "thermalmonitord", f"{mnt}/{DAEMON}")
