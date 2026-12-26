"""仅复用 N56 的服务过滤，保留 N66 触控和接近传感器的原有模式。"""
from hashlib import sha256
from pathlib import Path
import tempfile
from uuid import uuid4

from patches.device.s8000.ios16.impl.rootfs.cryptexes import check_mount
from patches.device.t7000.ios16.impl.rootfs import backboardd

PATCH_ID = "rootfs.n66_backboardd"
DEST = "/mnt6/usr/libexec/backboardd"
STOCK_SHA256 = "7aa6f8bf5ea2c3634fb8c8916a4e9c3c84508de78eccf57ca65c1ae4f676267c"
PATCHED_SHA256 = "fa3b5e1dc89a35064f97e79e4aafa56f0a378ece2d642938a031d2017bf6f3a0"
STOCK_CDHASH = "89e6328541c2e37522d90fa4a693c746825b22a8"
PATCHED_CDHASH = "d06111ddcf696e19c91d3e961320b40210148178"


def build(source, path):
    if sha256(source).hexdigest() != STOCK_SHA256:
        raise ValueError("backboardd 与 D21AP 20H392 不符，保留现有文件")
    path.write_bytes(backboardd.compact_services(source))
    if backboardd.sign(path) != PATCHED_CDHASH or sha256(path.read_bytes()).hexdigest() != PATCHED_SHA256:
        raise ValueError("backboardd 成品与启动包不符")


def read(rd, name=DEST):
    return rd.sh(f"test ! -L /mnt6/usr && test ! -L /mnt6/usr/libexec && "
                 f"test -f {name} && test ! -L {name} && cat {name}")


def deploy(ctx):
    if ctx.t["name"] != "n66-ios16" or ctx.t["build"] != "20H392":
        raise ValueError("仅适用于 n66-ios16 20H392")
    check_mount(ctx)
    rd = ctx.ssh
    original = read(rd)
    if sha256(original).hexdigest() == PATCHED_SHA256:
        return False
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "backboardd"
        build(original, path)
        tmp = DEST + ".n66-" + uuid4().hex
        rd.sh(f"test ! -e {tmp} && test ! -L {tmp}")
        try:
            rd.deploy_path(str(path), tmp)
            rd.sh(f'/usr/sbin/chown 0:0 "{tmp}" && chmod 755 "{tmp}"')
            if read(rd, tmp) != path.read_bytes() or read(rd) != original:
                raise ValueError("backboardd 临时文件或原件回读不符，停止替换")
            rd.sh(f"mv -f {tmp} {DEST} && sync")
            if read(rd) != path.read_bytes():
                raise ValueError("backboardd 替换后回读不符")
        finally:
            rd.sh(f"rm -f {tmp}", check=False)
    return True
