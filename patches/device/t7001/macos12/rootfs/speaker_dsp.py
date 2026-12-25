"""扬声器 DSP 调音：数字音量、立体声、高通、扬声器保护插件，见 impl/rootfs/speaker_dsp.py。"""
from core.patch import Patch


class SpeakerDsp(Patch):
    id = "rootfs.speaker_dsp"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    settings = {"speaker_protection": True}        # 同 impl/rootfs/speaker_dsp.py SETTING 与 enabled()
    note = "扬声器调音（MacAudio.driver 的 Generic 配置）：立体声直通、200 Hz 高通、初始音量 -20 dB；speaker_protection 开时接上扬声器保护插件（spp3，开环）；kc.audio_controls 靠它出声"

    checkpoint_version = "stereo-hp200-spp3-v1"      # 改了调音就换一个值，已装的系统上 patch-rootfs 才会重写

    def replaces(self, ctx):
        from patches.device.t7001.macos12.impl.rootfs.speaker_dsp import FILES
        return list(FILES)

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.speaker_dsp import PROTECTION_FILES, build, enabled
        root = build(ctx)
        ctx.installation.mount_system()
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        if not enabled(ctx):                    # 以前开过、这次关掉：原版里没有这两个文件
            ctx.ssh.sh("/bin/rm -f " + " ".join(f"/mnt6/{path}" for path in PROTECTION_FILES))
        ctx.ssh.sync()
