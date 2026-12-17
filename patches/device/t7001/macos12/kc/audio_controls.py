"""iOS 音频设备的 IOAudio2 控件改成 macOS 能用的样子。"""
from core.patch import Patch


class AudioControls(Patch):
    id = "kc.audio_controls"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "音频控件：喇叭硬件音量（功放增益）、耳机音量去 NaN/挪主元素"

    def apply(self, ctx, art):
        from patches.device.t7001.macos12.impl.kc.audio_controls import build
        return build(ctx, art)
