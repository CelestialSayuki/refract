"""16 的 CommCenter 对 Mav10（N56/N61）的兼容：carrier-bundle 文件事务失败 → 基带软复位循环。

iOS 16 的 CommCenter 在 carrier bundle 推送里发 PLMN 列表 / CRC 校验 / WiFi 网络信息等
新 QMI 命令，Mav10 12.5.8 固件回 QMI_ERR_INVALID_QMI_CMD (0x47)，文件事务汇总成
kTransactionFailed → kBasebandWillBeReset → SoftReset，每 ~15 秒一次，基带到不了注册
（N61 实测，sim-fix6.log）。

- libCommCenterMCommandDrivers 侧的错误码读在 telephony.py 的 EDITS（.31 缓存）。
- 这里改 CommCenter 本体：
  1) PLMN 列表辅助函数把响应错误码强制为 0（0x100fdc260 / 0x100fdc31c）；
  2) 文件事务结果汇总把结果码强制成 0、成功标志置 1（0x100c818e4 / 0x100c818ec）。

改完重签（保留 entitlements），cdhash 写 commcenter.cdhashes 进 TrustCache。
"""
from core.patch import Patch
from patches.lib.userland import macho_patch
from patches.system.ios16.impl.rootfs.common import put, sign, source, system

COMMCENTER = "System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter"

# (文件偏移, 原指令, 新指令)：__TEXT 的 vmaddr 是 0x100000000，文件偏移 = 地址 - 0x100000000
EDITS = (
    (0xFDC260, bytes.fromhex("e80640b9"), bytes.fromhex("08008052")),   # ldr w8,[x23,#4] → mov w8,#0
    (0xFDC31C, bytes.fromhex("96040036"), bytes.fromhex("1f2003d5")),   # tbz w22,#0 → nop
    (0xC818E4, bytes.fromhex("f30317aa"), bytes.fromhex("f3031faa")),   # mov x19,x23 → mov x19,xzr（事务结果 = 0）
    (0xC818EC, bytes.fromhex("e8179f1a"), bytes.fromhex("28008052")),   # cset w8,eq → mov w8,#1（成功标志）
)


def patch_data(source):
    return macho_patch.edit(source, EDITS, "CommCenter")


def build(src):
    path = src.out / "CommCenter"
    path.write_bytes(patch_data((src.os_root() / COMMCENTER).read_bytes()))
    cdhash = sign(path)
    (src.out / "commcenter.cdhashes").write_text(cdhash + "\n")
    return cdhash


def deploy(rd, mnt, src):
    put(rd, src.out / "CommCenter", f"{mnt}/{COMMCENTER}")


class CommCenter(Patch):
    id = "rootfs.commcenter"
    layer = "rootfs"
    role = "overlay"
    feature = "baseband"
    requires = ("rootfs.base_stream",)
    note = "CommCenter 文件事务/PLMN 错误码强制为 0（Mav10 carrier-bundle 软复位循环）"
    checkpoint_version = "mav10-carrier-bundle-v1"

    def apply(self, ctx, art=None):
        src = source(ctx)
        ctx.patch_reports[self.id] = build(src)
        deploy(ctx.ssh, system(ctx), src)
