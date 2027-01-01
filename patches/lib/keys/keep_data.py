"""保留 Data 重装、升降级：System 照常清空重写，Data 只加不删。

  check    动任何卷之前：能挂、钥匙包对得上、写得进去，缺一样就停，设备没有改动
  unlock   在这次 ramdisk 里加载 Data 自己的钥匙包，之后才能往上面写文件
  clean    System 换掉后，去掉只对旧 System 有效的东西（refract 的标记、越狱环境）；同版本重装、都是 rootless 时留着，插件不用重装
  merge    新系统的 /private/var 里，Data 上没有的才补，已有的不动；待装的系统 App（staged_system_apps）整个换新

有锁屏密码时，钥匙包加载了也只有 D 级（开机就能用）的文件能写；根目录、mobile/Library 等目录里新建的文件默认是 C 级
（首次解锁后才能用），写不进去。补文件时把这些目录临时改成 D 级，补完改回去，不用输密码。
"""
import contextlib
import json
import os
from pathlib import Path
import posixpath
import shlex
import subprocess

from core import log, rootread, slots
from core.iosbuild import build_macho
from core.jailbreak_mode import selected_mode
from core.slots_device import write_data_marker
from patches.lib.keys import systembag

CLASS_D = 4
# 相对 Data 根：越狱环境（按旧系统装的，包和插件都不通用）、它留下的日志和 SSH 主机密钥（14 及以前的 checkra1n），和“已经初始化过”的标记
STALE = ("jb", "private/preboot", "lib/dpkg", "lib/apt", "lib/cydia", "cache/apt", "mobile/Library/Cydia",
         "root/.bootstrapped", "dropbear_rsa_host_key", "log/checkra1nd.log", "log/refract-checkra1n.log",
         "log/refract-cydia.log", "log/alternatives.log",
         ".refract-ios*-data", ".refract-ios16", ".refract-loader-registered")


def source_version(state, slot):
    """Data 上现在是哪个版本的数据；说不清时返回 None。"""
    owner = slots.owner_of(slots.content_of(state, slot["data"]))
    return owner and owner.partition("-")[0]


def is_mac(version):
    return version.startswith("macos")


def writable(ctx):
    probe = f"{ctx.data_mount}/.refract-write-test"
    return ctx.ssh.sh(f"rm -f {probe}; (umask 077; echo ok > {probe}) 2>/dev/null && cat {probe} 2>/dev/null; rm -f {probe}",
                      check=False).strip() == b"ok"


def _build_dprotect(ctx):
    source, output = Path(__file__).with_name("dprotect.c"), Path(ctx.wk("systembag/dprotect"))
    output.parent.mkdir(parents=True, exist_ok=True)
    build_macho(source, output)
    subprocess.run(["codesign", "-s", "-", "-f", "--generate-entitlement-der", "--entitlements", str(source.with_name("create_systembag.entitlements")),
                    str(output)], check=True, capture_output=True)
    return output


def _batches(args, limit=3500):
    """ramdisk 的 dropbear 收到超过 9000 字节的命令会直接断开连接，而目录可能有几百个（命令在重试里还要写两遍）。"""
    batch, size = [], 0
    for arg in args:
        length = len(shlex.quote(arg).encode()) + 1
        if batch and size + length > limit:
            yield batch
            batch, size = [], 0
        batch.append(arg)
        size += length
    if batch:
        yield batch


@contextlib.contextmanager
def _class_d(ctx, dirs):
    """dirs（相对 Data 根）临时改成 D 级，退出时改回。原来的级别先记在工作目录，中途断掉下次照记录恢复。"""
    ssh, tool, record = ctx.ssh, _build_dprotect(ctx), Path(ctx.wk("data-dir-classes.json"))
    disk, release = ssh._sep_stage_in_ram(tool.stat().st_size)
    remote = f"{disk}/dprotect"

    def run(verb, args):
        output = b""
        for batch in _batches(args):
            command = " ".join(map(shlex.quote, (remote, verb, *batch)))
            output += ssh.sh(f"{command} || {{ [ $? = 137 ] && {command}; }}")           # 首次执行偶尔被 AMFI 杀掉（137）
        return output.decode()
    try:
        ssh.deploy_path(str(tool), remote)
        ssh.sh(f"chmod 755 {remote}")
        paths = [f"{ctx.data_mount}/{d}" if d else ctx.data_mount for d in dirs]
        before = dict(zip(paths, map(int, run("get", paths).split()), strict=True))
        if record.is_file():
            before.update(json.loads(record.read_text()))
        before = {path: level for path, level in before.items() if level != CLASS_D}
        record.write_text(json.dumps(before))
        try:
            if before:
                run("set", [f"{CLASS_D}={path}" for path in before])
            yield
        finally:
            if before:
                run("set", [f"{level}={path}" for path, level in before.items()])
            record.unlink()
    finally:
        release()


def _writable_locked(ctx):
    with _class_d(ctx, [""]):
        return writable(ctx)


def open_root(ctx):
    """有锁屏密码时 Data 根下新建的东西写不进去：这段里临时放开根目录，里面新建的目录和文件开机就能用。"""
    return contextlib.nullcontext() if writable(ctx) else _class_d(ctx, [""])


def open_parents(ctx, names):
    """names（相对 Data 根）要新建：有锁屏密码时这段里把已有的上级目录临时放开。"""
    absent = set(_absent(ctx, names))
    parents = sorted({"", *map(posixpath.dirname, absent)} - absent)
    return contextlib.nullcontext() if writable(ctx) else _class_d(ctx, parents)


def unlock(ctx):
    """Data 已挂好。写不进去就加载钥匙包再试；还不行就停。"""
    ssh = ctx.ssh
    if writable(ctx) or _writable_locked(ctx):                   # 后者：这次 ramdisk 里已经加载过，Data 有锁屏密码
        return
    log.log("加载 Data 的钥匙包…")
    systembag.load_systembag(ctx)
    if writable(ctx):
        return
    if _writable_locked(ctx):
        log.log("Data 有锁屏密码，补文件时临时放开目录的保护级别")
    else:
        log.die("钥匙包加载了，Data 还是写不进去，不能保留数据。Data 没有改动")


def check(ctx, state, encrypted):
    """encrypted：设备上这个卷的实际状态。"""
    slot, was = ctx.slot, source_version(state, ctx.slot)
    where = f"s{slot['data']}"
    if was is None:
        log.die(f"不知道 {where} 上是哪个系统的数据，不能保留。先读取设备分区；设备上还没有改动")
    if is_mac(was) != is_mac(slot["version"]):
        log.die(f"{where} 上是 {slots.os_label(was)} 的数据，不能给 {slots.os_label(slot['version'])} 用。设备上还没有改动")
    if encrypted != (ctx.t.get("data_protection", "encrypted") == "encrypted"):
        log.die(f"{where} 的加密方式和这个系统的设置不同，不能保留数据。设备上还没有改动")
    installation = ctx.installation
    try:
        installation.mount_data()
        if encrypted and ctx.ssh.sh(f"test -s {ctx.data_mount}/keybags/systembag.kb && echo yes || true").strip() != b"yes":
            log.die(f"{where} 上没有钥匙包，不能保留数据。设备上还没有改动")
        unlock(ctx)
        jailbreak = ctx.ssh.sh(f"[ -e {ctx.data_mount}/jb ] || [ -L {ctx.data_mount}/jb ] && echo yes || true").strip() == b"yes"
    finally:
        installation.close()
    ctx.keep_jailbreak = jailbreak and was == slot["version"] and selected_mode(ctx.t) == "rootless"
    if jailbreak:
        log.log("越狱环境和插件一起保留" if ctx.keep_jailbreak else "系统版本或越狱方式变了：越狱环境会清掉重装，插件要重新装")
    log.log(f"保留 {where} 的数据（{slots.os_label(was)} → {slots.os_label(slot['version'])}）")
    if int(was.removeprefix("macos")) > int(slot["version"].removeprefix("macos")):
        log.warn("这是降级：旧系统不一定读得懂新系统改过的数据库，个别 App 的数据可能打不开")


def clean(ctx):
    """System 已经清空。只删目录项，不用读内容。"""
    if ctx.keep_jailbreak:
        return
    try:
        ctx.installation.mount_data()
        ctx.ssh.sh(f"cd {ctx.data_mount} && rm -rf " + " ".join(STALE))
    finally:
        ctx.installation.close()


def _absent(ctx, names):
    """names（相对路径）里 Data 上还没有的。"""
    out = ctx.ssh.sh(f'cd {ctx.data_mount} && while IFS= read -r p; do {{ [ -e "$p" ] || [ -L "$p" ]; }} || printf "%s\\n" "$p"; done',
                 data="".join(name + "\n" for name in names).encode(), timeout=600)
    return out.decode().splitlines()


def merge(ctx, template=None):
    """template：本机上的 private/var；不给就用设备上 System 里那份。Data 已挂好并能写。"""
    ssh = ctx.ssh
    if template:
        names = sorted(posixpath.relpath(os.path.join(here, name), template)
                       for here, dirs, files in rootread.walk(template) for name in dirs + files)
    else:
        names = sorted(ssh.sh("cd /mnt6/private/var && find . -mindepth 1", timeout=600).decode().splitlines())
        names = [name.removeprefix("./") for name in names]
    # 苹果更新后也是先删掉旧目录再搬新的。只补缺的会把两版拼进同一个包，installd 验签失败，留下旧版 App
    if "staged_system_apps" in names:
        ssh.sh(f"rm -rf {ctx.data_mount}/staged_system_apps")
    names = _absent(ctx, [name for name in names if name.split("/")[0] != "keybags"])
    parents = sorted({"", *map(posixpath.dirname, names)} - set(names))
    with contextlib.nullcontext() if writable(ctx) else _class_d(ctx, parents):
        _add(ctx, names, template)
    log.log(f"Data 补了 {len(names)} 项，原有数据保留")


def _add(ctx, names, template):
    ssh = ctx.ssh
    if names and template:
        ssh._tar_stream(template, names, ctx.data_mount, None, None, recursive=False)
    elif names:
        listing = "/mnt6/.refract-missing"
        ssh.sh(f"cat > {listing}", data="".join(name + "\n" for name in names).encode())
        ssh.sh(f"set -o pipefail 2>/dev/null; /usr/bin/tar -cpf - -C /mnt6/private/var --no-recursion -T {listing} | "
               f"( umask 022; /usr/bin/tar --numeric-owner -xpf - -C {ctx.data_mount} )", timeout=3600)
        ssh.sh(f"rm -f {listing}")
    if left := _absent(ctx, names):
        log.die(f"有 {len(left)} 项没补进 Data，如 {left[0]}；原有数据没有改动")
    write_data_marker(ssh, ctx.data_mount, ctx.slot["id"])
