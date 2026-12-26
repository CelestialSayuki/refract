"""扬声器和振动使用同一款功放。两项都选中时只链接一次。"""
from core import log
from core.patch import Patch


class _Sound(Patch):
    layer = "kc"
    donor = "n66"
    requires = ("kc.layout", "kc.panic_log")
    after = ("kc.n66_system_volume", "kc.n66_baseband")
    last = True

    def apply(self, ctx, art):
        from ..impl.kc import audio
        if self.id == "kc.n66_vibration" and any(p.id == "kc.n66_audio" for p in ctx.patch_plan["kc"]):
            return art
        log.log("正在链接并校验音频及振动驱动，可能几分钟没有新输出，请耐心等待…")
        try:
            return audio.install(ctx, art)
        except (ValueError, KeyError) as exc:
            log.die(f"N66 音频及振动驱动构建失败：{exc}")


class Audio(_Sound):
    id = "kc.n66_audio"
    feature = "audio"
    note = "N66 CS42L71 编解码器与 CS35L19 扬声器"


class Vibration(_Sound):
    id = "kc.n66_vibration"
    feature = "vibration"
    after = (*_Sound.after, "kc.n66_audio")
    note = "N66 CS35L19 触觉反馈马达"
