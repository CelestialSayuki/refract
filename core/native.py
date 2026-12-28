"""本机 C 代码的编译与载入。动态库按源码和参数的哈希缓存，源码一改就重编。"""
import ctypes
import hashlib
import os
from pathlib import Path
import subprocess

CACHE = Path(__file__).resolve().parents[1] / "ipsw/cache/derived/native"
FLAGS = ["-O3", "-shared", "-fPIC", "-pthread"]


def load(source, functions, *libraries):
    """functions = {名字: (返回类型, [参数类型])}。"""
    source, flags = Path(source), [*FLAGS, *libraries]
    digest = hashlib.sha1(source.read_bytes() + " ".join(flags).encode()).hexdigest()[:16]
    path = CACHE / f"{source.stem}-{digest}.so"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_suffix(f".{os.getpid()}")                     # 几个进程同时编译时各写各的，改名是原子的
        subprocess.run(["cc", *FLAGS, source, "-o", fresh, *libraries], check=True)
        fresh.replace(path)
    library = ctypes.CDLL(str(path))
    for name, (result, arguments) in functions.items():
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return library
