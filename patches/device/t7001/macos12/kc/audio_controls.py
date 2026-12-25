"""iOS 音频设备的 IOAudio2 控件改成 macOS 能用的样子。"""
import os

from core import log
from core.patch import Patch

SPEAKER_DSP = "rootfs.speaker_dsp"


def missing_tuning(ctx):
    """目标系统已经装好、却没跑过 rootfs.speaker_dsp：新内核配旧系统，喇叭没有声音。"""
    from core.flow import ROOTFS_DONE
    done = lambda name: os.path.exists(os.path.join(ctx.wk(".checkpoints"), name))
    # 重装时断点先清空、启动组件并行构建：没有 ROOTFS_DONE 就是正在装，调音随后会装上
    return bool((ctx.slot or {}).get("installed")) and done(ROOTFS_DONE) and not done(SPEAKER_DSP)


class AudioControls(Patch):
    id = "kc.audio_controls"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean", "dt.speaker_safety")     # 功放增益只在设备树里限制
    note = "音频控件：喇叭交给 MacAudio.driver 做数字音量、耳机音量去 NaN/挪主元素"

    @property
    def checkpoint_version(self):
        """源码摘要，音量代码改了就不同。"""
        from patches.device.t7001.macos12.impl.kc.audio_controls import source_digest
        return source_digest()

    def apply(self, ctx, art):
        from patches.device.t7001.macos12.impl.kc.audio_controls import build
        if missing_tuning(ctx):
            log.warn(f"设备上的系统还没有 {SPEAKER_DSP} 的调音文件：先跑一次 patch-rootfs，否则这个内核启动后喇叭没有声音")
        return build(ctx, art)
