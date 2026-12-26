"""N66 的 System 内核副本随本次 KC 更新，传输成功后才替换。"""
import hashlib
from pathlib import Path
from uuid import uuid4

from core import log
from core.patch import Patch
from patches.device.s8000.ios16.impl.rootfs.cryptexes import check_mount

DEST = "/System/Library/Caches/com.apple.kernelcaches/kernelcache"


class Kernelcache(Patch):
    id = "rootfs.n66_kernelcache"
    layer = "rootfs"
    role = "overlay"
    last = True
    requires = ("rootfs.base_stream",)
    note = "按本次 KC 摘要更新 N66 系统卷的内核缓存"
    resolve_kernel = None

    @property
    def checkpoint_version(self):
        # Flow 读取断点时才等后台 KC，演练阶段没有绑定构建函数。
        if self.resolve_kernel is None:
            return None
        self.source = Path(self.resolve_kernel())
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        return self.digest

    def apply(self, ctx, art=None):
        rd = ctx.ssh
        check_mount(ctx)
        dest = "/mnt6" + DEST
        directory = dest.rsplit("/", 1)[0]
        rd.sh(f'mkdir -p "{directory}" && test ! -L "{directory}" && test ! -L "{dest}" '
              f'&& (test ! -e "{dest}" || test -f "{dest}")')
        tmp = f"{directory}/.refract-kc-{uuid4().hex}"
        try:
            rd.deploy_path(self.source, tmp)
            if hashlib.sha256(rd.sh(f'cat "{tmp}"')).hexdigest() != self.digest:
                log.die("内核缓存临时文件回读不符，保留原文件")
            rd.sh(f'/usr/sbin/chown 0:0 "{tmp}" && chmod 644 "{tmp}" && mv -f "{tmp}" "{dest}" && sync')
        finally:
            rd.sh(f'rm -f "{tmp}"', check=False)
