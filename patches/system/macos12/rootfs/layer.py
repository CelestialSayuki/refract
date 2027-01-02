"""往 macOS 系统卷上加一层文件：编译、签名、成层、装上去。

一层 = build(ctx) 返回的 (目录, [cdhash])。目录照系统卷的路径摆，整个覆盖上去；cdhash 由 trustcache.build 并进信任缓存。
"""
import functools
import hashlib
import inspect
import json
import shutil
import subprocess
import sys
from pathlib import Path

from core.patch import Patch, files_under

def _sdk_compat():
    """kIOMainPortDefault 是 12.0 SDK 才有的名字，更早的 SDK 换回旧名。"""
    if sys.platform != "darwin":
        return []
    version = subprocess.run(["xcrun", "--show-sdk-version"], capture_output=True, text=True).stdout
    major = version.split(".")[0].strip()
    return ["-DkIOMainPortDefault=kIOMasterPortDefault"] if major.isdigit() and int(major) < 12 else []


SDK_COMPAT = _sdk_compat()

# A8X 没有 LSE、PAC、fp16 运算：默认的 apple-m1 目标里原子操作要陷入内核模拟（慢），v8.5 指令直接 SIGILL。一律按 A8 生成代码
CLANG = ["clang", "-arch", "arm64", "-mcpu=apple-a8", "-mmacosx-version-min=12.0", *SDK_COMPAT]
# 登录前（登录窗口）SkyLight 只放行带这个空段的程序连 WindowServer（SecurityAgent 同样带）
PRE_LOGIN = "-Wl,-sectcreate,__CGPreLoginApp,__cgpreloginapp,/dev/null"


@functools.cache
def sdk():
    return subprocess.run(["xcrun", "--sdk", "macosx", "--show-sdk-path"], check=True, capture_output=True, text=True).stdout.strip()


def compile(sources, output, *options, frameworks=()):
    """把 sources（一个或多个路径）编成 output，返回 output。没给优化级别就用 -O2。"""
    sources = [sources] if isinstance(sources, (str, Path)) else sources
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    level = () if any(o.startswith("-O") for o in options) else ("-O2",)
    subprocess.run([*CLANG, "-isysroot", sdk(), *level, *(a for f in frameworks for a in ("-framework", f)),
                    *options, *map(str, sources), "-o", str(output)], check=True)
    output.chmod(0o755)
    return output


def overlay(name, *sources):
    """装饰 fill(ctx, root) → [cdhash]，得到 build(ctx) → (root, [cdhash])；没有程序的层 fill 可以返回别的。同一次运行里只做一次；
    依赖机型的层可用 name(ctx) 分开缓存，避免同一工作目录换设备后沿用上台设备的文件。
    给了 sources 就留到下次：这些文件和 fill 所在的 .py 都没变时直接用上回的。"""
    def wrap(fill):
        files = [*map(Path, sources), Path(inspect.getfile(fill)), Path(__file__)]

        def make(ctx, key):
            work = Path(ctx.wk(key))
            root, report = work / "layer", work / "layer.json"
            digest = hashlib.sha256(b"".join(p.name.encode() + b"\0" + p.read_bytes() for p in files)).hexdigest() if sources else None
            if digest and root.exists() and report.exists():
                last = json.loads(report.read_text())
                if last["src"] == digest:
                    return root, last["cdhashes"]
            shutil.rmtree(work, ignore_errors=True)
            root.mkdir(parents=True)
            hashes = fill(ctx, root)
            for d in [root, *(p for p in root.rglob("*") if p.is_dir() and not p.is_symlink())]:
                d.chmod(0o755)                    # 目录权限会带到卷上（含卷根）
            if digest:
                report.write_text(json.dumps({"src": digest, "cdhashes": hashes}) + "\n")
            return root, hashes

        @functools.wraps(fill)
        def build(ctx):
            built = vars(ctx).setdefault("macos_layers", {})
            key = name(ctx) if callable(name) else name
            if key not in built:
                built[key] = make(ctx, key)
            return built[key]
        return build
    return wrap


class Layer(Patch):
    """把 build 出来的一层装到系统卷。子类给 build（staticmethod）；关掉时那一层为空，remove 列出要从设备上删的旧文件，report 记进系统记录。"""
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.userland",)
    build = None

    def remove(self, ctx):
        return ()

    def report(self, ctx):
        return None

    def replaces(self, ctx):
        return files_under(self.build(ctx)[0])

    def apply(self, ctx, art=None):
        root = self.build(ctx)[0]
        report = self.report(ctx)
        if report:
            ctx.patch_reports[self.id] = report
        ctx.installation.mount_system()
        ctx.ssh.deploy_layer(root)
        stale = self.remove(ctx)
        if stale:
            ctx.ssh.sh("/bin/rm -f " + " ".join(f'"/mnt6/{path}"' for path in stale))
        ctx.ssh.sync()
