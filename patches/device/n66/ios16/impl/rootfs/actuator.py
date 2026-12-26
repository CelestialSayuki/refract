"""D21 20H392 VirtualAudio 的 N66 触觉马达设置。"""
from hashlib import sha256
from pathlib import Path, PurePosixPath
import plistlib
from tempfile import TemporaryDirectory
from uuid import uuid4

from patches.device.s8000.ios16.impl.rootfs.cryptexes import check_mount
from patches.lib.arm64e import rehash_macho
from . import resources

PATCH_ID = "rootfs.n66_actuator"
FILE = "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"
DEST = "/mnt6/" + FILE
STOCK_SHA256 = "9a0ad6191f3d61ab148810895520b41f23dcaf5ecac0541e2406d8e82f3eb8ff"
PREVIOUS_SHA256 = "623f41d268da008d40c5b723e07a837ea20ac46411e471ffc9448f52d7e2459e"
PATCHED_SHA256 = "73ac39fd600cbdb4ab1fce1225b6b6a0a8a3e884c511fe1183f45b17af232a85"
STOCK_CDHASH = "f76025889873fe03e2a630c561dd87582fa37407"
PATCHED_CDHASH = "3efce2417f62e66d17e65e0ea079e601c81f05c1"

# 19H422：N66(94) 与 N71(96) 同到 0x31e21c，使用开环 V0/I0。
# 20H392：产品名表 0x4990ea 中二者为 108/110。马达表沿用 0x2fdd84 -> 0x2fdeb8。
TABLE = 0x499250
N66 = TABLE + 108
N71 = TABLE + 110

# 19H422 共用路由处理器 0x166e58、数据库 0x1337b0/0x133c64 和换能器
# 构造器 0x319d94。20H392 若只恢复马达表，会有物理 Actuator 但缺少
# VirtualAudioDevice_Actuator，Legacy Vibe Engine 按 UID 查找时失败。
# (表首地址，首个产品编号，N66 原值，N71 原值)，后两列是小端跳转表项。
MODEL_TABLES = (
    (TABLE, 0, b"\x7f", b"\x69"),
    (0x498BF8, 6, b"\x4e\x04", b"\xf9\x03"),  # Routing handlers
    (0x498F62, 6, b"\x35\x08", b"\xce\x05"),  # RoutingDatabase
    (0x49965A, 6, b"\x6d", b"\x65"),          # Transducer database
)

# 0x22af54 尾调用路由构造器，w0 仍是原产品编号。合并两个清零操作，
# 用已保存的 w20 跨调用保留编号，给 0x291418 传 N66/N71 各自的调音名。
ROUTE_NAME_EDITS = (
    (0xF7AA4, "ffa30039ff2f00b9", "f403002aff7f0529"),  # mov w20,w0; stp wzr,wzr,[sp,#0x28]
    (0xF7DA8, "c10d8052", "e103142a"),                  # mov w1,w20
)


def sound_files(native, system):
    # 16 的 CMSession 改从 MediaExperience 读表。Default 没有 1519–1521 的
    # Orb 规则，单独装 VirtualAudio 会出现 Audio=1、Vibration=0、No audio data。
    model = native / "System/Library/Frameworks/MediaToolbox.framework/N66"
    default = system / resources.MEDIA_EXPERIENCE / "Default"
    names = ("SystemSoundRingerSettings.plist", "SystemSoundVibrationPatterns.plist")
    original = resources._group(model, (model / name for name in names), 2,
                                "9f6a2159819e21b0a5444bcd6745a1095b8b6e885d9d5a9fd4712f31b74e3550")
    files = resources._group(default, default.glob("*.plist"), 13,
                             "9f91b9eb3e07e343c0f09e047e1fe94f5970acff2d3a10c4e105e9a77dd7e22a")
    # 其余音量、路由等文件保持原来的 Default 值，保留 iOS 16 新增的声音。
    for name in names:
        merged = {**plistlib.loads(files[name]), **plistlib.loads(original[name])}
        files[name] = plistlib.dumps(merged, fmt=plistlib.FMT_BINARY)
    return {f"{resources.MEDIA_EXPERIENCE}/N66/{name}": data for name, data in files.items()}


def build(source):
    if sha256(source).hexdigest() != STOCK_SHA256:
        raise ValueError("VirtualAudio 不是预期的 D21 20H392 原版")
    data = bytearray(source)
    for table, first, old, shared in MODEL_TABLES:
        width = len(old)
        dest = table + (108 - first) * width
        ref = table + (110 - first) * width
        if source[dest:dest+width] != old or source[ref:ref+width] != shared:
            raise ValueError(f"VirtualAudio 机型表不符：{table:#x}")
        data[dest:dest+width] = shared
    for offset, before, after in ROUTE_NAME_EDITS:
        pos = slice(offset, offset + len(bytes.fromhex(before)))
        if source[pos] != bytes.fromhex(before):
            raise ValueError(f"VirtualAudio 路由构造器不符：{offset:#x}")
        data[pos] = bytes.fromhex(after)
    # 原件为 ad-hoc 签名，保留插件的 Info.plist 和 CodeResources 绑定。
    if (rehash_macho(data) != [(bytes.fromhex(PATCHED_CDHASH), 2)]
            or sha256(data).hexdigest() != PATCHED_SHA256):
        raise ValueError("VirtualAudio 成品校验失败")
    return bytes(data)


def read(rd, path):
    parents = reversed(PurePosixPath(DEST).parents[:-1])
    guard = " && ".join(f"test -d {p} && test ! -L {p}" for p in parents)
    return rd.sh(f"{guard} && test -f {path} && test ! -L {path} && cat {path}")


def deploy(ctx, enabled):
    if ctx.t["name"] != "n66-ios16" or ctx.t["build"] != "20H392":
        raise ValueError("仅适用于 n66-ios16 20H392")
    check_mount(ctx)
    rd = ctx.ssh
    current = read(rd, DEST)
    digest = sha256(current).hexdigest()
    if enabled:
        if digest == PATCHED_SHA256:
            return False
        source = (ctx.install_images["os"] / FILE).read_bytes() if digest == PREVIOUS_SHA256 else current
        wanted = build(source)
    else:
        # 关闭振动只还原本补丁生成的文件，不触碰第三方版本。
        if digest not in (PATCHED_SHA256, PREVIOUS_SHA256):
            return False
        wanted = (ctx.install_images["os"] / FILE).read_bytes()
        if sha256(wanted).hexdigest() != STOCK_SHA256:
            raise ValueError("还原源 VirtualAudio 校验失败")
    tmp = DEST + ".n66-" + uuid4().hex
    rd.sh(f"test ! -e {tmp} && test ! -L {tmp}")
    try:
        with TemporaryDirectory() as folder:
            local = Path(folder, "VirtualAudio")
            local.write_bytes(wanted)
            rd.deploy_path(str(local), tmp)
        rd.sh(f'/usr/sbin/chown 0:0 "{tmp}" && chmod 755 "{tmp}"')
        check_mount(ctx)
        if read(rd, tmp) != wanted or read(rd, DEST) != current:
            raise ValueError("VirtualAudio 临时文件或原件回读不符")
        rd.sh(f"mv -f {tmp} {DEST} && sync")
        if read(rd, DEST) != wanted:
            raise ValueError("VirtualAudio 写入后回读不符")
    finally:
        rd.sh(f"rm -f {tmp}", check=False)
    return True
