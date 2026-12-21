"""目标 = 设备 × 系统。

  devices/<设备>.py   DEVICE        机型自身：硬件、原机系统（native）、原机分区、ramdisk
  systems/<系统>.py   SYSTEM        目标系统本身：版本、卷命名、越狱方式、Data 保护
  ports/<设备>.py     PORTS[<系统>]  这台设备装这个系统：donor 来源、补丁基底、默认功能

load("n56-ios16") 把三者合成运行时清单（ctx.t），补丁和各阶段照旧按键读取。
native() 是只含原机系统的清单，给原机启动、LLB 这类不涉及新系统的操作用。

当前设备：环境变量 REFRACT_DEVICE（命令行 --device 设置，子进程继承）；没给时，devices/ 下只有一台就是它，
多台就用上次 --device 选的（记在 state/device）。
设备的本地状态在 state/<设备>/；随刷机作废的（分区记录、IM4M、donor 快照、LLB 备份…）在 <ECID>/<标记>/ 下，见 core/generation.py。
"""
import importlib
import os
import shutil
import sys
from copy import deepcopy

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DERIVED_ROOT = "ipsw/cache/derived"
STATE_ROOT = os.path.join(REPO, "state")
DEVICE_ENV = "REFRACT_DEVICE"
LAST_DEVICE = os.path.join(STATE_ROOT, "device")

# 主机工具（checkm8 一代设备共用）
TOOLS = {
    "img4": "tools/img4lib/img4",
    "devicetree-parse": "tools/devicetree-parse/devicetree-parse",
    "devicetree-repack": "tools/devicetree-parse/devicetree-repack",
    "iBoot64Patcher": ["tools/SSHRD_Script/Darwin/iBoot64Patcher",
                       "tools/SSHRD_Script/Linux/iBoot64Patcher"],
    "KPlooshFinder": ["tools/SSHRD_Script/Darwin/KPlooshFinder", "tools/SSHRD_Script/Linux/KPlooshFinder"],
    "gaster": ["tools/SSHRD_Script/Darwin/gaster", "tools/bin/gaster",
               "tools/dualra1n/binaries/Darwin/gaster", "tools/SSHRD_Script/Linux/gaster",
               "tools/dualra1n/binaries/Linux/gaster"],
    "irecovery": ["tools/SSHRD_Script/Darwin/irecovery", "tools/SSHRD_Script/Linux/irecovery",
                  "tools/dualra1n/binaries/Linux/irecovery"],
    "iproxy": ["tools/SSHRD_Script/Darwin/iproxy", "tools/SSHRD_Script/Linux/iproxy",
               "tools/dualra1n/binaries/Linux/iproxy"],
    "sshpass": ["tools/SSHRD_Script/Darwin/sshpass", "tools/SSHRD_Script/Linux/sshpass"],
    "Kernel64Patcher": ["tools/dualra1n/binaries/Darwin/Kernel64Patcher",
                        "tools/dualra1n/binaries/Linux/Kernel64Patcher"],
    "kairos": ["tools/dualra1n/binaries/Darwin/kairos", "tools/dualra1n/binaries/Linux/kairos"],
}


def device(name):
    return deepcopy(importlib.import_module(f"devices.{name}").DEVICE)


def system(name):
    return deepcopy(importlib.import_module(f"systems.{name}").SYSTEM)


def ports(name):
    return deepcopy(importlib.import_module(f"ports.{name}").PORTS)


def devices():
    return sorted(fn[:-3] for fn in os.listdir(os.path.join(REPO, "devices"))
                  if fn.endswith(".py") and not fn.startswith("_"))


def use(name):
    """选定当前设备（写进环境变量，子进程跟着用）。"""
    if name not in devices():
        raise KeyError(f"没有设备 {name}（可选 {', '.join(devices())}）")
    os.environ[DEVICE_ENV] = name
    try:
        os.makedirs(STATE_ROOT, exist_ok=True)
        with open(LAST_DEVICE, "w") as f:
            f.write(name + "\n")
    except OSError:
        pass


def connected():
    """DFU / 恢复模式下 `irecovery -q` 报的 MODEL 对应的设备名；没连、读不到或不认识返回 None。
    正常开机或 ramdisk 里 irecovery 连不上，这时按上次选的设备。"""
    import re
    import subprocess
    tool = next((os.path.join(REPO, rel) for rel in TOOLS["irecovery"] if os.path.exists(os.path.join(REPO, rel))), None)
    if tool is None:
        return None
    try:
        out = subprocess.run([tool, "-q"], capture_output=True, text=True, timeout=4).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"^MODEL:\s*(\S+)", out, re.M)
    if not match:
        return None
    for name in devices():
        if device(name).get("model") == match.group(1).lower():
            return name
    return None


def present():
    """本机 USB 上有没有 iPhone / iPad（含 DFU、恢复、正常开机；不含别的 Apple 外设）。"""
    import plistlib
    import subprocess
    try:
        raw = subprocess.check_output(["/usr/sbin/ioreg", "-a", "-r", "-c", "IOUSBHostDevice", "-l", "-w0", "-d", "1"],
                                      stderr=subprocess.DEVNULL, timeout=3)
        devices_ = plistlib.loads(raw)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    pids = {0x1227, 0x1281, 0x1280, 0x1222}              # DFU、恢复
    names = ("iphone", "ipad", "mobile device", "dfu", "recovery")
    return any(d.get("idVendor") == 0x05AC and (d.get("idProduct") in pids or
               any(n in str(d.get("USB Product Name", "")).lower() for n in names)) for d in devices_)


def take_device_arg(argv):
    """从命令行取走 --device（或由 --target 的设备部分推出），在载入其余 core 模块之前调用。"""
    for i, arg in enumerate(argv):
        if arg == "--device" and i + 1 < len(argv):
            use(argv[i + 1])
            del argv[i:i + 2]
            return
        if arg.startswith("--device="):
            use(arg.split("=", 1)[1])
            del argv[i]
            return
    for i, arg in enumerate(argv[:-1]):
        if arg == "--target" and split(argv[i + 1])[0] in devices():
            use(split(argv[i + 1])[0])
            return


def current():
    name = os.environ.get(DEVICE_ENV)
    if name:
        return name
    known = devices()
    if len(known) == 1:
        return known[0]
    try:
        with open(LAST_DEVICE) as f:
            name = f.read().strip()
    except OSError:
        name = None
    if name in known:
        return name
    raise KeyError(f"有多台设备（{', '.join(known)}），不知道要操作哪一台。\n"
                   "  · 让设备进入 DFU 模式再运行，会按型号自动识别；\n"
                   f"  · 或用 --device 指定，例如 --device {known[0]}")


def require():
    """入口处确认能定下设备；定不下就打印原因退出，不抛堆栈。"""
    try:
        return current()
    except KeyError as exc:
        sys.exit(f"[ERROR] {exc.args[0]}")


def versions(device_name=None):
    """{"13": "n56-ios13", …}：设备能装的系统，键是主版本号。"""
    device_name = device_name or current()
    return {key.removeprefix("ios"): f"{device_name}-{key}" for key in ports(device_name)}


def names():
    return [name for dev in devices() for name in versions(dev).values()]


# 设备拆分前 state/ 直接放 N56 的文件
_LEGACY_STATE = {"n56": ("volumes.json", "volumes.json.lock", "IM4M.bin", "keybags.tar", "donors", "llb",
                         "ios16-ssh", "boot-diagnostics", "disk2.bin")}


def state_dir(device_name=None):
    device_name = device_name or current()
    path = os.path.join(STATE_ROOT, device_name)
    if not os.path.isdir(path):
        legacy = [n for n in _LEGACY_STATE.get(device_name, ()) if os.path.lexists(os.path.join(STATE_ROOT, n))]
        os.makedirs(path, exist_ok=True)
        for name in legacy:
            shutil.move(os.path.join(STATE_ROOT, name), os.path.join(path, name))
    return path


GENERATION_FILE = "generation.json"
# 跟着设备的一次刷机走的状态（刷机后全部作废）；其余（SSH 密钥、sshramdisk 等）留在设备目录
GENERATION_ITEMS = ("volumes.json", "volumes.json.lock", "IM4M.bin", "keybags.tar", "donors", "llb")


def current_generation(device_name=None):
    """当前这一代的 (ECID, 标记)；还没在 iBEC 里分过代时返回 None。见 core/generation.py。"""
    import json
    try:
        with open(os.path.join(state_dir(device_name), GENERATION_FILE)) as f:
            current = json.load(f).get("current")
    except (OSError, ValueError):
        return None
    return tuple(current) if current else None


def generation_dir(device_name=None):
    """这一代设备状态的目录：state/<设备>/<ECID>/<标记>；还没分代时就是 state/<设备>（旧的平铺布局）。"""
    base = state_dir(device_name)
    current = current_generation(device_name)
    if not current:
        return base
    path = os.path.join(base, *current)
    os.makedirs(path, exist_ok=True)
    return path


def split(name):
    device_name, _, system_name = name.rpartition("-")
    return device_name, system_name


def _base(dev, derived_root):
    """设备层的键；原机 iBSS/iBEC 换算成相对 derived_root 的路径。"""
    native = dev["native"]
    ramdisk = dev["ramdisk"]
    profile = {k: native[k] for k in ("build", "rootfs_entry", "ipsw") if k in native}
    rel = os.path.relpath(DERIVED_ROOT, derived_root)
    iboot = {key: os.path.normpath(os.path.join(rel, native[src]))
             for key, src in (("ibss_src", "ibss"), ("ibec_dec", "ibec"))}
    return {
        "device": {k: v for k, v in dev.items() if k not in ("native", "slices", "ramdisk", "donor_whitelist")},
        "native": dict(native),
        "slices": dict(dev["slices"]),
        "tools": deepcopy(TOOLS),
        "source_root": "donors",
        "root_part": None,
        "mounts": {"native": dev["slices"]["system"], "system_b": None, "data_b": None},
        # SSHRD 生成的镜像按设备放：state/<设备>/sshramdisk
        "ramdisk_dir": os.path.join(STATE_ROOT, dev["id"], "sshramdisk"),
        "ramdisk_version": ramdisk.get("version", "12.5.8"),
        "ramdisk_kernel_patch": ramdisk.get("kernel_patch"),
        "ramdisk_password": ramdisk["password"],
        "ramdisk_port": ramdisk["port"],
        "source_profiles": {native["profile"]: profile},
        "derived": iboot,
    }


def load(name):
    device_name, system_name = split(name)
    dev = device(device_name)
    table = ports(device_name)
    if system_name not in table:
        raise KeyError(f"{dev['name']} 没有 {system_name}（可选 {', '.join(table)}）")
    port = table[system_name]
    t = _base(dev, port.get("derived_root", DERIVED_ROOT))
    for key, value in {**system(system_name), **port}.items():
        if key in ("source_profiles", "derived"):
            t[key].update(value)
        else:
            t[key] = value
    t["name"] = name
    return t


def apply_settings(t, overrides):
    """系统记录里的开关覆盖（config["settings"]，slots set --setting 写入）合到目标清单上，覆盖 ports 的默认值。
    键只认补丁声明过的（core/patch.declared_settings），由写入方（slots set）校验；这里原样合并，
    另记一份 t["setting_overrides"] 供日志与指纹使用。返回合并后的覆盖表。"""
    overrides = dict(overrides or {})
    for key, value in overrides.items():
        t[key] = value
    t["setting_overrides"] = overrides
    return overrides


def native(device_name=None):
    device_name = device_name or current()
    dev = device(device_name)
    t = _base(dev, DERIVED_ROOT)
    t["name"] = f"{device_name}-native"
    t["version"] = "native"
    return t
