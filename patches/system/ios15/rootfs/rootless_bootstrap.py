"""Explicit opt-in iOS15 rootless staging, only after main's Data initialization."""
from core.patch import Patch
from patches.lib.jailbreak import ssh_access
from patches.system.ios15.impl.rootfs.rootless_bootstrap import package as impl
from patches.system.ios15.rootfs import launchd_cache


class RootlessBootstrap(Patch):
    id = impl.PATCH_ID
    layer = 'rootfs'
    role = 'finalize'
    feature = 'rootless'
    scope = 'version'
    checkpoint_version = 'runtime-native-nosuid-v2'
    settings = ssh_access.SETTINGS
    requires = ('rootfs.finish', 'rootfs.launchd_cache')
    after = ('rootfs.finish', 'rootfs.launchd_cache')
    note = '完整官方 CF1800 bootstrap + arm64工具；TC/UUID绑定后、finish之后分阶段部署，安装授权后基础首启'

    def prepare(self, ctx):
        return impl.prepare(ctx)

    def signing_inputs(self, ctx):
        return impl.signing_inputs(ctx)

    def launchd_transform(self, ctx, composed_dict):
        return impl.launchd_transform(ctx, composed_dict)

    def apply(self, ctx, art=None):
        launchd_cache.build(ctx)                # 部署前要核对；launchd_cache 按断点跳过时，这次运行里还没有它的记录
        return impl.deploy(ctx, impl.prepare(ctx))
