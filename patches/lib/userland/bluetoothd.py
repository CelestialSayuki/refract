"""14 起的 bluetoothd 认本机：把两处现役机型的比较换成本机的 product-id，BlueTool 换原机的。

两处判定都把 20 字节 product-id 拆成两段比较：前 16 字节从表里 ldr q0，末 4 字节由紧邻的 mov/movk 拼出，
写进同一个栈槽，两段必须一起改。芯片组借 BCM_4350C2 的一项（BCM4345、BCM4324 在 14 起没有对应项），机型借哪一项由各芯片定。
原字节各版本相同，只有偏移不同。固件由 BlueTool 下载，14 起自带的不含旧芯片的固件，换成本机 16H88 的。
"""
from pathlib import Path
import shutil
import struct

from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch

# (前 16 字节, 尾巴的两条指令)
CHIPSET = "94005630427bf66340961950594dfdca", "68549e52a885a272"
N66 = "f2281db3d48d320762314a16f0b2d337", "a81a8e52888bb572"
J97 = "8f079bbe2ababe5158d76f2a4cd199e0", "686b8e522870a572"
CHIPSET_SITES = {"ios14": (0x532d30, 0x238494), "ios15": (0x5d4450, 0x26a000), "ios16": (0x679eb0, 0x29ad18)}     # 文件偏移：前 16 字节、尾巴


def identity_edits(site, before, product):
    product = bytes.fromhex(product)
    low, high = struct.unpack("<HH", product[16:20])
    tail = struct.pack("<II", 0x52800008 | low << 5, 0x72a00008 | high << 5)      # mov w8,#低16 ; movk w8,#高16,lsl#16
    return (site[0], bytes.fromhex(before[0]), product[:16]), (site[1], bytes.fromhex(before[1]), tail)


class Bluetooth(SourceOverlay):
    """各芯片继承它，写 id、versions、借用的机型和其余改动。"""
    feature = "bluetooth"
    note = "bluetoothd 的本机机型与本机 BlueTool"
    model = None                # 借用的机型（上面的常量）
    model_sites = {}            # {版本: (前 16 字节, 尾巴) 的文件偏移}
    edits = {}                  # {版本: 其余改动 (文件偏移, 原字节, 新字节)}
    items = tuple(SourceItem(source=f"patch:{name}", dest=f"usr/sbin/{name}", op="copy", depends_on_signing=True,
                             mode=0o755, uid=0, gid=0) for name in ("bluetoothd", "BlueTool"))

    def patch(self, ctx, name, item):
        version, output = ctx.t["version"], Path(ctx.wk("bluetooth")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        if name == "BlueTool":
            shutil.copyfile(Path(ctx.donor_dir or ctx.mount_rootfs(ctx.native)) / item.dest, output)
            if version == "ios14":
                return str(output)
            # 16H88 的签名只有 XML entitlements、没有 DER，15 起的 AMFI 拒绝执行；重签会补出 DER
        else:
            product = ctx.t["device"]["product_id"]
            output.write_bytes(macho_patch.edit(
                (Path(ctx.mount_userland()) / item.dest).read_bytes(),
                (*identity_edits(CHIPSET_SITES[version], CHIPSET, product),
                 *identity_edits(self.model_sites[version], self.model, product), *self.edits.get(version, ())), name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)
