"""让 19H422 bluetoothd 把 N56 归入现役芯片组与机型分支，并不再把 WCM 的 MWS 配置下发给 BCM4345。"""
import shutil
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.device.t7000.impl.rootfs.bluetoothd import N56_DEVICE_TYPE, RETURN_HANDLED, device_type, identity_edits
from patches.lib.userland import macho_patch

# MWS：开机时 WirelessRadioManagerd 把 LTE 共存参数推给 bluetoothd，借用的 4350C2 分支会发
# HCI 0x0c70 Set MWS Signaling / 0x0c6e Set MWS Channel Parameters，之后 BCM4345 不再上报
# LE 广播和 inquiry 结果（重启 bluetoothd 不会再收到推送，所以重启后能扫到）。12 的 BCM_4345
# 分支从不发 MWS。WCM 分发器尾调用这四个处理函数，入口直接返回 1（已处理）。WCI2 两个处理函数
# 发的是芯片会拒绝（status 701）的 VSC，保持原样。
MWS = (
    (0x5468BC, bytes.fromhex("ff0301d1f65701a9")),  # MWS Channel Parameters
    (0x546A38, bytes.fromhex("ffc302d1f85f07a9")),  # MWS External Frame Config
    (0x546CBC, bytes.fromhex("ff0301d1f44f02a9")),  # MWS Signaling
    (0x547598, bytes.fromhex("ff4302d1f85f05a9")),  # MWS Scan Freq Table
)


def patch_data(source, product=N56_DEVICE_TYPE):
    # 芯片组 0x100269ed0（19H422 枚举 1）、机型 0x1002ba3dc
    return macho_patch.edit(source, identity_edits((0x5D4450, 0x26A000), (0x5D52EC, 0x2BA408), product)
                            + tuple((offset, before, RETURN_HANDLED) for offset, before in MWS), "bluetoothd")


def build_bluetoothd(ctx):
    directory = Path(ctx.wk("bluetooth"))
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "bluetoothd.native"
    source = Path(ctx.mount_userland()) / "usr/sbin/bluetoothd"
    output.write_bytes(patch_data(source.read_bytes(), device_type(ctx)))
    macho_patch.sign(output, macho_patch.PRESERVE)
    return str(output)


def build_bluetool(ctx):
    """N56 原生 16H88 BlueTool（带 BCM4345B0 Barbera 固件）原样重签。

    16H88 签名只有 XML entitlements（slot 5），没有 DER（slot 7）；19H422 的 AMFI 遇到
    "有 XML 无 DER" 直接拒绝 exec，cdhash 进 TC 也没用。宿主 codesign 保留元数据重签会补出 DER。
    """
    directory = Path(ctx.wk("bluetooth"))
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "BlueTool"
    root = getattr(ctx, "donor_dir", None) or ctx.mount_rootfs(ctx.native)
    shutil.copyfile(Path(root) / "usr/sbin/BlueTool", output)
    macho_patch.sign(output, macho_patch.PRESERVE)
    return str(output)


class Bluetoothd(SourceOverlay):
    id = "rootfs.bluetoothd"
    feature = "bluetooth"
    checkpoint_version = "enum1-no-mws-v1"
    note = "19H422 4350C2 id=1 初始化，与 14 相同的 4 处同槽位改写；WCM 的 MWS 配置不下发给 BCM4345"
    items = (
        SourceItem(source="patch:bluetoothd", dest="usr/sbin/bluetoothd", op="copy",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
        # The N66 A9 tool and its 19H422 firmware are not valid substitutes: the native
        # 16H88 tool carries the BCM4345B0 Barbera firmware. Its original signature has
        # XML but no DER entitlements, which the 19H422 kernel's AMFI rejects at exec,
        # so build_bluetool() re-signs the verified source (same code bytes) and the new
        # cdhash goes into the TrustCache through the normal SourceOverlay signing input.
        SourceItem(source="patch:bluetool", dest="usr/sbin/BlueTool", op="copy",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        if name == "bluetoothd":
            return build_bluetoothd(ctx)
        if name == "bluetool":
            return build_bluetool(ctx)
        return super().patch(ctx, name, item)
