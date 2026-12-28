"""N56 的 jetsam 配置：以同版本原厂机型的表为底，只从本机 iOS 12 的 N56 表取跟 1 GB 内存相关的几项。

iOS 12 的 N56 表直接用在新系统上有三个问题：
- SystemXPCService/Default/Global 的 ExecuteAllowed=false 是白名单制，名单停在 12，launchd 会静默拒绝名单外的
  框架 XPC 服务（13–16 都挡掉了 TrustedPeersHelper，15 还挡了 CallKit.CallDirectory 等）。底表自带本版本的名单。
- 单进程内存上限是按 12 的进程体积定的（budd 9 MB、kbd 27 MB 等），新系统的同名进程更大，会被 per-process-limit 杀。
- 16 起 JetsamPriority 刻度从 0–21 变成 0–210。
从 N56 取的只有按物理内存定的值：PListDevice、内核水位线、WebContent 上限、几个系统 App 的后台上限。
结果写回 N56 表的位置；输入是 N56 原表或本函数的输出都得到同一结果，可重复执行。
"""
import os
import copy
import plistlib
import tempfile

from core.patch import Patch

PLIST = "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist"

# 从 N56 表原样取的值（路径相对 Version4）。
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


def compose(native, base):
    """base 表为底，套上 NATIVE_VALUES；返回新表。"""
    if native["Version4"]["PListDevice"]["MemoryCapacity"] != "1024":
        raise ValueError("原机 jetsam 表不是 1 GB 机型")
    out = copy.deepcopy(base)
    for path in NATIVE_VALUES:
        src, dst = native["Version4"], out["Version4"]
        for key in path[:-1]:
            src, dst = src[key], dst.setdefault(key, {})
        dst[path[-1]] = copy.deepcopy(src[path[-1]])
    return out


def deploy(rd, mnt, base, model="N56"):
    """读设备上的本机机型表，与 base 合成后写回。"""
    dest = f"{mnt}/{PLIST.format(model)}"
    table = compose(plistlib.loads(rd.sh(f'cat "{dest}"')), base)
    with tempfile.NamedTemporaryFile(suffix=".plist") as tmp:
        tmp.write(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
        tmp.flush()
        rd.deploy_path(tmp.name, dest)
    rd.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod 644 "{dest}" && sync')
    return len(NATIVE_VALUES)


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14", "ios15")
    requires = ("rootfs.model_files",)
    after = ("rootfs.model_files",)
    note = "jetsam 表以同版本 6s 系为底"

    def apply(self, ctx, art=None):
        with open(os.path.join(ctx.mount_userland(), PLIST.format(ctx.t["userland"].upper())), "rb") as stream:
            base = plistlib.load(stream)
        mnt = "/mnt6"
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], mnt)
        ctx.patch_reports[self.id] = dict(native_values=deploy(ctx.ssh, mnt, base))
