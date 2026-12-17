"""Touch ID 录入：让 TouchID.prefPane 用 AuthToken 替 CredentialSet（路线④）。

A8X 的 iOS sepOS 录入命令 EnrollMode(3) 的 authData 只认 type 1(AuthToken)，拒 type 0
(CredentialSet，macOS 面板默认走的 LAContext externalizedContext → 0x101)。AuthToken 得由
AKS 用登录明文现算（AppleKeyStore selector 0x26），且内核按 audit session(asid) 校验——只有
GUI 会话里的进程(面板本身、它 spawn 的子进程)才算得出，全局守护进程 biometrickitd 的 asid 不对。

做法（都在用户态，不碰 DSC/内核）：
  1. bkenrollfix.dylib 注入面板宿主(系统偏好设置)，方法交换
     -[BiometricKitUI getEnrollUIViewController:bundleName:] 拿到真实 enrollVC 类，再交换它的
     setProperty:forKey:：见 key==@"credset" 时从 enrollVC.delegate(=持明文 ctp 的 controller)
     取登录明文，spawn refract-bktok 生成 16 字节 AuthToken，改成 setProperty:token forKey:@"authtoken"。
     BKUI 的 _startEnroll 见 credset 空、authtoken 有值 → 走 BKOptionEnrollWithAuthToken。
  2. refract-bktok：已签 keystore.auth-token 的小工具，stdin 读明文、stdout 出令牌；
     面板在 GUI 会话里 spawn 它，继承正确的 asid。
  3. refract-kbtoken + LaunchDaemon com.refract.kbtoken：开机后给 SEP 里的设备钥匙包设随机口令（只在 SEP 内存），之后常驻看门狗：令牌丢了自动补发，锁定在用户用密码解锁后复位。
     A8X 的 iOS sepOS 只有设备包有口令才发 Touch ID 解锁令牌，否则匹配时 SEP 报 FingerOnTokenExpired。
     配套：biometrickit.py 把 GetSKSLockState 固定成 0x208（客户端侧不报锁定）、touchid_unlock.py 让
     锁屏不锁用户钥匙包（匹配成功后 pam_aks 的 lastatus 要求包是解开的；A8X 的 SEP 解不开 macOS 的用户包）。
  4. 给 TouchID.prefPane 的 arm64e 切片插一条弱依赖 LC_LOAD_WEAK_DYLIB 指向该 dylib（弱：dylib
     缺失时面板照常打开，只是不改写，不至于打不开面板）。这步是 userland 的 FIXUP。

两个新二进制编纯 arm64（宿主经 as_arm64_process 实际按 arm64 进程跑，纯 arm64 无 PAC 指令、架构精确
匹配，免去 arm64e.rewrite）；并入 TrustCache、装到系统卷 /usr/libexec，随收尾部署。
相关：[[macos12-touchid]]、biometrickit.py（EnrollMode/SU 那层）。
"""
import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path

from core.context import REPO
from patches.system.macos12.impl.rootfs import ios_binary

SRC_DIR = Path(REPO) / "tools/touchid_enroll"
DYLIB_PATH = "/usr/libexec/bkenrollfix.dylib"          # 面板弱依赖指向这里，dylib 的 install_name 也用它
BKTOK_PATH = "/usr/libexec/refract-bktok"              # 与 bkenrollfix.m 里的 kBktokPath 一致
DYLIB_REL = "usr/libexec/bkenrollfix.dylib"
BKTOK_REL = "usr/libexec/refract-bktok"
PREFPANE_REL = ("System/Library/PreferencePanes/TouchID.prefPane/Contents/MacOS/TouchID")

BKTOK_ENT = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
             b'<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
             b'"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
             b'<plist version="1.0"><dict>'
             b'<key>com.apple.keystore.auth-token</key><true/>'
             b'<key>com.apple.keystore.device</key><true/>'
             b'<key>com.apple.security.iokit-user-client-class</key>'
             b'<array><string>AppleKeyStoreUserClient</string></array>'
             b'</dict></plist>\n')

KBTOKEN_REL = "usr/libexec/refract-kbtoken"
KBTOKEN_ENT = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
               b'<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
               b'"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
               b'<plist version="1.0"><dict>'
               b'<key>com.apple.keystore.device</key><true/>'
               b'<key>com.apple.security.iokit-user-client-class</key>'
               b'<array><string>AppleKeyStoreUserClient</string><string>AppleBiometricServicesUserClient</string></array>'
               b'</dict></plist>\n')
KBTOKEN_PLIST = "/mnt6/Library/LaunchDaemons/com.refract.kbtoken.plist"
KBTOKEN_DAEMON = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                  '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                  '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                  '<plist version="1.0"><dict>'
                  '<key>Label</key><string>com.refract.kbtoken</string>'
                  '<key>ProgramArguments</key><array><string>/usr/libexec/refract-kbtoken</string></array>'
                  '<key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>5</integer>'
                  '</dict></plist>\n')

def insert_load_dylib(data):
    """FIXUP：给（已取 arm64e 薄切片的）TouchID 插一条弱依赖，指向 bkenrollfix.dylib。"""
    ios_binary.insert_weak_dylib(data, DYLIB_PATH, "TouchID")


FIXUPS = {PREFPANE_REL: insert_load_dylib}


def _sdk():
    return subprocess.run(["xcrun", "--sdk", "macosx", "--show-sdk-path"],
                          check=True, capture_output=True, text=True).stdout.strip()


def build(ctx):
    """返回 (覆盖系统卷的目录, [cdhash])；按源码+本文件哈希缓存。"""
    from core import log
    root = Path(ctx.wk("macos-touchid/layer"))
    report = root.parent / "layer.json"
    srcs = sorted(SRC_DIR.glob("*.c")) + sorted(SRC_DIR.glob("*.m"))
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in srcs) +
                            Path(__file__).read_bytes()).hexdigest()
    if root.exists() and report.exists() and json.loads(report.read_text())["src"] == digest:
        return root, json.loads(report.read_text())["cdhashes"]
    if root.exists():
        shutil.rmtree(root)
    sdk = _sdk()
    bktok = root / BKTOK_REL
    dylib = root / DYLIB_REL
    bktok.parent.mkdir(parents=True)
    common = ["clang", "-isysroot", sdk, "-arch", "arm64", "-mmacosx-version-min=12.0", "-O1"]
    subprocess.run([*common, str(SRC_DIR / "bktok.c"), "-framework", "IOKit",
                    "-o", str(bktok)], check=True)
    subprocess.run([*common, "-fobjc-arc", "-dynamiclib", "-install_name", DYLIB_PATH,
                    str(SRC_DIR / "bkenrollfix.m"), "-framework", "Foundation",
                    "-o", str(dylib)], check=True)
    kbtoken = root / KBTOKEN_REL
    subprocess.run([*common, str(SRC_DIR / "kbtoken.c"), "-framework", "IOKit", "-framework", "CoreFoundation", "-o", str(kbtoken)], check=True)
    bktok.chmod(0o755)
    dylib.chmod(0o755)
    kbtoken.chmod(0o755)
    cdhashes = [ios_binary.sign(bktok, entitlements=BKTOK_ENT, identifier="com.refract.bktok"),
                ios_binary.sign(dylib, identifier="com.refract.bkenrollfix"),
                ios_binary.sign(kbtoken, entitlements=KBTOKEN_ENT, identifier="com.refract.kbtoken")]
    for d in [root, *(p for p in root.rglob("*") if p.is_dir())]:
        d.chmod(0o755)
    report.write_text(json.dumps({"src": digest, "cdhashes": cdhashes}) + "\n")
    log.log(f"Touch ID 录入层：bktok {cdhashes[0]} / dylib {cdhashes[1]} / kbtoken {cdhashes[2]}")
    return root, cdhashes


def cdhashes(ctx):
    """信任缓存用：[(cdhash, 类型)]。"""
    return [(h, 2) for h in build(ctx)[1]]


def install(ctx):
    layer, _ = build(ctx)
    ctx.ssh.deploy_path(str(layer), "/mnt6", uid=0, gid=0)
    ctx.ssh.sh(f"mkdir -p /mnt6/Library/LaunchDaemons && cat > {KBTOKEN_PLIST} && "
               f"/usr/sbin/chown 0:0 {KBTOKEN_PLIST} && chmod 644 {KBTOKEN_PLIST}",
               data=KBTOKEN_DAEMON.encode())
