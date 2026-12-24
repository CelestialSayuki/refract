"""J81 扬声器的 DSP 调音：以 macOS 自带的 Generic 配置为底改几处，给 MacAudio.driver 用。

Apple Silicon Mac 的内置扬声器不由 HAL 直接用：内核设备标 "is private"（J81 上由 kc.audio_controls 标），
/System/Library/Audio/Plug-Ins/HAL/MacAudio.driver 接管它，按 /System/Library/Audio/Tunings 里的数据库挑一份 DSP 配置，
音量、静音都是 DSP 图里的参数。没有对应机型的调音时用 GenericDSPDatabase.plist。直接拿来在 J81 上有四处不合适：

- 数据库：General 配置按 "hwch"（硬件声道数）分 1/2/4/6 声道四份，J81 上这个属性查不到（coreaudiod 日志
  "Property hwch not found"），一份都匹配不上，接着 "DSP configuration failed"，喇叭没有声音。留双声道那份，去掉 hwch 条件；
- DSP 图：Generic 把左右声道加成单声道再复制出去，J81 有两个喇叭，改成立体声直通；
- 均衡：Generic 整体 -12 dB（配合单声道相加）、120 Hz 高通。去掉相加后改 -3 dB；高通提到 200 Hz，macOS 下没有 iPadOS 的
  扬声器保护，少给小喇叭推低频；
- 初始音量：Generic 是 0 dB（满音量），改 -20 dB。

不带 Apple 的原文件：构建时从用户自己的 IPSW 里读出来改。原文件与预期不符就报错停下（换了 macOS 版本要重新核对）。
"""
import plistlib
import shutil
import struct
from pathlib import Path

TUNINGS = "System/Library/Audio/Tunings"
DATABASE = f"{TUNINGS}/GenericDSPDatabase.plist"
CONFIG = f"{TUNINGS}/Config/Generic.plist"
GRAPH = f"{TUNINGS}/Generic/DSP/Graphs/builtin_speaker_out.dspg"
STRIP = f"{TUNINGS}/Generic/DSP/Strips/builtin_speaker_out_2ch.austrip"
SPEAKER = "Built-in Speaker"

INITIAL_VOLUME = -20.0               # dB
EQ_GLOBAL_GAIN = (0, -12.0, -3.0)    # AUNBandEQ 参数号、原值、新值（dB）
EQ_BAND0_FREQ = (3000, 120.0, 200.0)  # 第 0 段是高通，Hz

# DSP 图里去掉的单声道相加：分开、相加、复制三个盒子和它们的连线，换成一条直通线
MONO_BOXES = ("box split split 1 2\n", "box Sum sum 2 1\n", "box ChannelCopier chancopy 1 1\n")
MONO_WIRES = ("wire NBandEQ split ([fs] [numChansIn])\n",
              "wire (split 0) (Sum 0) ([fs] 1)\n", "wire (split 1) (Sum 1) ([fs] 1)\n",
              "wire Sum ChannelCopier ([fs] 1)\n", "wire ChannelCopier out ([fs] [numChansOut])\n")
STEREO_WIRE = "wire NBandEQ out ([fs] [numChansOut])\n"


def database(data):
    data = plistlib.loads(data)
    speaker = data["Generic"][SPEAKER]
    general = [k for k in speaker if " - General - " in k]
    stereo = [k for k in general if "2Ch" in k]
    if len(stereo) != 1:
        raise ValueError(f"{DATABASE}：双声道 General 配置应有一份，实际 {stereo}")
    for key in general:
        if key != stereo[0]:
            del speaker[key]
    entry = speaker[stereo[0]]
    kept = [p for p in entry["DSPDeviceProperties"] if p["Selector"] != "hwch"]
    if len(kept) != len(entry["DSPDeviceProperties"]) - 1:
        raise ValueError(f"{DATABASE}：{stereo[0]} 里没有 hwch 条件")
    entry["DSPDeviceProperties"] = kept
    return plistlib.dumps(data)


def config(data):
    data = plistlib.loads(data)
    parameters = data["DSP Devices"][SPEAKER]["Parameters"]
    if "OutputVolumeInitial" not in parameters:
        raise ValueError(f"{CONFIG}：没有 OutputVolumeInitial")
    parameters["OutputVolumeInitial"] = INITIAL_VOLUME
    return plistlib.dumps(data)


def graph(data):
    text = data.decode()
    for line in MONO_BOXES + MONO_WIRES:
        if text.count(line) != 1:
            raise ValueError(f"{GRAPH}：应有一行 {line.strip()!r}")
        text = text.replace(line, STEREO_WIRE if line == MONO_WIRES[-1] else "")
    return text.encode()


def strip(data):
    """AUNBandEQ 的 aupreset：data = 大端 (scope, element, 参数个数) + 个数 ×(参数号 u32, 值 f32)。"""
    data = plistlib.loads(data)
    presets = [e["aupreset"] for s in data["strips"] for e in s["effects"] if e.get("displayname") == "NBandEQ"]
    if len(presets) != 1:
        raise ValueError(f"{STRIP}：NBandEQ 应有一个，实际 {len(presets)}")
    blob = bytearray(presets[0]["data"])
    wanted = {number: (old, new) for number, old, new in (EQ_GLOBAL_GAIN, EQ_BAND0_FREQ)}
    for i in range(struct.unpack_from(">I", blob, 8)[0]):
        number, value = struct.unpack_from(">If", blob, 12 + 8 * i)
        if number in wanted:
            old, new = wanted.pop(number)
            if value != old:
                raise ValueError(f"{STRIP}：参数 {number} 是 {value}，预期 {old}")
            struct.pack_into(">f", blob, 16 + 8 * i, new)
    if wanted:
        raise ValueError(f"{STRIP}：缺参数 {sorted(wanted)}")
    presets[0]["data"] = bytes(blob)
    return plistlib.dumps(data)


FILES = {DATABASE: database, CONFIG: config, GRAPH: graph, STRIP: strip}


def build(ctx):
    """返回覆盖层根目录。都是数据文件，不进信任缓存。"""
    root = Path(ctx.wk("macos-speaker-dsp")) / "root"
    shutil.rmtree(root, ignore_errors=True)
    mac = Path(ctx.mount_userland())
    for rel, change in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(change((mac / rel).read_bytes()))
    return root
