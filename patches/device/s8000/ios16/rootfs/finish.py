"""独立卷系统收尾。"""
import hashlib
from pathlib import Path

from core.patch import Patch
from ..impl.rootfs.independent import finish, validate_data


class Finish(Patch):
    id = "rootfs.finish"
    layer = "rootfs"
    role = "finalize"
    kernel_path = None
    requires = ("rootfs.base_stream", "rootfs.jetsam", "rootfs.n66_kernelcache")
    note = "核对 N66AP 内核缓存、系统和 Cryptex，初始化新 Data"

    @property
    def checkpoint_version(self):
        # 单独重试 finalize 时只核对已有 KC，不启动构建或部署。
        if self.kernel_path is None:
            return None
        digest = hashlib.sha256(Path(self.kernel_path).read_bytes()).hexdigest()
        return f"system-cryptexes-2-jetsam-2-systembag-1:{digest}"

    def validate_checkpoint(self, ctx):
        # System 的 KC 摘要不能代表当前 Data 的文件状态。
        ctx.installation.mount_data()
        validate_data(ctx)

    def apply(self, ctx, art=None):
        finish(ctx)
