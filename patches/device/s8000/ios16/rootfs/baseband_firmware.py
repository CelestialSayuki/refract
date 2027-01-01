"""N66 的基带固件 Mav13：通用部分取自原机 IPSW 的更新包，本机签过名的两个（票据、sbl1）取自原机 Preboot，要成对来自同一次刷机。
放到哪几处见 shared/rootfs/baseband_firmware.py。

运营商配置：iPhone 8 Plus 的镜像里只有自己机型的 overrides，N66 的从原机补进同名的包。Default.bundle 不能补：和 16 的混在一起，
CommCenter 整个包都不加载。
"""
from pathlib import Path
import shutil
import zipfile

from core import donors
from core.overlay import SourceItem
from patches.lib.model import device_model, hw
from patches.shared.rootfs import baseband_firmware
from patches.system.ios16.rootfs.common import native

PLACES = ("usr/local/standalone/firmware/Baseband/", "usr/standalone/firmware/Baseband/")
PERSONALIZED = ("bbticket.der", "sbl1.mbn")
CARRIERS = "System/Library/Carrier Bundles/iPhone"


class BasebandFirmware(baseband_firmware.BasebandFirmware):
    id = "rootfs.baseband_firmware"
    note = "原机基带固件、本机票据和运营商配置"

    def items_for(self, ctx):
        name = hw(ctx)["baseband"]
        return tuple(SourceItem(source="derive:firmware", dest=dest + name, op="copy", depends_on_signing=False, mode=0o755, uid=0, gid=0)
                     for dest in PLACES)

    def derive(self, ctx, name, item):
        name, output = hw(ctx)["baseband"], Path(ctx.wk("baseband"))
        if not hasattr(self, "_firmware"):
            shutil.rmtree(output, ignore_errors=True)
            with zipfile.ZipFile(native(ctx) / f"usr/standalone/update/{name}.Release.bbfw") as archive:
                archive.extractall(output)
            for file in PERSONALIZED:
                data = next(filter(None, (donors._read_preboot(ctx.ssh, ctx.t["slices"]["preboot"], f"{place}{name}/{file}") for place in PLACES)), None)
                if not data:
                    raise ValueError(f"原机 Preboot 里没有本机的基带文件 {file}")
                (output / file).write_bytes(data)
            self._firmware = str(output)
        return self._firmware

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        ctx.ssh.deploy_layer(self.carriers(ctx))
        ctx.ssh.sync()

    def carriers(self, ctx):
        stock, target, model = native(ctx), Path(ctx.mount_userland()), device_model(ctx)
        found = [p.relative_to(stock) for p in (stock / CARRIERS).rglob(f"overrides_{model}*") if (target / p.parent.relative_to(stock)).is_dir()]
        root = Path(ctx.wk("layers/carriers"))
        shutil.rmtree(root, ignore_errors=True)
        for path in found:
            if "Default.bundle" not in path.parts:
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(stock / path, root / path)
        return root
