"""IPSW 里的固件件：谁要就按“机型-版本/名字”取，本地没有当场生成，不用事先登记。

    get("j96-17H35/kernel.raw")        → ipsw/cache/derived/firmware/j96-17H35/kernel.raw

名字见 MAKERS。整包 IPSW 在本地就从里面解，没有就只从 Apple 取那几个文件（要系统镜像的 wifi 除外）。
只依赖 IPSW，不需要设备；要设备才能得到的（解密的 iBSS/iBEC）在 state/<设备>/，见 iboot()。
"""
import json
import os
import plistlib
import shutil
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

from ports.ipsw_sources import SOURCES, ipsw_for
from . import log

REPO = Path(__file__).resolve().parents[1]
IPSW_DIR = REPO / "ipsw"                                     # 自动下载或用户自己放的 IPSW，不进 Git
ROOT = IPSW_DIR / "cache/derived/firmware"
IMG4 = REPO / "tools/img4lib/img4"
DT_PARSE = REPO / "tools/devicetree-parse/devicetree-parse"
WIFI = "usr/share/firmware/wifi"
CHIP = "C-4345__s-B1"                                        # N56、N61 的 Wi-Fi
CUSTOM = "REFRACT_IPSW_FILES"                                # 用户另外指定的 IPSW：{文件名: 路径}，放环境变量里子进程也认


def get(spec):
    """取一件固件，返回路径。"""
    out = ROOT / spec
    if not out.exists():
        source, name = spec.split("/")
        log.log(f"从 IPSW 生成 {spec}…")
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as work:
            made = Path(work) / name
            MAKERS[name](source, made)
            try:
                made.replace(out)                            # 做完才放到位：中途断了不会留下半截
            except OSError:
                if not out.exists():                         # 目录不能覆盖：别的进程先放好了就用它的
                    raise
    return out


# ---- 各种固件件怎么来 ----
def _component(source, key, out):
    board, build = source.rsplit("-", 1)
    with open_ipsw(ipsw_for(board, build)) as archive:
        with archive.open(member(archive, board, key, build)) as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst, 8 << 20)


def _unpack(source, name, out):
    subprocess.run([str(IMG4), "-i", str(get(f"{source}/{name}")), "-o", str(out)], check=True, stdout=subprocess.DEVNULL)


def _kernel(source, out):
    """解出内核；iPhone 和 A9 起的 iPad 外面包着一层单架构 fat 头，去掉。"""
    _unpack(source, "KernelCache", out)
    data = out.read_bytes()
    if data[:8] == bytes.fromhex("cafebabe00000001"):
        offset, size = struct.unpack(">2I", data[16:24])
        out.write_bytes(data[offset:offset + size])


def _devicetree(source, out):
    raw = out.with_name("raw")
    _unpack(source, "DeviceTree", raw)
    with open(out, "wb") as dst:
        subprocess.run([str(DT_PARSE), str(raw)], stdout=dst, check=True)


def _wifi(source, out):
    """系统镜像里的 4345 Wi-Fi 固件。"""
    from . import dmg
    board, build = source.rsplit("-", 1)
    image, mountpoint = out.with_name("os.dmg"), out.with_name("root")
    with zipfile.ZipFile(whole_ipsw(ipsw_for(board, build))) as archive:
        with archive.open(member(archive, board, "OS", build)) as src, open(image, "wb") as dst:
            shutil.copyfileobj(src, dst, 8 << 20)
    root = Path(dmg.attach(image, mountpoint))
    try:
        shutil.copytree(root / WIFI / CHIP, out / CHIP, copy_function=shutil.copyfile)
    finally:
        dmg.detach(mountpoint)


MAKERS = {
    **{key: lambda source, out, key=key: _component(source, key, out) for key in ("KernelCache", "DeviceTree", "StaticTrustCache")},
    "kernel.raw": _kernel,
    "DeviceTree.jsonc": _devicetree,
    "wifi": _wifi,
}


# ---- IPSW ----
def member(archive, board, key, build=None):
    """BuildManifest 里这台机型的某个组件在 IPSW 里的路径。"""
    manifest = plistlib.loads(archive.read("BuildManifest.plist"))
    if build and manifest["ProductBuildVersion"] != build:
        log.die(f"{board} 需要 {build}，IPSW 是 {manifest['ProductBuildVersion']}")
    identity = next(i for i in manifest["BuildIdentities"] if i["Info"].get("DeviceClass", "").lower().removesuffix("ap") == board)
    return identity["Manifest"][key]["Info"]["Path"]


def use_ipsw(name, path):
    """用户另外指定的 IPSW 文件。"""
    os.environ[CUSTOM] = json.dumps({**json.loads(os.environ.get(CUSTOM, "{}")), name: os.path.abspath(path)})


def custom_ipsw(name):
    return json.loads(os.environ.get(CUSTOM, "{}")).get(name)


def local_ipsw(name):
    """这份 IPSW 在本地的位置（不管在不在）。"""
    return custom_ipsw(name) or os.path.join(IPSW_DIR, name)


def whole_ipsw(name):
    """本地的整包 IPSW，没有就下载（要用户同意）。"""
    path, source = local_ipsw(name), None if custom_ipsw(name) else SOURCES.get(name)
    if source and not os.path.exists(path):
        from . import ipsw_download                          # 用到 fcntl，只看补丁清单的宿主不需要
        if ipsw_download.confirmed(name, source["size"]):
            ipsw_download.fetch(path, **source)
    if not os.path.isfile(path):
        hint = "（自己放进去，或设 REFRACT_DOWNLOAD_IPSW=1 让它下载）" if source else ""
        log.die(f"找不到 IPSW: {path}{hint}")
    return path


def open_ipsw(name):
    """打开 IPSW 取里面的小文件：本地有整包用本地的，没有就直接从 Apple 取那几个。"""
    path = local_ipsw(name)
    if os.path.exists(path) or custom_ipsw(name):
        return zipfile.ZipFile(path)
    from . import ipsw_download
    log.log(f"本地没有 {name}，只从 Apple 取要用的文件…")
    return ipsw_download.open_remote(SOURCES[name]["url"], SOURCES[name]["size"])


# ---- 解密的 iBSS/iBEC ----
IBOOT = {"ibss_src": "iBSS.patched", "ibec_dec": "iBEC.dec"}


def iboot_path(ctx, key):
    """按设备放在 state/<设备>/iboot-<版本>/：只有设备自己解得开，所以不算缓存，清缓存不动它。"""
    return REPO / "state" / ctx.t["device"]["id"] / f"iboot-{ctx.t['native']['build']}" / IBOOT[key]


def iboot(ctx, key):
    path = iboot_path(ctx, key)
    if not path.exists():
        log.log("解密 iBSS/iBEC：设备需处于 DFU…")
        decrypt_iboot(ctx.ipsw_input(ctx.native), ctx.tool("gaster"), ctx.tool("iBoot64Patcher"), ctx.t["device"]["model"],
                      *(iboot_path(ctx, k) for k in IBOOT))
    return path


def decrypt_iboot(ipsw, gaster, patcher, model, ibss_out, ibec_out):
    """解密原机 iBSS/iBEC 并给 iBSS 打补丁。设备需处于 DFU（密钥由设备 AES 引擎解开）。

    文件名按 BuildManifest 里本机型（DeviceClass）的条目取。"""
    ibss_out, ibec_out = Path(ibss_out), Path(ibec_out)
    for path in (ibss_out, ibec_out):
        path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        ibss, ibec = work / "iBSS", work / "iBEC"
        with zipfile.ZipFile(ipsw) as archive:
            for out in (ibss, ibec):
                out.write_bytes(archive.read(member(archive, model.lower().removesuffix("ap"), out.name)))
        # 设备可能已处于 pwned DFU（上一次中断留下的）：重复 pwn 会让 USB 句柄紊乱、decrypt 失败
        irecovery = shutil.which("irecovery") or str(Path(gaster).parent / "irecovery")
        try:
            pwned = "PWND" in (subprocess.run([irecovery, "-q"], capture_output=True, text=True,
                                              errors="replace", timeout=10).stdout or "")
        except (OSError, subprocess.SubprocessError):
            pwned = False
        if not pwned:
            subprocess.run([str(c) for c in (gaster, "pwn")], check=True)
        subprocess.run([str(c) for c in (gaster, "decrypt", ibss, work / "iBSS.dec")], check=True)
        subprocess.run([str(c) for c in (gaster, "decrypt", ibec, ibec_out)], check=True)
        subprocess.run([str(patcher), str(work / "iBSS.dec"), str(ibss_out)], check=False)
        if not ibss_out.exists():
            raise SystemExit("iBoot64Patcher 未生成 iBSS")
