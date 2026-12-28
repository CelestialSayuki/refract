"""akd 对 Apple ID 服务器报板号（J81AP / J82AP；系统的 hw.model 是 iPad5,3 / iPad5,4）。

AuthKit 构造设备串（X-MMe-Client-Info）用 +[AKDevice _hardwareModel] 等类方法；SRP 第一步对"iPad5,3 + macOS"
返回 -7018（真账号实测；服务器校验系统名与 anisette 平台，anisette 按 macOS 配置，换 iPhone OS 同样被拒，
要 iPad 身份得用 iOS 平台重配 anisette，不做）。折中：akd 单独报板号才能登录；登录后别的守护进程
（iCloud/accountsd 等）按 hw.model 刷新账户里的设备记录，设备列表显示"此 iPad"。
做法：
  1. refract-akid.dylib（同目录的 akid.m）：只在 akd 进程里换 AKDevice 的四个类方法，值读
     /private/var/db/refract-akd-identity.plist，文件不存在就什么都不改；
  2. akd 的 arm64e 切片插一条弱依赖指向 /usr/libexec/refract-akid.dylib（FIXUP，dylib 缺失时 akd 照常起）；
  3. dylib 并入 TrustCache、随收尾装到系统卷 /usr/libexec；配置文件写系统卷 /private/var/db（随 firmlink 搬进 Data）。
纯 arm64 的 dylib（akd 经 as_arm64_process 按 arm64 进程跑）。相关：[[macos12-appleid-baa-mobileactivationd]]。
"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("akid.m")
DYLIB_PATH = "/usr/libexec/refract-akid.dylib"
DYLIB_REL = "usr/libexec/refract-akid.dylib"
AKD_REL = "System/Library/PrivateFrameworks/AuthKit.framework/Versions/A/Support/akd"
CONFIG = "/mnt6/private/var/db/refract-akd-identity.plist"


def identity(ctx):
    """Apple ID 的 SRP 请求要板号（j81ap → J81AP），不是商品型号。"""
    return {"model": ctx.t["device"]["model"].upper()}


def akd(data):
    ios_binary.insert_weak_dylib(data, DYLIB_PATH, "akd")


FIXUPS = {AKD_REL: akd}


@layer.overlay("macos-akd", SRC)
def build(ctx, root):
    dylib = layer.compile(SRC, root / DYLIB_REL, "-O1", "-fobjc-arc", "-dynamiclib", "-install_name", DYLIB_PATH, frameworks=("Foundation",))
    return [ios_binary.sign(dylib, identifier="com.refract.akid")]


def install(ctx):
    ctx.ssh.deploy_path(str(build(ctx)[0]), "/mnt6", uid=0, gid=0)
    ctx.ssh.sh(f"mkdir -p /mnt6/private/var/db && cat > {CONFIG} && /usr/sbin/chown 0:0 {CONFIG} && chmod 644 {CONFIG}",
               data=plistlib.dumps(identity(ctx)))
