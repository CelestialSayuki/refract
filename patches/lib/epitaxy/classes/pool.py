"""按内容存的派生数据：每份由单独的进程算进自己的目录（目录名带指纹），算完不再改，几份配置、几个工作副本可以同时读。

    wait = begin(模块, 目录, 环境变量)      # 后台开算，算过就不开
    wait()                                   # 要用了：等它算完，返回目录
    fill(work)                               # 那个模块的 __main__ 里：算进 folder()；同一份只算一次，后来的等它
"""
import fcntl
import gc
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DERIVED = ROOT / "ipsw/cache/derived"
KEEP = 30 * 86400                                                       # 这么久没用到的删掉


def begin(module, out, env):
    making = None
    if not (out / "done").exists():
        making = subprocess.Popen([sys.executable, "-m", module], cwd=ROOT, stdout=subprocess.DEVNULL,
                                  env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **env, "REFRACT_POOL": str(out)})

    def wait():
        if making and making.wait():
            raise RuntimeError(f"{out.name} 没算出来")
        os.utime(out / "done")
        return out
    return wait


def folder():
    return Path(os.environ["REFRACT_POOL"])


def name():
    """给移植配置当 NAME：派生数据就放在 folder()。"""
    return str(folder().relative_to(DERIVED))


def fill(work):
    out = folder()
    out.mkdir(parents=True, exist_ok=True)
    with open(f"{out}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (out / "done").exists():
            return
        gc.disable()                                                    # 算完就退出，不用回收
        work()
        (out / "done").touch()
    for old in out.parent.glob("*/done"):
        if time.time() - old.stat().st_mtime > KEEP:
            shutil.rmtree(old.parent, ignore_errors=True)
            Path(f"{old.parent}.lock").unlink(missing_ok=True)
