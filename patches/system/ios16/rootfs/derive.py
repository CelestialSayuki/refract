"""从旧系统的共享缓存派生能在新系统里加载的独立库。"""
from pathlib import Path
import shutil

from patches.lib.userland.dyld_cache import CACHE


def libraries(source_root, src, paths, work):
    """返回 [(产物, 报告)]，与 paths 对应；缺依赖或有修不了的引用就报错。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex

    work, cache, done = Path(work), Path(source_root) / CACHE, []
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    with CacheIndex(cache) as source, CacheIndex(src.shared_cache) as target:
        for path in paths:
            missing = [load["path"] for load in source.images[path].loads if load["path"] not in target.images and load["path"] != path]
            if missing:
                raise ValueError(f"{path}: 目标缓存缺依赖 {missing}")
            extracted = derive.extract(source, path, work / "extracted")
            entry = derive.build_one(path, extracted, work / "libraries", work, source, target, derive.Resolver(source))
            done.append((work / "libraries" / path.lstrip("/"), entry))
    return done
