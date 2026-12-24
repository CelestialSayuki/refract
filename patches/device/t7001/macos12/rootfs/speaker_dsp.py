"""扬声器 DSP 调音：数字音量、立体声、高通，见 impl/rootfs/speaker_dsp.py。"""
from core.patch import Patch


class SpeakerDsp(Patch):
    id = "rootfs.speaker_dsp"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    note = "扬声器调音（MacAudio.driver 的 Generic 配置）：立体声直通、200 Hz 高通、初始音量 -20 dB；kc.audio_controls 靠它出声"

    checkpoint_version = "stereo-hp200-v1"      # 改了调音就换一个值，已装的系统上 patch-rootfs 才会重写

    def replaces(self, ctx):
        from patches.device.t7001.macos12.impl.rootfs.speaker_dsp import FILES
        return list(FILES)

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.speaker_dsp import build
        root = build(ctx)
        ctx.installation.mount_system()
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        ctx.ssh.sync()
