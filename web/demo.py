"""演示数据（gui.py --demo）：记录放临时目录，阶段换成打印一段假日志的脚本。改界面、截图时用。

环境变量 REFRACT_DEMO_DEVICE=none 演示没连设备，=other 演示不支持的机型。
"""
import os
import sys
import tempfile
import time

USB = ["demo"]
ALL = ["init", "ramdisk", "extract-im4m", "volumes", "rootfs", "patch-rootfs", "build", "boot"]


def install():
    os.environ["REFRACT_DEVICE"] = "n56"
    os.environ["REFRACT_SLOTS_STATE"] = os.path.join(tempfile.mkdtemp(prefix="refract-demo-"), "volumes.json")
    from core import device_identity, slots
    from web import commands, devices, privilege
    device_identity.usb_connection = lambda: USB
    if os.environ.get("REFRACT_DEMO_DEVICE") == "none":
        devices.current = lambda: {"device": None, "name": ""}
    elif os.environ.get("REFRACT_DEMO_DEVICE") == "other":
        devices.current = lambda: {"device": None, "name": "", "unsupported": "iPhone 7 (D10)"}
    else:
        devices.current = lambda: {"device": "n56", "name": "iPhone 6 Plus (N56)", "demo": True}
    commands.CLI = [sys.executable, "-m", "web.demo"]
    privilege.os.geteuid = lambda: 0

    _firmware()

    state = {**slots.default_state(), "device_id": "DEMO"}
    volumes = {"1": {"kind": "System", "name": "System", "build": "16H88", "version": "12"},
               "2": {"kind": "Data", "name": "Data"}, "3": {"kind": "Baseband", "name": "Baseband"}}
    for version, sys_slice, build in (("15", 4, "19H422"), ("16", 6, "20H392")):
        state, sid = slots.new_system(state, version, sys_slice, sys_slice + 1, slots.default_config(version))
        if version == "15":
            state = slots.record_boot(slots.record_installed(state, sid), sid, "demo")
            names = state["systems"][sid]["names"]
            volumes[str(sys_slice)] = {"kind": "System", "name": names["system"], "build": build, "version": version}
            volumes[str(sys_slice + 1)] = {"kind": "Data", "name": names["data"], "marker": sid, "encrypted": True}
    volumes["8"] = {"kind": "System", "name": "System14", "build": "18H17", "version": "14"}
    volumes["9"] = {"kind": "Data", "name": "Data14"}
    state = {**slots.record_identification(state, volumes, USB), "space": {"total": 63.9e9, "free": 21.4e9}}
    slots.save_state(os.environ["REFRACT_SLOTS_STATE"], state)


def _sparse(path, size):
    with open(path, "wb") as stream:
        stream.truncate(size)           # 稀疏文件，不占空间


def _firmware():
    """固件页用临时目录里的空壳文件，删除和下载都碰不到真的 ipsw/。"""
    from ports.ipsw_sources import SOURCES
    from web import firmware
    from web import cache
    cache.ROOT = tempfile.mkdtemp(prefix="refract-demo-files-")
    firmware.IPSW = os.path.join(cache.ROOT, "ipsw")
    for rel, size in (("ipsw/cache/derived/firmware/j96-19H422/kernel.raw", 1_900_000_000), ("ipsw/cache/cydia/strap.tar.lzma", 15_000_000),
                      ("ipsw/cache/old-notes.tar.gz", 240_000_000), ("build/systems/15/boot_KC.img4", 280_000_000),
                      ("build/systems/14/boot_KC.img4", 260_000_000), ("state/n56/DEMO/0/keybags.tar", 72_000_000),
                      ("state/n56/sshramdisk/ramdisk.img4", 139_000_000), ("state/serial/1.log", 42_000_000), ("state/serial/2.log", 1_000_000)):
        os.makedirs(os.path.dirname(os.path.join(cache.ROOT, rel)), exist_ok=True)
        _sparse(os.path.join(cache.ROOT, rel), size)
    with open(os.path.join(cache.ROOT, "state/n56/DEMO/0/volumes.json"), "w") as f:
        f.write('{"systems": {"15": {}}}')
    firmware.COMMAND = [sys.executable, "-m", "web.demo", "firmware"]
    have = [n for n in SOURCES if "_12.5.8_" in n or "_13.7_" in n or "_15.8.8_" in n]
    for name in have:
        _sparse(os.path.join(firmware.IPSW, name), SOURCES[name]["size"])
    partial = next(n for n in SOURCES if "_14.8_" in n)
    _sparse(os.path.join(firmware.IPSW, partial + ".part"), SOURCES[partial]["size"] // 3)
    _sparse(os.path.join(firmware.IPSW, "UniversalMac_13.6_22G120_Restore.ipsw"), 12_000_000_000)
    _sparse(os.path.join(firmware.IPSW, "cache", "038-87004-062.dmg"), 2_789_657_274)


def fake_firmware(args):
    from ports.ipsw_sources import SOURCES
    kind, path = args
    total = SOURCES[os.path.basename(path)]["size"]
    part = path + ".part"
    start = os.path.getsize(part) * 100 // total if kind == "get" and os.path.exists(part) else 0
    for pct in range(start, 101, 2):
        if kind == "get":
            _sparse(part, total * min(pct, 99) // 100)          # 暂停后有半截文件可续
        print(f"[%] {total * pct // 100 >> 20}/{total >> 20} MiB|{kind}", flush=True)
        time.sleep(0.2)
    if kind == "get":
        _sparse(path, total)
        os.remove(part)


def fake_stage(args):
    """按真实阶段的输出格式打印；名字里带 fail 的 REFRACT_DEMO_FAIL 指定在哪个阶段失败。"""
    def say(text, wait=0.25):
        print(text, flush=True)
        time.sleep(wait)
    stages = ALL if args[0] == "all" else [args[0]]
    for n, stage in enumerate(stages, 1):
        if len(stages) > 1:
            say(f"[>] {stage}")
        say(f"[*] {stage}：准备")
        for pct in range(0, 101, 5):
            say(f"[%] {pct * 47}/4700 MiB 31.4 MiB/s|写入 {stage}", 0.08)
            if pct == 60:
                say("[!] 有 2 个文件的时间戳早于固件，已保留")
        if os.environ.get("REFRACT_DEMO_FAIL") == stage:
            say("[ERROR] 设备不在 ramdisk：等了 30 秒没有等到 SSH。请重新进 DFU，再跑一次「进 ramdisk」。")
            sys.exit(1)
        say(f"[{n}/{len(stages)}] {stage} 完成")


if __name__ == "__main__":
    if sys.argv[1:2] == ["firmware"]:
        fake_firmware(sys.argv[2:])
    else:
        fake_stage(sys.argv[1:] or ["init"])
