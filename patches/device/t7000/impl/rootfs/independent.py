"""Deploy the userland base and initialize the independent N56 System/Data pair."""
import hashlib
import os
from pathlib import Path

from core import log
from core.patch import stream_skip
from patches.lib.systembag import ensure_systembag


def deploy_base(ctx):
    if os.geteuid() != 0:
        log.die("系统属主需要以 sudo 运行 rootfs/install")
    ctx.installation.mount_system()
    session = ctx.ssh
    ready = session.sh(f"test -f /mnt6/.refract-{ctx.t['version']}-rootfs || test -f /mnt6/.refract-{ctx.t['version']}-base; "
                       "if [ $? -eq 0 ]; then echo yes; fi").strip()
    if ready == b"yes":
        return
    source = ctx.mount_userland()
    log.log(f'写入 {ctx.t["os_version"]} 系统 → s{ctx.t["mounts"]["system_b"]}…')
    session.deploy_path(source, "/mnt6", skip=stream_skip(ctx))
    session.ensure()
    session.sh(f"touch /mnt6/.refract-{ctx.t['version']}-rootfs")


def populate_data(ctx):
    """Data 已挂在 /mnt7：补 systembag，首次时从系统卷复制 var。"""
    session = ctx.ssh
    ensure_systembag(ctx)
    ready = session.sh(f"test -f /mnt7/.refract-{ctx.t['version']}-data && echo yes || true").strip()
    if ready != b"yes":
        log.log(f'初始化 Data → s{ctx.t["mounts"]["data_b"]}…')
        session.copy_tree("/mnt6/private/var", "/mnt7", exclude=("./keybags",))
        session.sh(f"mkdir -p /mnt7/keybags && touch /mnt7/.refract-{ctx.t['version']}-data")


def default_init_data(ctx):
    # An unencrypted APFS volume does not by itself prove native keybagd can
    # boot without a systembag, so 14's route always writes one.
    ctx.installation.mount_data()
    populate_data(ctx)


def finish(ctx, init_data=None):
    installation = ctx.installation
    installation.mount_system()
    session = ctx.ssh
    # 原机固件从 donor 快照或只读 SystemA 读取。
    donor = ctx.donor_dir
    if donor:
        session.deploy_path(f"{donor}/usr/standalone/firmware/sep-firmware.img4",
                            "/mnt6/usr/standalone/firmware/sep-firmware.img4")
        session.sh("/usr/sbin/chown 0:0 /mnt6/usr/standalone/firmware/sep-firmware.img4 && "
                   "chmod 644 /mnt6/usr/standalone/firmware/sep-firmware.img4")
    else:
        session.sh("cp -a /mnt1/usr/standalone/firmware/sep-firmware.img4 /mnt6/usr/standalone/firmware/")
    session.sh("mkdir -p /mnt6/private/preboot /mnt6/private/xarts")
    manifest = hashlib.sha1(Path(ctx.im4m()).read_bytes()).hexdigest().upper()
    firmware = f"/mnt6/private/preboot/{manifest}/usr/standalone/firmware"
    session.sh(f"mkdir -p {firmware} && "
               f"cp -a /mnt6/usr/standalone/firmware/. {firmware}/")
    # collectSIK 从个性化 Preboot 目录读取启动票据。
    caches = f"/mnt6/private/preboot/{manifest}/System/Library/Caches"
    session.sh(f"mkdir -p {caches}")
    session.deploy_path(ctx.im4m(), f"{caches}/apticket.der")
    session.sh(f"/usr/sbin/chown 0:0 {caches}/apticket.der && chmod 644 {caches}/apticket.der")
    (init_data or default_init_data)(ctx)
    factorydata = "/mnt7/hardware/FactoryData/System/Library/Caches/com.apple.factorydata"
    session.sh(f"mkdir -p {factorydata} /mnt6/System/Library/Caches/com.apple.factorydata")
    if donor:
        session.deploy_path(f"{donor}/System/Library/Caches/com.apple.factorydata", factorydata, uid=0, gid=0)
    else:
        session.sh(f"cp -a /mnt1/System/Library/Caches/com.apple.factorydata/. {factorydata}/")
    session.sh(f"touch /mnt6/.refract-{ctx.t['version']}-base")
    session.sync()
    installation.close()
