"""N66 的 AppleH6CamIn 沿用 J71s 内核。补齐 D21 缺少的 A9 插件和 AVGestalt 项。"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from patches.device.s8000.ios16.impl.rootfs.images import mount_image
from patches.lib.dyld_cache import CACHE, plan_edits
from . import resources, telephony

PATCH_ID = "rootfs.n66_camera"
CAPTURE = "System/Library/PrivateFrameworks/CMCapture.framework/N66/"
ADC = "System/Library/PrivateFrameworks/H6ISPServices.framework/adc-poseidon.bin.gz"
CONFIG = {
    ADC: "657160226f42bf71af7bb463e0c9dcb0232c41004b76d2f296a15b9a31162d52",
    CAPTURE + "AVCaptureSession.plist": "7f6e53a454899f16a5adb8c7c80e55790bbaf17395d154636ec345ca75198b8a",
    CAPTURE + "CameraSetup.plist": "154f56fcf901779b4da70c95fd01a7ee1cd2498b1f7e2f420210498d2d55e389",
}
ISP = "System/Library/MediaCapture/H6ISP.mediacapture"
VIDEO = "System/Library/VideoProcessors/"
# J71s 20H392：独立库 SHA256、16K 签名 CDHash、合并 GOT 引用槽数。
PLUGINS = {
    ISP: ("4d968c69ee4d7f5b56ed089fd6716c36d4ef3a3ecca15ce9185c1e60a095be1c",
          "c1ddb24afd92eda8fe5dd49a80f592a0dcd1d714", 898),
    VIDEO + "HDR.videoprocessor": ("4bdec9f8717d7ad846a1e4e22182b9d22204ad4aa93311d5c1824fa970d5a177",
                                  "4021a9f060c86ee3db7737225ab7eaa249652a46", 181),
    VIDEO + "QRM.videoprocessor": ("43aee56fcb58599a876d802474cd74b49ce6608180c1570801a91b8a205c854c",
                                  "6e25cecee6634050289369060a2ca1e45e49135f", 100),
    VIDEO + "TMBNR.videoprocessor": ("96d803a3af68f6984a0aefd4fe140f39afd7f82a90f64f5570531cf34f6011a5",
                                    "6738f8d139e7c6b8e18d0aeea540fec9d625770b", 171),
}

# 按 19H422 N66 和 J71s 两张表的差异，映射到 20H392 AVFCapture 的对应字段。
# 保留前置闪光灯、Iris、流水线拍照。N66 有 OIS、4K30、1080p120 和 720p240。
BASE = 0x1D76B23F8
NAME = (0x19F1384EF, b"J71s-J72s-J71t-J72t\0", b"N66-J72s-J71t-J72t\0\0")
FLAGS = (0x01, 0x04, 0x30, 0x31, 0x33, 0x40, 0x41, 0x4F, 0x52)
LIMITS = ((0xB8, 100, 250), (0xD8, 2**63 - 1, 120), (0xE0, 120, 240),
          (0xF8, 30, 60), (0x100, 2**63 - 1, 30), (0x108, 30, 60), (0x120, 31, 29))
EDITS = [NAME, (BASE + 0x3B, b"\1", b"\0")] + [(BASE + i, b"\0", b"\1") for i in FLAGS] + [
    (BASE + i, old.to_bytes(8, "little"), new.to_bytes(8, "little")) for i, old, new in LIMITS]


@dataclass(frozen=True)
class CacheFile:
    FILE: str
    STOCK_SHA256: str
    PATCHED_SHA256: str
    STOCK_CDHASH: str
    PATCHED_CDHASH: str


CACHES = (
    CacheFile(CACHE + ".09",
              "06ade544caa6dc80e1872ad9726c441da24b5261f4b8c481e44c7f422e364e97",
              "3df2e854e23767082025105dd8647e5e6d4bbda7fc4df472d314a7f083b0454b",
              "95a7295570f256f3316e61b2e1fa1861ffd49583", "71c4fdeae0f4203f9530cfc70919bd48ebecb211"),
    CacheFile(CACHE + ".27.dylddata",
              "c53c70c0e3a1a5a1b7f5ba785ff3c821989aafc6456b41340aa2e273a470105e",
              "31b33625af7a58d63fb40ca2057354d71f5494a8f423a38b18beb11a3cc25737",
              "531e65f8ebdee994b5af6cac0830ccf235184b08", "3c6b79f88fa66cce100ed7089a53284d32921fc3"),
)


def plans(root):
    changes = plan_edits(root, EDITS, owner=PATCH_ID)
    result = []
    for profile, file in zip(CACHES, changes["files"], strict=True):
        directory, = file["directories"]
        if (file["path"] != profile.FILE or directory["original_cdhash"] != profile.STOCK_CDHASH
                or directory["cdhash"] != profile.PATCHED_CDHASH or directory["page_size"] != 16384):
            raise ValueError("AVFCapture 子缓存与 D21 20H392 不符")
        result.append((profile, dict(changes, files=[file])))
    return result


def restore(ctx):
    # 取消 camera 时新的 TrustCache 不再收两个子缓存的补丁签名。
    # 先取消机型注册，再还原能力。原版页哈希未变时无需回传整个子缓存。
    from patches.device.s8000.ios16.impl.rootfs.cryptexes import STORE, check_mount
    check_mount(ctx)
    for profile, plan in plans(ctx.install_images["cryptex_os"]):
        path = f"{STORE}/OS/{profile.FILE}"
        hashes = plan["files"][0]["hash_edits"]
        if hashes and all(ctx.ssh.read_range(path, e["offset"], len(e["before"]) // 2).hex() == e["before"]
                          for e in hashes):
            continue
        telephony.deploy(ctx, plan, profile=profile, restore=True)


def _derive(cache, target_cache, work):
    from patches.lib.dsc_derive import derive
    from patches.lib.dsc_derive.cache import CacheIndex
    from patches.device.t7000.ios16.impl.rootfs import agx

    tool = derive.extractor(work)
    with CacheIndex(cache) as source, CacheIndex(target_cache) as target:
        resolver = derive.Resolver(source)
        for name, (_, _, count) in PLUGINS.items():
            lib = "/" + name
            if lib in target.images or not set(source.images[lib].dependencies) <= target.images.keys():
                raise ValueError(f"{lib} 已存在或缺少依赖")
            extracted = derive.extract(cache, tool, lib, work / "extracted")
            # H6 的 memmove 跳转岛最终指向 libsystem_platform 的实现。
            plan = agx._plan_got(extracted, source, aliases_by_export={"__platform_memmove": "_memmove"})
            # ISP 固件和 QRM 的 MTLB 数据不能当跨库指针处理。
            opaque = name in (ISP, VIDEO + "QRM.videoprocessor")
            derive.build_one(lib, extracted, work / "libraries", work, source, target, resolver,
                             skip_sections={("__DATA", "__data")} if opaque else ())
            binary = work / "libraries" / name
            _, slots = agx._apply_got(binary, plan)
            agx._rename_binds(binary, plan, slots)
            if len(slots) != count or agx._check_binds(binary, plan, slots):
                raise ValueError(f"{lib} GOT 绑定不符")
            derive.check_layout(binary)
            subprocess.run(["codesign", "-s", "-", "-f", "--pagesize", "16384",
                            "--digest-algorithm=sha256", str(binary)], check=True)
            subprocess.run(["codesign", "--verify", str(binary)], check=True)


def _read(root, expected):
    files = {}
    for name, digest in expected.items():
        path = root / name
        if path.resolve() != root.resolve() / name or not path.is_file():
            raise ValueError(f"相机资源路径异常：{name}")
        files[name] = path.read_bytes()
        if sha256(files[name]).hexdigest() != digest:
            raise ValueError(f"相机资源摘要不符：{name}")
    return files


def prepare(ctx):
    files = _read(Path(ctx.mount_rootfs("n66")), CONFIG)
    dest = Path(ctx.derived_root) / "camera"
    hashes = {name: row[0] for name, row in PLUGINS.items()}
    if dest.is_symlink():
        raise ValueError("相机缓存不能是符号链接")
    if not dest.exists():
        with TemporaryDirectory(dir=dest.parent) as temp:
            work = Path(temp)
            _derive(mount_image(ctx, "j71s_cryptex_os") / CACHE, ctx.install_images["cryptex_os"] / CACHE, work)
            _read(work / "libraries", hashes)
            (work / "libraries").rename(dest)
    return {**files, **_read(dest, hashes)}


def deploy(ctx):
    changes = plans(ctx.install_images["cryptex_os"])
    added = resources.reconcile(ctx, prepare(ctx), system_link=False, executables=PLUGINS)
    # 先写能力值，再注册机型，两个步骤都支持中断重试。
    updated = [profile.FILE for profile, plan in reversed(changes)
               if telephony.deploy(ctx, plan, profile=profile)]
    return dict(added=added, updated=updated)
