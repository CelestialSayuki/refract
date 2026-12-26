"""现在操作哪台设备：跟着 USB 上连的走，换了就在进程内切换。"""
import os
import sys
import threading

from core import target
from web.paths import REPO
from web.runner import RUNNER

pinned = False              # 启动时给了 --device：不随连接的设备变
_unsupported = None         # 连着的是不支持的机型：拔掉或换一台之前不沿用上次的设备
_seen = None                # 最近认出型号的设备：正常开机或 ramdisk 里 irecovery 认不出，靠它沿用
_switch_lock = threading.Lock()


def init(argv):
    """取走 --device；没给就看连的是哪台，否则沿用上次选的。定不下来时报清楚原因退出。"""
    global pinned
    pinned = any(a == "--device" or a.startswith("--device=") for a in argv)
    target.take_device_arg(argv)
    if not pinned:
        connected = target.connected()
        if connected:
            target.use(connected)
    target.require()


def _detect():
    global _seen, _unsupported
    if not target.present():
        _seen = _unsupported = None
        return None
    name, other = target.probe()
    if name or other:
        _seen, _unsupported = name, other
    return None if _unsupported else _seen or target.current()


def _switch(name):
    """core 里有几处在导入时按当前设备求值（状态目录、版本表…），清掉这些模块，下次用到时重新导入。
    所以 web/ 里除 core.target 外都在函数内导入 core。"""
    with _switch_lock:
        if name == target.current():
            return
        target.use(name)
        for mod in list(sys.modules):
            if mod.split(".")[0] in ("core", "patches", "ports", "systems", "devices") and mod != "core.target":
                del sys.modules[mod]


def current():
    """连着的设备 {"device", "name"}；没有或不支持时 device 为 None，不支持的机型在 unsupported 里。阶段在跑或固定了设备时不重新检测。"""
    name = target.current() if pinned or RUNNER.running() else _detect()
    if not name and _unsupported:
        return {"device": None, "name": "", "unsupported": _unsupported}
    if not name:
        tool = target.TOOLS["irecovery"]      # 缺它认不出 DFU 里的设备，页面上提示
        return {"device": None, "name": "", "irecovery": any(
            os.path.exists(os.path.join(REPO, rel)) for rel in ([tool] if isinstance(tool, str) else tool))}
    _switch(name)
    return {"device": name, "name": target.label(name)}
