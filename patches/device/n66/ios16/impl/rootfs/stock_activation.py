"""只还原已知的 N66 UIK 改写，保留设备的激活记录和密钥。"""
from hashlib import sha256
from uuid import uuid4

from patches.device.s8000.ios16.impl.rootfs.cryptexes import check_mount

PATH = "usr/libexec/mobileactivationd"
DAEMON = "/mnt6/" + PATH
LIBRARY = "/mnt6/usr/lib/refract-mobileactivation.dylib"
SOURCE_SHA256 = "bacffe352e6768c47615ccf5a6823ba0d48984ead504e59dbce48cb4733e4a58"
OLD_DAEMON = "6301b9e6c5987d1f045e80d5a86281de7e992181b4354be5822b2eaf383e5894"
OLD_LIBRARY = "f0f3028be75c0e8695cd315a54a04fdc3c56e412afa5ac27f7f046ea7e05bdd6"


def _digest(rd, path):
    parent = path.rsplit("/", 1)[0]
    reply = rd.sh(f"test -d /mnt6/usr && test ! -L /mnt6/usr && "
                  f"test -d {parent} && test ! -L {parent} && test ! -L {path} && "
                  f"if test -f {path}; then printf 'file\\n' && cat {path}; "
                  f"elif test ! -e {path}; then echo absent; else exit 1; fi")
    if reply == b"absent\n":
        return None
    if not reply.startswith(b"file\n"):
        raise ValueError(f"读取失败：{path}")
    return sha256(reply[5:]).hexdigest()


def restore(ctx):
    if ctx.t["name"] != "n66-ios16" or ctx.t["build"] != "20H392":
        raise ValueError("只能还原 N66 的 D21 20H392 激活服务")
    check_mount(ctx)
    rd = ctx.ssh
    daemon, library = _digest(rd, DAEMON), _digest(rd, LIBRARY)
    if daemon not in (OLD_DAEMON, SOURCE_SHA256) or library not in (None, OLD_LIBRARY):
        raise ValueError("激活程序或附加库内容未知，保留现状")
    if daemon == OLD_DAEMON:
        src = ctx.install_images["os"] / PATH
        if src.is_symlink() or sha256(src.read_bytes()).hexdigest() != SOURCE_SHA256:
            raise ValueError("原厂 mobileactivationd 摘要不符")
        tmp = DAEMON + ".n66-" + uuid4().hex
        rd.sh(f"test ! -e {tmp} && test ! -L {tmp}")
        try:
            rd.deploy_path(str(src), tmp)
            rd.sh(f'/usr/sbin/chown 0:0 "{tmp}" && chmod 755 "{tmp}"')
            check_mount(ctx)
            if _digest(rd, tmp) != SOURCE_SHA256 or _digest(rd, DAEMON) != OLD_DAEMON:
                raise ValueError("还原前 mobileactivationd 回读失败")
            rd.sh(f"mv -f {tmp} {DAEMON} && sync")
        finally:
            rd.sh(f"rm -f {tmp}", check=False)
    # 先确认原厂程序就位。中途断开时可从剩余的旧库继续。
    if daemon == OLD_DAEMON or library:
        check_mount(ctx)
        if _digest(rd, DAEMON) != SOURCE_SHA256:
            raise ValueError("原厂 mobileactivationd 回读失败，保留附加库")
    if library:
        if _digest(rd, LIBRARY) != OLD_LIBRARY:
            raise ValueError("附加库发生变化，停止清理")
        rd.sh(f"rm {LIBRARY} && sync")
        if _digest(rd, LIBRARY) is not None:
            raise ValueError("旧版 UIK 库仍在")
    return daemon == OLD_DAEMON or library is not None
