"""从别的共享缓存派生能在新系统里加载的独立库：旧系统的（libraries），或同版本别的机型的（same_version）。"""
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


def same_version(cache, src, wanted, work):
    """cache：同版本另一台的共享缓存。wanted：{库路径: 选项}——opaque 是不含指针的节（固件、着色器），numbers 见 build_one，
    same 见 agx._plan_got；nearest_export 用于源比目标旧的（见 build_one）。返回 {库路径: 产物}，还没签名。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    from patches.system.ios16.rootfs import agx

    work, done = Path(work), {}
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    with CacheIndex(cache) as source, CacheIndex(src.shared_cache) as target:
        for path, options in wanted.items():
            missing = [load["path"] for load in source.images[path].loads if load["path"] not in target.images and load["path"] not in wanted]
            if missing:
                raise ValueError(f"{path}: 目标缓存缺依赖 {missing}")
            opaque = options.get("opaque", ())
            extracted = derive.extract(source, path, work / "extracted")
            plan = agx._plan_got(extracted, source, options.get("same"))
            derive.build_one(path, extracted, work / "libraries", work, source, target, derive.Resolver(source),
                             nearest_export=options.get("nearest_export", False),
                             skip_sections=opaque, numbers=options.get("numbers", ()))
            binary = done[path] = work / "libraries" / path.lstrip("/")
            _, slots = agx._apply_got(binary, plan)
            agx._rename_binds(binary, plan, slots)
            if wrong := agx._check_binds(binary, plan, slots):
                raise ValueError(f"{path}: 导入名不符 {wrong}")
            _restore(binary, source.images[path], source, opaque)
    return done


def _restore(binary, image, source, sections):
    """压缩、修相对指针时会把固件和着色器里的数当成偏移改掉，照原样写回。"""
    from runtime_libraries import segments
    data = bytearray(binary.read_bytes())
    for segment in segments(data):
        for section in segment["sections"]:
            if (segment["name"], section["name"]) in sections:
                origin = image.sections[segment["name"], section["name"]]
                at = segment["file"] + section["vm"] - segment["vm"]
                data[at:at + section["size"]] = source.read(origin["vm"], origin["size"])
    binary.write_bytes(data)
