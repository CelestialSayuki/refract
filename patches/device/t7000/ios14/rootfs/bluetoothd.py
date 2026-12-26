"""让 18H17 bluetoothd 把 N56 归入现役的芯片组与机型分支。"""
import hashlib
import shutil
from pathlib import Path

from core import log
from core.overlay import SourceItem, SourceOverlay
from patches.device.t7000.impl.rootfs.bluetoothd import identity_edits
from patches.lib.userland import macho_patch


SOURCE_SIZE = 7_053_808
SOURCE_SHA256 = "187f761ff663616a1480071943f7862ce61a854bc9b57ed1d1fd727a30a19533"
PATCHED_SHA256 = "f6247a260667b079395efc0a1fccb0d9a07291412705c2d5e1f8091d33ec3571"

# 两版之间枚举重排过，12.5.8 的编号不能直接搬：
#   芯片组  12.5.8: 3=BCM_4345 4=BCM_4350C2 5=BCM_4350C5
#           18H17 : 0=BCM_4350C2 3=BCM_4350 5=BCM_4350C5，已没有 BCM_4345
#   机型序号 12.5.8: 2=N56 4=N66
#           18H17 : 0=N66（product-id 已与 N66 DeviceTree 核对），N56 已删除
# 改的是 0x100238468 芯片组工厂 BCM_4350C2 组（id 0）的第二个机型，和 0x10027b198 机型序号函数的第一项。
PATCHES = identity_edits((0x532D30, 0x238494), (0x533A38, 0x27B1C4))

# SystemA（16H88）BlueTool，内含 N56 的 BCM4345B0 Barbera 固件与启动脚本。
BLUETOOL_SHA256 = "0a51f90b476cff613e5ea8ce9be841b152241cab661eaf20aeb6d26912ebf918"
BLUETOOL_CDHASH = bytes.fromhex("e001b09ea59f73cc2804d1654059138ed571029a")


def patch_data(source):
    return macho_patch.edit(source, PATCHES, "bluetoothd")


def build_bluetoothd(ctx):
    directory = Path(ctx.wk("bluetooth"))
    source = directory / "bluetoothd.18H17"
    output = directory / "bluetoothd.native"
    directory.mkdir(parents=True, exist_ok=True)

    shutil.copy2(Path(ctx.mount_userland()) / "usr/sbin/bluetoothd", source)
    data = source.read_bytes()
    if len(data) != SOURCE_SIZE or hashlib.sha256(data).hexdigest() != SOURCE_SHA256:
        log.die("J96 bluetoothd 不是 18H17 N56 profile 支持的版本")

    patched = patch_data(data)
    if hashlib.sha256(patched).hexdigest() != PATCHED_SHA256:
        log.die("bluetoothd N56 平台补丁结果不匹配")
    output.write_bytes(patched)
    macho_patch.sign(output, macho_patch.PRESERVE, verify=True)
    return str(output)


class Bluetoothd(SourceOverlay):
    id = "rootfs.bluetoothd"
    feature = "bluetooth"
    note = "18H17 bluetoothd 的 N56 机型/芯片组分支，以及带 BCM4345B0 固件的 SystemA BlueTool"
    items = (
        SourceItem(
            source="patch:bluetoothd",
            dest="usr/sbin/bluetoothd",
            op="copy",
            depends_on_signing=True,
            mode=0o755,
            uid=0,
            gid=0,
        ),
        # 18H17 的 BlueTool 不含 N56 的 BCM4345B0 Barbera 固件，固件下载由它完成。
        SourceItem(
            source="device_s1:usr/sbin/BlueTool",
            dest="usr/sbin/BlueTool",
            op="copy",
            depends_on_signing=True,
            check={"sha256": BLUETOOL_SHA256},
            mode=0o755,
            uid=0,
            gid=0,
        ),
    )

    def patch(self, ctx, name, item):
        if name == "bluetoothd":
            return build_bluetoothd(ctx)
        return super().patch(ctx, name, item)
