"""iOS 音频设备的 IOAudio2 控件改成 macOS 能用的样子。

- Speaker（MAX98721 功放）：标 "is private"，跟 Apple Silicon Mac 一样由 MacAudio.driver 接管，音量在数字信号上做
  （-63.5..0 dB）；功放增益由设备树定（dt.speaker_safety）。配套调音见 rootfs.speaker_dsp。
- Speaker 的输入流（功放 I/V 回采）不发给 HAL；设备名换成 Mac 叫法。
- Codec（CS42L81 耳机口）：删掉 range 全 0 的空音量（HAL 算出 NaN），耳机音量/静音挪到主元素并收窄范围；
  机身麦克风输入音量范围收窄到 0..+32 dB；没插耳机时不发输出流（耳机设备从输出列表消失，插上再出现），即 Mac 的耳机自动切换。
逻辑见 audio_controls.c，跳板见 audio_controls.S。地址是 iPadOS 15.8.8 19H422 J81 内核未滑动的 VA，
构建时逐字核对原指令。
"""
import os
import hashlib
import struct
from pathlib import Path

from core import log
from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel

HERE = Path(__file__).parent
NOP = 0xd503201f
# (挂钩点, 原指令)：都在跳板里重放这一条再跳回下一条
SITES = {
    # AppleEmbeddedAudioDevice publishControls：ldr x8, [x19]（随后 setProperty("controls", x20)）
    "spk_publish": (0xfffffff005cd0ab8, 0xf9400268),
    # AppleEmbeddedAudioDevice init 末尾：设完 device UID / device name 之后的 ldr x8, [x19]
    "spk_init": (0xfffffff005ccf638, 0xf9400268),
    # IOAudio2Device 发布流：setProperty("output streams") 后的 ldr x8, [x19]（随后 setProperty("input streams")）
    "streams_a": (0xfffffff005cb1828, 0xf9400268),
    # IOAudio2Device 流重发布：setProperty("input streams", x20) 前的 ldr x8, [x21]
    "streams_b": (0xfffffff005cb56d8, 0xf94002a8),
    # AppleEmbeddedAudioDevice::setControlValue 入口（IOAudio2Device vtable +0x5a0）：sub sp, sp, #0x70
    "spk_set": (0xfffffff005cd3c74, 0xd101c3ff),
    # IOAudio2Device 插拔处理（0x...cd29c4）：改完 jack 控件值、通知 HAL 前的 ldr x8, [x19]
    "jack": (0xfffffff005cd2bf4, 0xf9400268),
    # IOHIDEventService::start：getDeviceUsagePairs 返回后、setProperty("DeviceUsagePairs") 前的 mov x2, x0（音量键）
    "hid_pairs": (0xfffffff005bcd884, 0xaa0003e2),
}
# CS42L81 输入音量（368）的范围：机身数字麦克风那支是 -96..+32 dB（起始整数 0、1 dB 一档、128 档），HAL 按 dB 线性给滑块，
# 0 dB 在 75% 处且数字麦克风 0 dB 几乎没声，75% 以下全哑。改成 0..+32 dB（起始整数 96、32 档），驱动整数语义不变。
# 起始整数原是两支共用的 mov w0, #0；改成 and w0, w8, #0x60：数字麦克风支 w8 = 120 → 96，模拟支（耳机麦克风）w8 = 0 → 0。
WORDS = {
    0xfffffff005dc400c: (0xd2dff401, 0xd2800001),   # mov x1, #-96<<32       -> mov x1, #0（起始 0 dB）
    0xfffffff005dc4010: (0xf2ffffe1, NOP),          # movk x1, #0xffff, lsl 48 -> nop
    0xfffffff005dc4018: (0x52801002, 0x52800402),   # mov w2, #0x80           -> mov w2, #0x20（32 档）
    0xfffffff005dc4024: (0x52800000, 0x121b0500),   # mov w0, #0              -> and w0, w8, #0x60（起始整数）
}
# IOAudio2Device::requestConfigChange(this, type, arg, a, b)：发 'conf' 通知给 HAL
SYMBOLS = {"REQUEST_CONFIG_CHANGE": 0xfffffff005ca93fc,
           "SET_CONTROL_VALUES": 0xfffffff005cd3d8c, "PUBLISH_CONTROLS": 0xfffffff005cd0a08}


def source_digest():
    digest = hashlib.sha256()
    for name in ("audio_controls.py", "audio_controls.c", "audio_controls.S"):
        digest.update((HERE / name).read_bytes())
    return digest.hexdigest()[:16]


def build(ctx, art):
    kernel = Kernel(art)
    for name, (site, word) in SITES.items():
        if struct.unpack_from("<I", kernel.data, kernel.offset(site, 4))[0] != word:
            raise ValueError(f"{name} @ {site:#x} 原指令不符")
    symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
    symbols.update(SYMBOLS)
    work = Path(ctx.wk("audio_controls"))
    objs = kcc.compile_sources([HERE / "audio_controls.c", HERE / "audio_controls.S"], work)
    code, data_size, _ = kcc.link(objs, 0xfffffff000000000, 0, symbols)
    if data_size:
        raise ValueError("音频控件代码不应有可写状态")
    base = allocate_prelink(kernel, len(code))
    code, _, labels = kcc.link(objs, base, 0, symbols)
    code = bytearray(code)
    labels = {k.lstrip("_"): v for k, v in labels.items()}

    def put(label, word):
        at = labels[label] - base
        if struct.unpack_from("<I", code, at)[0] != NOP:
            raise ValueError(f"占位 {label} 不是 NOP")
        struct.pack_into("<I", code, at, word)

    data = bytearray(kernel.data)
    for name, (site, word) in SITES.items():
        put(f"hk_{name}_orig", word)
        put(f"hk_{name}_back", isa.b(labels[f"hk_{name}_back"], site + 4))
        struct.pack_into("<I", data, kernel.offset(site, 4), isa.b(site, labels[f"hk_{name}"]))
    for site, (old, new) in WORDS.items():
        at = kernel.offset(site, 4)
        if struct.unpack_from("<I", data, at)[0] != old:
            raise ValueError(f"{site:#x} 原指令不符")
        struct.pack_into("<I", data, at, new)
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    out = ctx.wk("kc.audio-controls.raw")
    with open(out, "wb") as f:
        f.write(data)
    return out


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
        return source_digest()

    def apply(self, ctx, art):
        if missing_tuning(ctx):
            log.warn(f"设备上的系统还没有 {SPEAKER_DSP} 的调音文件：先跑一次 patch-rootfs，否则这个内核启动后喇叭没有声音")
        return build(ctx, art)
