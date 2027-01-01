"""本机的 jetsam 配置：以同版本原厂机型的表为底（清单的 jetsam_base，默认就是系统镜像那台），只从本机 iOS 12 的表取跟 1 GB 内存相关的几项。

iOS 12 的表直接用在新系统上有三个问题：
- SystemXPCService/Default/Global 的 ExecuteAllowed=false 是白名单制，名单停在 12，launchd 会静默拒绝名单外的
  框架 XPC 服务（13–16 都挡掉了 TrustedPeersHelper，15 还挡了 CallKit.CallDirectory 等）。底表自带本版本的名单。
- 单进程内存上限是按 12 的进程体积定的（budd 9 MB、kbd 27 MB 等），新系统的同名进程更大，会被 per-process-limit 杀。
- 16 起 JetsamPriority 刻度从 0–21 变成 0–210。
从本机取的只有按物理内存定的值：PListDevice、内核水位线、WebContent 上限、几个系统 App 的后台上限。
结果写回本机表的位置；输入是原表或本函数的输出都得到同一结果，可重复执行。
"""
import copy
from pathlib import Path
import plistlib

from core.patch import Patch
from patches.lib.model import device_model

PLIST = "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist"

# 从本机表原样取的值（路径相对 Version4）。
NATIVE_VALUES = (
    ("PListDevice",),
    ("System", "Override", "Global", "KernelHighWaterMark"),
    ("XPCService", "Override", "com.apple.WebKit.WebContent", "ActiveSoftMemoryLimit"),
    ("XPCService", "Override", "com.apple.WebKit.WebContent", "InactiveSoftMemoryLimit"),
    ("XPCService", "Override", "com.apple.WebKit.WebContent.Development", "ActiveSoftMemoryLimit"),
    ("XPCService", "Override", "com.apple.WebKit.WebContent.Development", "InactiveHardMemoryLimit"),
    ("SystemApp", "Override", "com.apple.MobileSMS"),
    ("SystemApp", "Override", "com.apple.mobilephone"),
    ("SystemApp", "Override", "com.apple.mobilemail"),
)


def compose(native, base, values=NATIVE_VALUES, capacity="1024"):
    """base 表为底，套上本机表里的 values；返回新表。"""
    if native["Version4"]["PListDevice"]["MemoryCapacity"] != capacity:
        raise ValueError(f"原机 jetsam 表不是 {capacity} MB 机型")
    out = copy.deepcopy(base)
    for path in values:
        src, dst = native["Version4"], out["Version4"]
        for key in path[:-1]:
            src, dst = src[key], dst.setdefault(key, {})
        dst[path[-1]] = copy.deepcopy(src[path[-1]])
    return out


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14", "ios15", "ios16", "ios17")
    requires = ("rootfs.model_files",)
    after = ("rootfs.model_files",)
    note = "本机 jetsam 表以同版本原厂机型的为底"
    values, capacity = NATIVE_VALUES, "1024"

    def apply(self, ctx, art=None):
        base = PLIST.format(ctx.t.get("jetsam_base", ctx.t["userland"].upper()))
        dest = "/mnt6/" + PLIST.format(device_model(ctx))
        ssh = ctx.ssh
        ssh.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        table = compose(plistlib.loads(ssh.sh(f'cat "{dest}"')), plistlib.loads((Path(ctx.mount_userland()) / base).read_bytes()),
                        self.values, self.capacity)
        output = Path(ctx.wk("jetsam.plist"))
        output.write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
        ssh.deploy_path(str(output), dest)
        ssh.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod 644 "{dest}"')
        ssh.sync()
