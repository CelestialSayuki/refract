"""N66 的马达和扬声器：iPhone 8 Plus 的 VirtualAudio 里 N66（产品号 108）没有马达和路由，各表都换成同一代的 iPhone 6s（110）的。

- 路由构造器按产品号取调音名，原来写死成常数，改成把产品号带过去：N66、N71 各用自己的调音。
- 16 的声音和振动规则改从 MediaExperience/<机型> 读：以镜像里的 Default 为底，铃声设置和振动波形两张并入原机的，没有的话静音键、来电不振。
"""
from pathlib import Path
import plistlib
import shutil

from core.patch import Patch
from patches.lib.model import device_model
from patches.lib.userland import macho_patch
from patches.lib.userland.arm64e import rehash_macho
from patches.system.ios16.rootfs.common import native, put, system

PLUGIN = "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"
N66, N71 = 108, 110
TABLES = (                          # 跳转表：(文件偏移, 第一项的产品号, 每项字节数)
    (0x499250, 0, 1),               # 马达
    (0x498bf8, 6, 2),               # 路由处理
    (0x498f62, 6, 2),               # 路由数据库
    (0x49965a, 6, 1),               # 换能器
)
ROUTE_NAME = (
    (0xf7aa4, "ffa30039ff2f00b9", "f403002aff7f0529"),       # mov w20, w0 ; stp wzr, wzr, [sp, #0x28]
    (0xf7da8, "c10d8052", "e103142a"),                       # mov w1, w20
)
RULES = "System/Library/PrivateFrameworks/MediaExperience.framework"
NATIVE_RULES = "System/Library/Frameworks/MediaToolbox.framework"
MERGED = ("SystemSoundRingerSettings.plist", "SystemSoundVibrationPatterns.plist")


def plugin(data):
    data = macho_patch.edit(data, ROUTE_NAME, "VirtualAudio")
    for table, first, size in TABLES:
        to, at = (table + (product - first) * size for product in (N66, N71))
        data[to:to + size] = data[at:at + size]
    rehash_macho(data)
    return bytes(data)


class Actuator(Patch):
    id = "rootfs.actuator"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "马达、扬声器路由和振动规则"

    def build(self, ctx):
        output = Path(ctx.wk("actuator/VirtualAudio"))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(plugin((Path(ctx.mount_userland()) / PLUGIN).read_bytes()))
        return str(output)

    def signing_inputs(self, ctx):
        return {"paths": [self.build(ctx)]}

    def apply(self, ctx, art=None):
        model, root = device_model(ctx), Path(ctx.wk("layers/actuator"))
        put(ctx.ssh, self.build(ctx), f"{system(ctx)}/{PLUGIN}")
        rules = root / RULES / model
        shutil.rmtree(root, ignore_errors=True)
        rules.mkdir(parents=True)
        for path in sorted((Path(ctx.mount_userland()) / RULES / "Default").glob("*.plist")):
            table = plistlib.loads(path.read_bytes())
            if path.name in MERGED:
                table |= plistlib.loads((native(ctx) / NATIVE_RULES / model / path.name).read_bytes())
            (rules / path.name).write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
        ctx.ssh.deploy_layer(root)
        ctx.ssh.sync()
