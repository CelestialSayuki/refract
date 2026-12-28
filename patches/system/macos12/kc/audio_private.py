"""iOS 音频驱动的附属通路设备对 macOS 隐藏（"is private"）。

AppleEmbeddedAudio 按设备树把每条 I2S 通路都建成 IOAudio2Device：Codec（CS42L81，耳机口/麦克风）、
Speaker（MAX98721 功放），以及 AppleSecondaryAudio 的 Voice（通话语音）、Bluetooth Voice（SoC 到蓝牙芯片的
SCO PCM 线）。iOS 上由 mediaserverd 的路由层只露出虚拟设备；macOS 的 coreaudiod 见一个列一个。
HAL 的 IOAudio2 驱动（HALS_IOA2Manager）读 IORegistry 的 "is private"，为真就不建这个设备。
personality 里的键会并进驱动实例的属性表，给 Voice / Bluetooth Voice 两条加上。
"""
from patches.lib.kernel.step import KernelStep

PERSONALITIES = (b"<key>AppleVoiceAudio</key><dict>", b"<key>AppleBluetoothVoice</key><dict>")
PRIVATE = b"<key>is private</key><true/>"


class AudioPrivate(KernelStep):
    id = "kc.audio_private"
    feature = "macos"
    note = "音频附属通路（Voice / Bluetooth Voice）在 macOS 设备列表里隐藏"

    def edit(self, ctx, ed):
        xml = ed.kernel.xml
        for key in PERSONALITIES:
            if xml.count(key) != 1:
                raise ValueError(f"{key.decode()} 结构变化")
            at = xml.index(key) + len(key)
            xml = xml[:at] + PRIVATE + xml[at:]
        ed.set_prelink_info(xml)
