"""本机 C 代码的编译与载入：一个目录里的 .c 合成一个动态库，按源码和参数的哈希缓存，源码一改就重编。"""
import ctypes
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import threading

CACHE = Path(__file__).resolve().parents[1] / "ipsw/cache/derived/native"
FLAGS = ["-O3", "-fPIC", "-pthread"]


def _open(folder):
    """新编的动态库头一次载入 macOS 要先扫描半秒，一次只扫一个：所以不一个源文件一个库。"""
    folder = Path(folder)
    sources = sorted(folder.glob("*.c"))
    code = b"".join(x.read_bytes() for x in (*sources, *sorted(folder.glob("*.h"))))
    path = CACHE / f"{folder.name}-{hashlib.sha1(code + ' '.join(FLAGS).encode()).hexdigest()[:16]}.so"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path.with_suffix(".lock"), "w") as turn:
            fcntl.flock(turn, fcntl.LOCK_EX)                            # 几个进程同时要的，只编一次
            if not path.exists():
                fresh = path.with_suffix(f".{os.getpid()}")             # 编到一半断了不留半截
                parts = [Path(f"{fresh}.{i}.o") for i in range(len(sources))]
                jobs = [subprocess.Popen(["cc", *FLAGS, "-c", source, "-o", part]) for source, part in zip(sources, parts)]
                if any([job.wait() for job in jobs]):
                    raise RuntimeError(f"{folder} 里的 C 代码没编过")
                subprocess.run(["cc", "-shared", "-pthread", *parts, "-o", fresh, "-lm"], check=True)
                for part in parts:
                    part.unlink()
                fresh.replace(path)
    return ctypes.CDLL(str(path))


def ahead(folder):
    """后台先编好、载入过。"""
    threading.Thread(target=_open, args=(folder,), daemon=True).start()


def load(folder, functions):
    """functions = {名字: (返回类型, [参数类型])}。"""
    library = _open(folder)
    for name, (result, arguments) in functions.items():
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return library
