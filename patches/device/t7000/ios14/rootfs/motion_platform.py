"""把 N56 放回 14.8 CLPlatformInfo 的受支持分组。

CLPlatformInfo::queryEmbeddedSystemHardware 用 MGIsDeviceOfType 逐个比对 product-id，
N56（21a4d740…）得到硬件枚举 0x34，N61 是 0x35，N66/N66m 是 0x36/0x37，J96 是 0x3d。
随后两个函数用 0xb2 字节的分组表（按枚举取跳转偏移）决定平台能力：

  表 1  locationd 0x100fdcbbf，表 2 紧随其后（+0xb2）
  14.8：0x34、0x35 在两张表里都落到偏移 0，即 "Old hardware,%d is not supported"
  13.7：0x34 在表 1 与 0x35/0x36/0x37 同组，在表 2 与 0x35/0x37 同组（受支持）

13.7 不需要任何补丁就能用传感器，是因为那时 N56 仍在受支持分组。枚举本身保持 0x34，
locationd 里 19 处 N56 专用的 `cmp #0x34` 分支不受影响。

表 1 的结果是运动协处理器类型位：13.7 里 N56 与 N61/N66 同为 0x1f（J96 是 0x17）。
14.8 里 N66m 那一格（0x1e）给出同一个 0x1f，直接借用。

表 2 的结果是 48 位能力掩码（存进 0x1019ddd90，上百处按位判断）。13.7 给 N56 的是
`0xa2be0781`：低位与 J96（同为 A8 + M8/Oscar）相同，高位与 N66 的 iPhone 能力位相同。
14.8 没有任何一组能得出这个值；N66m 那组得 `0xa6be27fe`，少了第 0 位（M8）、多了第 1–6、
13、26 位（A9 的 AOP/SPU），locationd 就去等 0xff0c 页的 AOP 传感器、用 SPU 配置运动协处理器，
而 Oscar 注册的陀螺仪、磁力计、CMA 服务没人用。所以表 2 那一格仍指向 0x95（该分支直接返回
函数开头放进 x10 的初值），再把初值的两条指令从 0xa6be27fe 改成 0xa2be0781。0x95 那组的
其它枚举（0x36、0x37、0x39、0x3a）不会出现在 N56 上。

同一份 CLPlatformInfo 代码和两张表在 dyld cache 里还有两份（CoreLocation、CoreMotion，
客户端进程内判断能力用），三处必须一起改，否则守护进程和客户端对能力的判断不一致。
"""
import hashlib
import shutil
from pathlib import Path

from core import log
from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch
from patches.lib.userland.dyld_cache import apply_edits, plan_userland


LOCATIOND = "usr/libexec/locationd"
LOCATIOND_SIZE = 27_748_960
LOCATIOND_SHA256 = "f2af3f5ec8b8306c48bed59ee5dfff89d47d3e8ede180dc3ba652c2130b31945"
LOCATIOND_PATCHED_SHA256 = "165434b9e90c636d889694ae14fef86e638aa0bafff50ab05c0d60baaafd5d09"

# 表 2 初值：mov w10, #0x27fe / movk w10, #0xa6be, lsl #16 → 0xa2be0781（13.7 的 N56 掩码）
MASK_BEFORE = bytes.fromhex("caff8452" "cad7b472")
MASK_AFTER = bytes.fromhex("2af08052" "ca57b472")

LOCATIOND_EDITS = (
    (0xFDCBF3, b"\x00", b"\x1e"),  # 表 1 [0x34]：Old hardware → 0x1f（同 13.7）
    (0xFDCCA5, b"\x00", b"\x95"),  # 表 2 [0x34]：返回初值的分支
    (0x301274, MASK_BEFORE, MASK_AFTER),  # 表 2 初值
)

CACHE_EDITS = (  # dyld cache VA（18H17 J96）
    (0x185F77488, MASK_BEFORE, MASK_AFTER),  # CoreLocation 表 2 初值
    (0x185FA8182, b"\x00", b"\x1e"),  # CoreLocation 表 1 [0x34]
    (0x185FA8234, b"\x00", b"\x95"),  # CoreLocation 表 2 [0x34]
    (0x18AC317B4, MASK_BEFORE, MASK_AFTER),  # CoreMotion 表 2 初值
    (0x18AD43ABA, b"\x00", b"\x1e"),  # CoreMotion 表 1 [0x34]
    (0x18AD43B6C, b"\x00", b"\x95"),  # CoreMotion 表 2 [0x34]
)


def patch_locationd(data):
    return bytes(macho_patch.edit(data, LOCATIOND_EDITS, "locationd"))


def build_locationd(ctx):
    source = Path(ctx.mount_userland()) / LOCATIOND
    output = Path(ctx.wk("motion-platform/locationd"))
    output.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    if len(data) != LOCATIOND_SIZE or hashlib.sha256(data).hexdigest() != LOCATIOND_SHA256:
        log.die("J96 locationd 不是 18H17 的版本，平台分组补丁不适用")
    patched = patch_locationd(data)
    if hashlib.sha256(patched).hexdigest() != LOCATIOND_PATCHED_SHA256:
        log.die("locationd 平台分组补丁结果不匹配")
    shutil.copy2(source, output)
    output.write_bytes(patched)
    macho_patch.sign(output, macho_patch.PRESERVE, verify=True)
    return str(output)


class MotionPlatform(SourceOverlay):
    id = "rootfs.motion_platform"
    feature = "core"
    note = "N56（硬件枚举 0x34）放回受支持分组：locationd 与 dyld cache 内 CoreLocation/CoreMotion"
    items = (
        SourceItem(source="patch:locationd", dest=LOCATIOND, op="copy",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        return build_locationd(ctx)

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        session = ctx.ssh
        apply_edits(session, self.mount, plan_userland(ctx, CACHE_EDITS, owner=self.id))
        session.sync()
