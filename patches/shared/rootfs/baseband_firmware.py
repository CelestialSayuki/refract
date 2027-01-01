"""基带固件与本机票据（bbticket.der、个性化的 sbl1.mbn），整目录取自本机：放到系统查找固件的两处。

14 起 ABM 从 Preboot 的个性化目录（/private/preboot/<启动清单哈希>/usr/local/standalone/…）读固件，stat 不到就报
"Baseband Firmware Path Not Found"，不发任何 USB 动作就把基带判为 Dead，所以再放一份进去。要排在 finish 之后：
finish 会把 usr/standalone/firmware 整个复制进 Preboot，那份基带固件没人读，删掉省约 50 MB（16 GB 机型的容器放不下多余的）。
"""
import hashlib
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import hw


class BasebandFirmware(SourceOverlay):
    id = "rootfs.baseband_firmware"
    versions = ("ios13", "ios14", "ios15", "ios16", "ios17")
    role = "finalize"
    feature = "baseband"
    after = ("rootfs.finish",)
    note = "本机基带固件与票据"
    preboot = True              # 13 只读系统卷上的，见 system/ios13

    def items_for(self, ctx):
        name = hw(ctx)["baseband"]
        source = "usr/local/standalone/firmware/Baseband/" + name
        return tuple(SourceItem(source="device_s1:" + source, dest=dest, op="copy", depends_on_signing=False)
                     for dest in (source, "usr/standalone/firmware/Baseband/" + name))

    def apply(self, ctx, art=None):
        ctx.installation.mount_system()     # finish 已把卷全卸了；只挂 System 的话，固件会写到 Preboot 卷底下，开机后看不到
        super().apply(ctx, art)
        ssh, firmware = ctx.ssh, self.items_for(ctx)[0].dest
        ssh.sh(f'test -s "{self.mount}/{firmware}/bbticket.der" && test -s "{self.mount}/{firmware}/sbl1.mbn"')
        for item in self.items_for(ctx):
            ssh.sh(f'/usr/sbin/chown -R 0:0 "{self.mount}/{item.dest}"')
        if self.preboot:
            preboot = f"{self.mount}/private/preboot/{hashlib.sha1(Path(ctx.im4m()).read_bytes()).hexdigest().upper()}"
            ssh.sh(f'rm -rf "{preboot}/usr/standalone/firmware/Baseband"')
            ssh.sh(f'mkdir -p "{preboot}/{firmware}" && cp -a "{self.mount}/{firmware}/." "{preboot}/{firmware}/" && '
                   f'/usr/sbin/chown -R 0:0 "{preboot}/usr/local"')
        ssh.sync()
