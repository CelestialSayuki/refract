"""iOS 16 rootfs 共用：派生目录、D21 镜像挂载、4K 页签名、写入核对、本机 SystemA 取文件。"""
import hashlib
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from core import dmg as dmgs

REPO = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
CACHE = REPO / "ipsw/cache/derived/ios16-20H392"
OUT = CACHE / "rootfs"                  # 重签产物与 <名字>.cdhashes（trust cache 并入）
DYLD4K = CACHE / "dyld4k"
IPSW = REPO / "ipsw/iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw"
IMAGES = {"os": "087-86694-044.dmg", "cryptex_os": "087-86588-047.dmg", "cryptex_app": "087-86715-047.dmg"}
PRESERVE_METADATA = "--preserve-metadata=identifier,entitlements,requirements,flags"


def image(name):
    """D21 16.7.16 的系统镜像 / cryptex 只读挂载点（owners 模式；已挂就复用）。"""
    dmg = CACHE / IMAGES[name]
    if not dmg.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(IPSW) as z, z.open(IMAGES[name]) as s, open(dmg.with_suffix(".part"), "wb") as d:
            shutil.copyfileobj(s, d, 1 << 24)
        dmg.with_suffix(".part").replace(dmg)
    mnt = CACHE / "mnt" / name
    dmgs.attach(dmg, mnt)
    if not dmgs.owners_on(mnt):
        raise RuntimeError(f"{name} 未以 owners 模式挂载（{mnt}）")
    return mnt


def os_root():
    return image("os")


_ROOTFS = {}


def rootfs(ipsw, entry):
    """其他 IPSW 的 rootfs 只读挂载根目录。DMG 放 ipsw/cache/（与 ctx.rootfs_dmg 共用），已挂就复用。"""
    if entry not in _ROOTFS:
        dmg = REPO / "ipsw/cache" / entry
        if not dmg.exists():
            dmg.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(ipsw) as z, z.open(entry) as s, open(dmg.with_suffix(".part"), "wb") as d:
                shutil.copyfileobj(s, d, 1 << 24)
            dmg.with_suffix(".part").replace(dmg)
        _ROOTFS[entry] = Path(dmgs.reusable(dmg) or dmgs.attach(dmg, CACHE / "mnt" / dmg.stem))
    return _ROOTFS[entry]


def sign(path, metadata=PRESERVE_METADATA):
    """A8 内核只认 4K 页签名（宿主 codesign 默认可能给 16K）。返回 cdhash。"""
    subprocess.run(["codesign", "-s", "-", "-f", "--pagesize", "4096", metadata, str(path)],
                   check=True, capture_output=True)
    os.chmod(path, 0o755)
    info = subprocess.run(["codesign", "-dvvv", str(path)], capture_output=True, text=True).stderr
    return re.search(r"CDHash=([0-9a-f]{40})", info).group(1)


def put(rd, local, dest, mode=0o755):
    """写入单个文件（root:wheel），按大小与首尾 64 字节读回核对。"""
    data = Path(local).read_bytes()
    rd.sh(f'mkdir -p "{os.path.dirname(dest)}"')
    rd.deploy_path(str(local), dest)
    rd.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod {mode:o} "{dest}"')
    if int(rd.sh(f'ls -l "{dest}"').split()[4]) != len(data) or \
            rd.read_range(dest, 0, 0x40) != data[:0x40] or \
            rd.read_range(dest, max(0, len(data) - 0x40), min(0x40, len(data))) != data[-0x40:]:
        raise RuntimeError(f"{dest}: 写回校验失败")


def personalized_preboot(ctx):
    """个性化 Preboot 目录（System 卷内相对路径），开机后覆盖 /usr/standalone/firmware 等。"""
    return f"private/preboot/{hashlib.sha1(Path(ctx.im4m()).read_bytes()).hexdigest().upper()}"


def system_a(ctx, relative):
    """本机原 iOS 12 SystemA 上的文件：有 donor 快照读快照，否则只读挂载 s1 读取。"""
    if ctx.donor_dir:
        return (Path(ctx.donor_dir) / relative).read_bytes()
    ctx.ssh.mount(ctx.t["mounts"]["native"], "/mnt1", ro=True)
    data = ctx.ssh.sh(f'cat "/mnt1/{relative}"')
    if not data:
        raise RuntimeError(f"SystemA 上 {relative} 为空")
    return data


def device_model(ctx):
    """目标机型短名：iPhone 6 Plus → N56，iPhone 6 → N61。"""
    model = (ctx.t.get("device", {}).get("model") or "n56ap").upper()
    return model[:-2] if model.endswith("AP") else model
