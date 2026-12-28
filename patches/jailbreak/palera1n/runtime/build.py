"""越狱环境首次开机用的核对程序（rootless-runtime/ 里的 C 源码）：核对卷的 UUID、设备、挂载方式，不是装的时候那两个卷就不动。"""
import hashlib
import json
from pathlib import Path

from core.context import REPO
from core.trustcache import TrustCache
from patches.jailbreak.palera1n.runtime import helper

ROOT = Path(REPO)
SRC = ROOT / "patches/jailbreak/palera1n/runtime"
# 布局: (源码, libSystem 存根, 设备上的路径, 另外算进来源的文件)
MODES = {
    "rootless": ("runtime.c", "libSystem-ios12.tbd", "/var/jb/usr/libexec/refract-rootless-runtime", ()),
    "rootful": ("rootful-runtime.c", "rootful-libSystem-ios12.tbd", "/usr/libexec/refract-rootful-runtime",
                ("apfs_mount_args.h", "rootful-upstream.json")),
}


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare(work, mode):
    source, stub, device_path, extra = MODES[mode]
    if json.loads((SRC / "UPSTREAM.json").read_text())["sha256"] != _sha(SRC / "jsmn.h"):
        raise ValueError("jsmn.h 和 UPSTREAM.json 记的不是同一份")
    output = Path(work) / f"refract-{mode}-runtime"
    facts = helper.build(SRC / source, SRC / stub, output, f"com.refract.ios15.{mode}-runtime")
    cdhash, kind = TrustCache._cdhash_any(str(output))
    sources = [Path(__file__), *(SRC / name for name in (source, "jsmn.h", "UPSTREAM.json", stub, *extra)), helper.ENTITLEMENTS]
    return dict(facts, path=str(output), device_path=device_path, sha256=_sha(output), cdhash=cdhash.hex(), hash_type=kind,
                sources={str(path.relative_to(ROOT)): _sha(path) for path in sources}, signed=True)
