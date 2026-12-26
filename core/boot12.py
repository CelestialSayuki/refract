"""经 DFU 启动原机 iOS 12（s1）。

LLB 换成 logo（refract.py llb dfu）后开机默认进 DFU，12 也要从这里启动。
启动链与 13–16 相同：12.5.8 的 iBSS、iBEC（共用解密件；iBEC 写 boot-args，root-matching 指到
disk0s1s1），加 12.5.8 IPSW 里原版的 DeviceTree、静态 TrustCache、内核，按本机 ticket 签名。
"""
import os
import plistlib
import shutil
import zipfile

from patches.shared.ibss.pmu_hib_flag import PmuHibFlag

from . import log, target
from .context import Context, REPO
from .flow import build_logo, send_chain
from .ramdisk import Ramdisk
from .tools import Tools, run

BOOTARGS = "rd=disk0s1s1"
ROOT_PART = 1
# 构建清单条目 → (启动链名, img4 类型)
COMPONENTS = {"DeviceTree": ("DT", "rdtr"), "StaticTrustCache": ("TC", "rtsc"), "KernelCache": ("KC", "rkrn")}


def _context():
    # 只含原机系统的清单：工具与原机 iBSS/iBEC 解密件
    return Context(target.native(), workdir=os.path.join(REPO, "build", "ios12"))


def system_image(ctx):
    """原机 12.5.8 的系统镜像；缓存里没有（比如在固件页删过）就从原机 IPSW 解出来。"""
    image = os.path.join(REPO, "ipsw", "cache", ctx.t["native"]["rootfs_entry"])
    if not os.path.exists(image):
        os.makedirs(os.path.dirname(image), exist_ok=True)
        with zipfile.ZipFile(ctx.ipsw_input(ctx.native)) as archive, archive.open(os.path.basename(image)) as src:
            with open(image + ".part", "wb") as dst:
                shutil.copyfileobj(src, dst, 8 << 20)
        os.replace(image + ".part", image)
    return image


def _members(archive, model):
    manifest = plistlib.loads(archive.read("BuildManifest.plist"))
    identity = next(bi for bi in manifest["BuildIdentities"]
                    if bi["Info"].get("DeviceClass") == model and bi["Info"].get("RestoreBehavior") == "Erase")
    return {key: identity["Manifest"][key]["Info"]["Path"] for key in COMPONENTS}


def build(ctx):
    w, t = ctx.wk, Tools(ctx)
    log.log(f"构建 iOS 12 启动组件 → {ctx.work}")
    t.img4_sign(PmuHibFlag().apply(ctx, ctx.donor("ibss_src")), w("boot_iBSS.img4"), "ibss")
    t.iboot_patch(ctx.donor("ibec_dec"), w("iBEC.patched"), BOOTARGS)
    t.kairos(w("iBEC.patched"), w("iBEC.kairos"), ROOT_PART)
    t.img4_sign(w("iBEC.kairos"), w("boot_iBEC.img4"), "ibec")
    with zipfile.ZipFile(ctx.ipsw_input(ctx.native)) as archive:
        for key, member in _members(archive, ctx.t["device"]["model"]).items():
            name, tag = COMPONENTS[key]
            im4p = w(os.path.basename(member))
            with archive.open(member) as src, open(im4p, "wb") as dst:
                dst.write(src.read())
            run([ctx.tool("img4"), "-i", im4p, "-o", w(f"boot_{name}.img4"), "-M", ctx.im4m(), "-T", tag])
    build_logo(ctx, w("boot_logo.img4"))
    imgs = {n: w(f"boot_{n}.img4") for n in ("iBSS", "iBEC", "DT", "TC", "KC")}
    imgs["logo"] = w("boot_logo.img4")
    return imgs


def boot():
    """设备需在 DFU。每次都按当前 IM4M 重新签（几秒钟），刷机后不会拿到旧 ticket 的组件。"""
    ctx = _context()
    imgs = build(ctx)
    Ramdisk(ctx).dfu_ensure()
    send_chain(ctx, imgs, "12.5.8")
    return 0
