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

开关 speaker_protection（默认开）再在图的最后、音量和均衡之后接上 macOS 自带的扬声器保护插件（aufx spp3，Apple Silicon Mac 也用它）：
按振膜位移和音圈温度的模型限幅，参数用 iPadOS 15.8.8 里 J81 自己的那份（PARAMS，读出来核对 sha256，原样写进系统卷）。

- 只做开环：功放的电压、电流回采没有接进来（接的是静音），插件只按模型估算；
- 插件固定按 512 帧一块处理，前后各接一个重分块盒子，接法和 Apple Silicon Mac 的图相同；
- 失败时不直通：参数缺失、版本不对时插件自己固定衰减 20 dB；找不到插件或接线不对时整张图建不起来，喇叭没有声音；
- Generic 里所有走这张图的模式都带上参数。Diagnostic 模式原来走一张什么处理都没有的直通图，改成和 General 一样；
- 功放增益、-3 dB、200 Hz 高通都不因为有了它而放开。

不带 Apple 的原文件：构建时从用户自己的 IPSW 里读出来改。原文件与预期不符就报错停下（换了 macOS 版本要重新核对）。
"""
import copy
import hashlib
import plistlib
import shutil
import struct
from pathlib import Path

from core.patch import Patch

TUNINGS = "System/Library/Audio/Tunings"
DATABASE = f"{TUNINGS}/GenericDSPDatabase.plist"
CONFIG = f"{TUNINGS}/Config/Generic.plist"
GRAPH = f"{TUNINGS}/Generic/DSP/Graphs/builtin_speaker_out.dspg"
STRIP = f"{TUNINGS}/Generic/DSP/Strips/builtin_speaker_out_2ch.austrip"
SPEAKER = "Built-in Speaker"

SETTING = "speaker_protection"
IPAD_PARAMS = "Library/Audio/Tunings/J81/AU/j81-aufx-spp3-appl.plist"      # iPadOS 15.8.8（19H422）
PARAMS_FILE = "j81-aufx-spp3-appl.plist"                               # J82 目录里也用这个名字
PARAMS_SHA256 = "8660eea8393268b1b95e873d9c923f0e418c4ef1e573f432e17ea7912126821b"
PARAMS = f"{TUNINGS}/Generic/DSP/Strips/j81-aufx-spp3-appl.plist"
PROPERTIES = f"{TUNINGS}/Generic/DSP/Strips/builtin_speaker_out.propstrip"
PROTECTION_FILES = (PARAMS, PROPERTIES)
# 插件的属性号：参数文件、是否闭环
SPP3_PLIST, SPP3_CLOSED_LOOP = 64003, 64004

INITIAL_VOLUME = -20.0               # dB
EQ_GLOBAL_GAIN = (0, -12.0, -3.0)    # AUNBandEQ 参数号、原值、新值（dB）
EQ_BAND0_FREQ = (3000, 120.0, 200.0)  # 第 0 段是高通，Hz

# DSP 图里去掉的单声道相加：分开、相加、复制三个盒子和它们的连线，换成一条直通线
MONO_BOXES = ("box split split 1 2\n", "box Sum sum 2 1\n", "box ChannelCopier chancopy 1 1\n")
MONO_WIRES = ("wire NBandEQ split ([fs] [numChansIn])\n",
              "wire (split 0) (Sum 0) ([fs] 1)\n", "wire (split 1) (Sum 1) ([fs] 1)\n",
              "wire Sum ChannelCopier ([fs] 1)\n", "wire ChannelCopier out ([fs] [numChansOut])\n")
STEREO_WIRE = "wire NBandEQ out ([fs] [numChansOut])\n"
# 接上保护插件时换成这几行。插件必须有两路输入，图也不许留空：第 1 路（回采）接一个一直静音的增益盒子。
# 开环时插件不看这一路（离线试算里接静音和接音频结果相同）；mtel 是新加的图参数，MacAudio.driver 不认识，值一直是 1
PROTECTION_LINES = ("box PreSpp3Reblocker reblocker 1 1\n"
                    "box SpeakerProtect (aufx spp3) 2 1\n"
                    "box PostSpp3Reblocker reblocker 1 1\n"
                    "box SilentTelemetry dbgn 1 1\n"
                    "wire NBandEQ PreSpp3Reblocker ([fs] [numChansOut])\n"
                    "wire PreSpp3Reblocker (SpeakerProtect 0) ([fs] [numChansOut] 512)\n"
                    "wire PreSpp3Reblocker SilentTelemetry ([fs] [numChansOut] 512)\n"
                    "wire SilentTelemetry (SpeakerProtect 1) ([fs] [numChansOut] 512)\n"
                    "wire SpeakerProtect PostSpp3Reblocker ([fs] [numChansOut] 512)\n"
                    "wire PostSpp3Reblocker out ([fs] [numChansOut])\n")
PROTECTION_PARAMETERS = "\nparam mtel 1\nwireGraphParam mtel (SilentTelemetry 1)\n"


def database(data, protect=False):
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
    if protect:
        _protect_modes(speaker, entry)
    return plistlib.dumps(data)


def _protect_modes(speaker, general):
    """每个模式都走带保护的图，并带上插件的参数；不认识的图报错停下，不留没有保护的出口。"""
    raw = GRAPH.replace(".dspg", "_raw.dspg")
    for name, entry in speaker.items():
        if [i["Path"] for o in entry["Output"] for i in o["Hardware"]] == [_relative(raw)]:
            entry["Output"] = copy.deepcopy(general["Output"])
    for name, entry in speaker.items():
        for output in entry["Output"]:
            items = output["Hardware"]
            graphs = [i for i in items if i["Type"] == "DSPGraph"]
            if [i["Path"] for i in graphs] != [_relative(GRAPH)] or graphs[0]["Substitutions"].get("numChansOut") != "2":
                raise ValueError(f"{DATABASE}：{name} 用的 DSP 图不认识：{[i['Path'] for i in graphs]}")
            if not any(i["Path"] == _relative(PROPERTIES) for i in items):
                items.append({"Path": _relative(PROPERTIES), "Type": "PropertyStrip"})


def _relative(path):
    return path.removeprefix(f"{TUNINGS}/")


def config(data, protect=False):
    data = plistlib.loads(data)
    parameters = data["DSP Devices"][SPEAKER]["Parameters"]
    if "OutputVolumeInitial" not in parameters:
        raise ValueError(f"{CONFIG}：没有 OutputVolumeInitial")
    parameters["OutputVolumeInitial"] = INITIAL_VOLUME
    return plistlib.dumps(data)


def graph(data, protect=False):
    text = data.decode()
    for line in MONO_BOXES + MONO_WIRES:
        if text.count(line) != 1:
            raise ValueError(f"{GRAPH}：应有一行 {line.strip()!r}")
        text = text.replace(line, "" if line != MONO_WIRES[-1] else PROTECTION_LINES if protect else STEREO_WIRE)
    if protect:
        text += PROTECTION_PARAMETERS
    return text.encode()


def strip(data, protect=False):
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


def parameters(data, where=IPAD_PARAMS):
    """J81/J82 的插件参数：必须和核对过的那份一字不差，原样使用。"""
    actual = hashlib.sha256(data).hexdigest()
    if actual != PARAMS_SHA256:
        raise ValueError(f"{where}：sha256 是 {actual}，与 15.8.8（19H422）的不符")
    return data


def ipad_params(ctx):
    """原机 iPadOS 调音所在机型目录：J81 → J81，J82 → J82（文件都叫 j81-aufx-spp3-appl.plist）。"""
    model = (ctx.t.get("device") or {}).get("id", "j81").upper()
    return f"Library/Audio/Tunings/{model}/AU/{PARAMS_FILE}"


def properties():
    """图里 SpeakerProtect 盒子初始化前要设的属性：开环，参数文件的路径。"""
    return plistlib.dumps({"Boxes": [{"Name": "SpeakerProtect", "Properties": [
        {"Number": SPP3_CLOSED_LOOP, "UInt32": 0},
        {"Number": SPP3_PLIST, "Path": f"/{PARAMS}"}]}]})


def enabled(ctx):
    return bool(ctx.t.get(SETTING, True))


def build(ctx):
    """返回覆盖层根目录。都是数据文件，不进信任缓存。"""
    root = Path(ctx.wk("macos-speaker-dsp")) / "root"
    shutil.rmtree(root, ignore_errors=True)
    mac, protect = Path(ctx.mount_userland()), enabled(ctx)
    files = {rel: change((mac / rel).read_bytes(), protect) for rel, change in FILES.items()}
    if protect:
        ipad = Path(ctx.mount_rootfs(ctx.t["gpu_source"]))
        where = ipad_params(ctx)
        files[PARAMS] = parameters((ipad / where).read_bytes(), where)
        files[PROPERTIES] = properties()
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


class SpeakerDsp(Patch):
    id = "rootfs.speaker_dsp"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.userland",)
    settings = {"speaker_protection": True}
    note = "扬声器调音（MacAudio.driver 的 Generic 配置）：立体声直通、200 Hz 高通、初始音量 -20 dB；speaker_protection 开时接上扬声器保护插件（spp3，开环）；kc.audio_controls 靠它出声"

    checkpoint_version = "stereo-hp200-spp3-v1"      # 改了调音就换一个值，已装的系统上 patch-rootfs 才会重写

    def replaces(self, ctx):
        return list(FILES)

    def apply(self, ctx, art=None):
        root = build(ctx)
        ctx.installation.mount_system()
        ctx.ssh.deploy_layer(root)
        if not enabled(ctx):                    # 以前开过、这次关掉：原版里没有这两个文件
            ctx.ssh.sh("/bin/rm -f " + " ".join(f"/mnt6/{path}" for path in PROTECTION_FILES))
        ctx.ssh.sync()
