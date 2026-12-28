"""12.5.8 的 A7 Metal / OpenGL 驱动与着色器编译器放进新系统。做法见 driver.py 和 opengl.py，14、15 不一样的地方见 ios14.py、ios15.py。"""
from pathlib import Path
import plistlib

from core.patch import Patch
from patches.device.s5l8960x.rootfs.agx import driver, ios14, ios15, opengl

RELEASES = {"ios13": driver.IOS13, "ios14": ios14.RELEASE, "ios15": ios15.RELEASE}
SERVICE_KEYS = ("CFBundleExecutable", "CFBundleIdentifier", "CFBundleName", "XPCService", "CFBundlePackageType", "CFBundleVersion")


class Agx(Patch):
    id = "rootfs.agx"
    layer = "rootfs"
    role = "overlay"
    versions = tuple(RELEASES)
    requires = ("rootfs.base_stream",)
    note = "12.5.8 的 A7 Metal / OpenGL 驱动与着色器编译器"

    def signing_inputs(self, ctx):
        return {"paths": driver.machos(ctx, RELEASES[ctx.t["version"]])}

    def cache_edits(self, ctx, cache):
        return driver.cache_edits(cache, RELEASES[ctx.t["version"]])

    def launchd_edit(self, ctx, cache):
        """库附带的 XPC 服务按库文件路径登记（SystemLibraryTreeState）。OpenGL 那套库改了名，要用新名字再登记一遍，否则 AGXCompilerService
        查不到（XPC_ERROR_CONNECTION_INVALID），驱动里现场编译的着色器全部失败，例如时钟图标没有表盘。
        14 起的镜像里没有 AGXCompilerConnection.framework（只有 A8 专用的 -S2A8），它的服务要整条登记。"""
        libraries = cache["SystemLibraryTreeState"]
        for old, new in opengl.LIBRARIES.items():
            if f"/{old}" in libraries:
                libraries[f"/{new}"] = libraries[f"/{old}"]
        connection = f"/{opengl.LIBRARIES[f'{opengl.CONNECTION}/AGXCompilerConnection']}"
        if connection not in libraries:
            info = plistlib.loads((Path(ctx.mount_rootfs(ctx.native)) / opengl.SERVICE / "Info.plist").read_bytes())
            libraries[connection] = {"_serviceBundles": [{"_executablePath": f"/{opengl.SERVICE}/AGXCompilerService",
                                                          "_infoPlist": {key: info[key] for key in SERVICE_KEYS}}]}

    def apply(self, ctx, art=None):
        root, ssh, mount = driver.build(ctx, RELEASES[ctx.t["version"]]), ctx.ssh, "/mnt6"
        ssh.mount(ctx.t["mounts"]["system_b"], mount)
        for directory in driver.DIRECTORIES:
            ssh.deploy_path(str(root / directory), f"{mount}/{directory}", uid=0, gid=0)
            ssh.sh(f'/usr/sbin/chown -R 0:0 "{mount}/{directory}" && chmod 755 "{mount}/{directory}"')
        for name in driver.FILES:
            dest = f"{mount}/{name}"
            ssh.deploy_path(str(root / name), dest)
            ssh.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod 755 "{dest}"')
        ssh.sync()
