"""把一次搬运讲给网页看（web/static/js/epitaxy.js 画成动画）。命令行下什么都不多打。

网页模式下，stage() 里打印的每一行前面加 MARK 和这次搬运的编号，页面据此收进自己的动画；EVENT 开头的是数据：
  open   两份内核的真实模块 [[名字, 代码字节数], …]，same：改了名的 {旧: 新}
  plan   要搬的 carry
  base   底座和原版比：strip 剥掉的，extra 先搬进来的 [[名字, 字节数], …]
  graft  搬好一个：name、n（改了几处）；没搬成的带 why
  done / fail（why）
"""
import contextlib
import io
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import traceback
from pathlib import Path

MARK, EVENT = "\x03", "\x04"
_count = itertools.count(1)


class _Tagged(io.TextIOBase):
    """只标记起它的那个线程和 fork 出来的子进程；同一进程里别的线程（正在写 rootfs）照常。"""

    def __init__(self, plain, name):
        self.plain, self.name, self.rest = plain, name, ""
        self.owner = os.getpid(), threading.get_ident()

    def write(self, text):
        if os.getpid() == self.owner[0] and threading.get_ident() != self.owner[1]:
            return self.plain.write(text)
        *lines, self.rest = (self.rest + text).split("\n")
        if lines:
            self.plain.write("".join(f"{MARK}{self.name}\t{line}\n" for line in lines))
            self.plain.flush()
        return len(text)

    def flush(self):
        self.plain.flush()


def event(kind, **data):
    if isinstance(sys.stdout, _Tagged):
        print(EVENT + json.dumps({"k": kind, **data}, ensure_ascii=False, separators=(",", ":")))


@contextlib.contextmanager
def stage():
    """一次搬运。引擎的配置要已经定好（port.current）。"""
    if os.environ.get("REFRACT_GUI") != "1" or isinstance(sys.stdout, _Tagged):
        yield
        return
    plain, sys.stdout = sys.stdout, _Tagged(sys.stdout, f"{os.getpid():x}.{next(_count)}")
    try:
        _open()
        yield
        event("done")
    except BaseException as error:
        if not isinstance(error, KeyboardInterrupt):
            event("fail", why=str(error.code) if isinstance(error, SystemExit) else traceback.format_exc())
        raise
    finally:
        sys.stdout = plain


def _optional(work):
    """只为画面服务：取不到就少画一点，不能让搬运本身停下。"""
    def run(*args, **options):
        if isinstance(sys.stdout, _Tagged):
            try:
                work(*args, **options)
            except Exception:                                               # noqa: BLE001
                print("画面数据没取到：\n" + traceback.format_exc())
    return run


def _modules(image):
    """{模块: 代码字节数}，含内核本体。合并式旧内核里单独拿出来搬的部分（PORT.VIRTUAL）从原来那个 kext 里扣掉。"""
    from patches.lib.epitaxy.classes import port
    sizes = {b: sum(len(raw) for _, raw in image.code(b)) for b in image.kexts}
    kernel = len(image.kernel_text()[1])
    if image.merged:
        for name, part in port.current().VIRTUAL.items():
            sizes[name] = sum(len(raw) for _, raw in image.code(name))
            sizes[part["parent"]] -= sizes[name]
        kernel -= sum(sizes.values())
    return {"XNU": kernel, **{b: n for b, n in sizes.items() if n > 0}}


def label(path):
    """(版本号, 机型)：从 firmware/<机型>-<版本>/ 查到那份 IPSW。"""
    from ports.ipsw_sources import ipsw_for
    for part in reversed(Path(path).parts):
        if found := re.match(r"([a-z]+\d+\w*)-(\d+[A-Z]\d+\w*)", part):
            with contextlib.suppress(KeyError, StopIteration):
                return ipsw_for(*found.groups()).rsplit("_", 3)[1], found[1].upper()
    return Path(path).parent.name, ""


def _vanilla():
    from patches.lib.epitaxy.classes.images import K13, PORT
    image = K13()
    image.__class__ = type("Vanilla", (K13,), {"kexts": property(lambda self: self.kernel.kexts)})      # REPLACED 的也要画出来
    return image, PORT


@_optional
def _open():
    from patches.lib.epitaxy.classes.images import K12
    new, PORT = _vanilla()
    side = lambda path, image: dict(zip(("version", "board"), label(path)), mods=list(_modules(image).items()))
    event("open", old=side(PORT.K12_PATH, K12()), new=side(PORT.K13_PATH, new), same=PORT.SAME_AS)


def plan(carry):
    event("plan", carry=list(carry))


@_optional
def base(path, strip=()):
    """path：真正往里搬的底座。strip：接下来还要剥的。"""
    from patches.lib.epitaxy.classes.images import K13
    before, now = _modules(_vanilla()[0]), _modules(K13(path))
    event("base", strip=sorted({*before} - {*now} | {*strip}), extra=[[b, n] for b, n in now.items() if b not in before])


def run(command, **options):
    """跑一个最后一行打印结果的命令，输出边出边转，返回那一行。"""
    last = ""
    with subprocess.Popen([str(c) for c in command], stdout=subprocess.PIPE, text=True, **options) as process:
        try:
            for line in process.stdout:
                print(line, end="", flush=True)
                if line.strip() and not line.startswith(MARK):
                    last = line.strip()
        except BaseException:
            process.kill()
            raise
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)
    return last
