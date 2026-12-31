"""System 镜像和设备上的 /usr/share/firmlinks 要用同一张表。"""
from pathlib import Path


def table(root, target):
    text = (Path(root) / "usr/share/firmlinks").read_text()
    extra = target.get("extra_firmlinks", ())
    return text.rstrip("\n") + "\n" + "".join(f"/{path}\t{path}\n" for path in extra)


def image_links(root, target):
    if not target.get("firmlinks_in_image"):
        return None
    result = {}
    for line in table(root, target).splitlines():
        if not line.startswith("/") or "\t" not in line:
            continue
        src, dst = line[1:].split("\t", 1)
        if src == "AppleInternal" and not (Path(root) / src).exists():
            continue
        if src in result:
            raise ValueError(f"firmlink 源重复：{src}")
        result[src] = dst
    return result
