"""iPadOS 的 mobileactivationd + fairplayd.A2 并列搬到 macOS：向 Albert 真激活这台 iPad，不碰 macOS 自带的同名守护进程。

背景见 memory macos12-ios-activation-port：macOS apsd 自己造的激活请求被 Albert 判"未知设备"；iPadOS 的
mobileactivationd 才是这块硬件的原生激活栈（内置 FairPlay 签名，SEP 的 UCRT/BAA，设备身份密钥）。
做法（改动可控）：
  - 二进制 refract-ios-mad / refract-ios-fairplayd：iPadOS 15.8.8 的原件，依赖改成 macOS 的路径，缺的 liblockdown、
    libReverseProxyDevice、ManagedConfiguration、FindMyDevice 等用桩 dylib（ios_stubs.m）顶；
    独立出现的 Mach 服务名（com.apple.mobileactivationd、com.apple.fairplayd*）换成同长度的 com.refract.* 私有名；
  - LaunchAgent（gui/501，只在有客户端连时拉起）：SEP 引用密钥（SecKeyCreateRandomKey + AppleKeyStore）只在用户会话域里能建，
    系统域会 -26276，所以以登录用户身份运行，需要有人登录。全新安装时在设置助理的会话（uid 248）里就激活：
    激活的结果只有 apsd 用，等进了桌面再做，设置助理里登录 Apple ID 每次认证都要白等 30 秒推送令牌；
  - FairPlay 白名单看 __progname，桩库把它改回原名；MSUDataAccessor 要读 DT 的 boot-uuid / boot-objects-path（iOS 的 DT 没有），
    桩库在进程内拦截返回固定值，apticket 放系统卷对应目录（见 install）；
  - 签名并入 TrustCache，装到系统卷。
macOS 自己的 mobileactivationd 与 FairPlay 守护进程原样保留。
"""
import plistlib
import shutil
import struct
from pathlib import Path

from core.context import REPO
from patches.system.macos12.rootfs.ipados import MAC_CACHE
from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).parent / "activation/ios_stubs.m"
ACTIVATE_SRC = Path(__file__).parent / "activation/ios_activate.m"
APSID_SRC = Path(REPO) / "patches/system/macos12/rootfs/apsid.m"
ACTIVATE = "usr/libexec/refract-ios-activate"
APSID = "usr/libexec/refract-apsid.dylib"
ACTIVATE_PLIST = "System/Library/LaunchAgents/com.refract.ios.activate.plist"
APSD_WATCH_PLIST = "System/Library/LaunchDaemons/com.refract.ios.apsd-identity.plist"
# 激活私钥（能冒充这台 iPad 连 APNs）不能留在 uid 501 读得到的地方：
#   - IDENTITY_DIR 只是投递目录（归 501、700）：refract-ios-activate 必须在用户会话域里跑才拿得到钥匙串里的身份，
#     只能写到 501 能写的地方；
#   - 系统域任务 com.refract.ios.apsd-identity 监视投递目录，一有文件就用 rename 搬进 IDENTITY_ROOT
#     （root 700、文件 root 600；不跟随符号链接、拒绝硬链接），内容变了才重启 apsd；
#   - apsd 的钩子 refract-apsid.dylib（以 root 跑）只读 IDENTITY_ROOT。
# 残留风险：私钥在投递目录里停留到 launchd 触发搬运为止（通常不到 1 秒），这段时间同一用户的其他进程读得到。
IDENTITY_DIR = "private/var/db/refract-ios-identity"
IDENTITY_ROOT = "private/var/db/refract-ios-identity-root"
MOVE_SCRIPT = (
    f'src=/{IDENTITY_DIR}; dst=/{IDENTITY_ROOT}; umask 077; changed=0; '
    'mkdir -p "$dst" && /usr/sbin/chown root:wheel "$dst" && /bin/chmod 700 "$dst" || exit 1; '
    'for f in cert.der key.der; do '
    '[ -e "$src/$f" ] || [ -L "$src/$f" ] || continue; '
    '/bin/mv -f "$src/$f" "$dst/.$f.new" || continue; '
    'if [ -L "$dst/.$f.new" ] || [ ! -f "$dst/.$f.new" ] || [ "$(/usr/bin/stat -f %l "$dst/.$f.new")" != 1 ]; '
    'then /bin/rm -f "$dst/.$f.new"; continue; fi; '
    '/usr/sbin/chown -h root:wheel "$dst/.$f.new" && /bin/chmod -h 600 "$dst/.$f.new" || { /bin/rm -f "$dst/.$f.new"; continue; }; '
    'if /usr/bin/cmp -s "$dst/.$f.new" "$dst/$f"; then /bin/rm -f "$dst/.$f.new"; '
    'else /bin/mv -f "$dst/.$f.new" "$dst/$f" && changed=1; fi; '
    'done; '
    '[ "$changed" = 1 ] && /bin/launchctl kickstart -k system/com.apple.apsd; exit 0')
# 设置助理运行时 launchd 不按 RunAtLoad 拉起 agent（on-demand-only），由 root 任务 kickstart。
# 激活时状态目录和投递目录归设置助理，完了交还 501；没激活成，501 登录后照旧自己激活
SETUP_PLIST = "System/Library/LaunchDaemons/com.refract.ios.setup-activate.plist"
SETUP_SCRIPT = (
    'cd /private/var; id=/{ident}; '
    'while [ ! -e db/.AppleSetupDone ] && [ ! -e $id/.exported ]; do '
    'if /bin/launchctl print gui/248 >/dev/null 2>&1 && /usr/sbin/scutil -r albert.apple.com | /usr/bin/grep -q "^Reachable"; then '
    '/usr/sbin/chown -R 248:248 $id {dirs}; /bin/launchctl kickstart gui/248/com.refract.ios.activate; fi; '
    'sleep 5; done; '
    '/usr/sbin/chown 501:20 $id; [ -e $id/.exported ] || /usr/sbin/chown -R 501:20 {dirs}; '
    '/bin/rm -f tmp/refract-ios-*.log')
ACTIVATE_ENTITLEMENTS = plistlib.dumps({"keychain-access-groups": ["lockdown-identities"],
                                        "com.apple.private.system-keychain": True})
MAD_SRC, FPD_SRC = "usr/libexec/mobileactivationd", "usr/sbin/fairplayd.A2"
MAD, FPD = "usr/libexec/refract-ios-mad", "usr/libexec/refract-ios-fairplayd"
STUBS = "usr/libexec/refract-ios-stubs.dylib"
BOOT_OBJECTS = "A8A8A8A8-0000-4000-8000-4A3831415354"   # 与桩库里 MSUDataAccessor 拦截返回的 boot-uuid / boot-objects-path 一致
MAD_PLIST = "System/Library/LaunchAgents/com.refract.ios.activationd.plist"
FPD_PLIST = "System/Library/LaunchAgents/com.refract.ios.fairplayd.plist"
CERTS = "System/Library/PrivateFrameworks/MobileActivation.framework/Support/Certificates"   # BAA 根证书，守护进程启动时必读
STUB_LIBS = ("/usr/lib/liblockdown.dylib", "/usr/lib/libReverseProxyDevice.dylib",
             "/System/Library/PrivateFrameworks/ManagedConfiguration.framework/ManagedConfiguration",
             "/System/Library/PrivateFrameworks/FindMyDevice.framework/FindMyDevice")
# mad 自己的 Mach 服务名改成同长度的私有名（独立 C 串）；fairplayd 的两个服务名在二进制里不是明文，
# 统一由桩库拦 bootstrap_check_in / bootstrap_look_up，把 com.apple.fairplayd* 换成 com.refract.fairply*，
# macOS 自带的 mobileactivationd / fairplayd 原样不动。
MAD_NAMES = {b"com.apple.mobileactivationd": b"com.refract.ios.activationd"}
DEMOKIT = "System/Library/PrivateFrameworks/MobileStoreDemoKit.framework/MobileStoreDemoKit"
FPD_SERVICES = ("com.refract.fairply", "com.refract.fairply.versioned")
STATE_DIRS = ("mobile/Library/mad", "mobile/Library/Logs/mobileactivationd", "mobile/Media/iTunes_Control/iTunes",
              "containers/Data/System", "containers/Shared/SystemGroup")


def _agent(label, binary, argv0, services, log_name):
    """用户 501 会话域的 LaunchAgent：SEP 引用密钥只有用户会话域里 CryptoTokenKit 才能拿到端点（系统域 -26276）；
    FairPlay 内置代码按 __progname 放行调用方，所以 argv[0] 用原名、Program 给真实路径；按需启动，不常驻。"""
    return dict(Label=label, Program="/" + binary, ProgramArguments=[argv0],
                MachServices={name.decode(): True for name in services}, POSIXSpawnType="Adaptive",
                EnablePressuredExit=True, EnableTransactions=True,
                StandardErrorPath=f"/private/var/tmp/{log_name}.log", StandardOutPath=f"/private/var/tmp/{log_name}.log")


def _mac_dep(path, real):
    """iOS 依赖在 macOS 缓存里的路径；只有 Catalyst 用的 iOSSupport 里才有的（如 ManagedConfiguration）取那份。"""
    try:
        return ios_binary.mac_path(path, real, set())
    except ValueError:
        directory, name = path.rsplit("/", 1)
        candidate = f"/System/iOSSupport{directory}/Versions/A/{name}"
        if candidate in real:
            return candidate
        raise


REBIND = ("_container_system_group_path_for_identifier", "_container_system_path_for_identifier",
          "_SecItemCopyMatching", "_SecItemAdd", "_SecItemDelete", "_bootstrap_look_up", "_bootstrap_check_in")


def _rebind(binary, stubs_path, required=()):
    """把几条导入的"来自哪个库"改指桩库（chained fixups 导入表里的库序号），代码不动。"""
    data = bytearray(binary.read_bytes())
    ordinal = ios_binary.loads(binary).index(stubs_path) + 1
    ncmds, = struct.unpack_from("<I", data, 16)
    off, done = 32, set()
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == 0x80000034:                                  # LC_DYLD_CHAINED_FIXUPS
            dataoff, = struct.unpack_from("<I", data, off + 8)
            _, _, imports_off, symbols_off, count, fmt, _ = struct.unpack_from("<7I", data, dataoff)
            stride = {1: 4, 2: 8, 3: 16}[fmt]
            for i in range(count):
                at = dataoff + imports_off + i * stride
                word, = struct.unpack_from("<I", data, at)
                name_at = dataoff + symbols_off + (word >> 9)
                name = bytes(data[name_at:data.index(b"\0", name_at)]).decode()
                if name in REBIND:
                    struct.pack_into("<I", data, at, (word & ~0xff) | ordinal)
                    done.add(name)
        off += size
    if not set(required) <= done:
        raise ValueError(f"导入表里没找到要改指的符号：{set(required) - done}")
    binary.write_bytes(data)


def _rename_services(binary, names):
    """只改前后都是 NUL 的独立 C 串（com.apple.fairplayd.versioned 等是别的串的前缀，不动前缀）；缺哪个都不报错，
    因为 mad 与 fairplayd 用到的名字不同。返回改了几处。"""
    data = bytearray(binary.read_bytes())
    count = 0
    for old, new in names.items():
        assert len(old) == len(new)
        needle = b"\0" + old + b"\0"
        at = data.find(needle)
        while at >= 0:
            data[at + 1:at + 1 + len(new)] = new
            count += 1
            at = data.find(needle, at + 1)
    binary.write_bytes(data)
    return count


@layer.overlay("macos-iosact", SRC, ACTIVATE_SRC, APSID_SRC)
def build(ctx, root):
    from core import log
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    ipad, mac = Path(ctx.mount_rootfs(ctx.t["gpu_source"])), Path(ctx.mount_userland())
    system = ("Foundation", "Security")
    stubs = layer.compile(SRC, root / STUBS, "-O1", "-dynamiclib", "-install_name", "/" + STUBS, frameworks=system)
    hashes = [ios_binary.sign(stubs, identifier="com.refract.ios-stubs")]
    # (源, 目标, 服务名改写, 必须改指桩库的导入, 签名标识)
    mad_need = tuple(n for n in REBIND if n not in ("_bootstrap_check_in",))
    fpd_need = ("_bootstrap_check_in", "_bootstrap_look_up", "_container_system_path_for_identifier")
    jobs = ((MAD_SRC, MAD, MAD_NAMES, mad_need, "com.apple.mobileactivationd"),
            (FPD_SRC, FPD, {}, fpd_need, "com.apple.fairplayd"))
    with CacheIndex(mac / MAC_CACHE) as target:
        real = set(target.images)
        for src, dst, names, required, identifier in jobs:
            binary = root / dst
            shutil.copy2(ipad / src, binary)
            binary.chmod(0o755)
            mapping = {dep: "/" + STUBS if dep in STUB_LIBS else _mac_dep(dep, real) for dep in ios_binary.loads(binary)}
            entitlements = ios_binary.entitlements(ipad / src)
            ios_binary.retarget(binary, mapping)
            if "/" + STUBS in ios_binary.loads(binary):
                _rebind(binary, "/" + STUBS, required)
            if names and not _rename_services(binary, names):
                raise ValueError(f"{src} 里没找到要改的服务名")
            binary.chmod(0o755)
            hashes.append(ios_binary.sign(binary, entitlements, identifier=identifier))
    layer.compile(ACTIVATE_SRC, root / ACTIVATE, "-O1", "-fobjc-arc", frameworks=system)
    layer.compile(APSID_SRC, root / APSID, "-O1", "-fobjc-arc", "-dynamiclib", "-install_name", "/" + APSID, frameworks=system)
    hashes.append(ios_binary.sign(root / ACTIVATE, ACTIVATE_ENTITLEMENTS, identifier="com.refract.ios-activate"))
    hashes.append(ios_binary.sign(root / APSID, identifier="com.refract.apsid"))
    (root / MAD_PLIST).parent.mkdir(parents=True)
    (root / ACTIVATE_PLIST).write_bytes(plistlib.dumps(dict(
        Label="com.refract.ios.activate", Program="/" + ACTIVATE, RunAtLoad=True, LimitLoadToSessionType="Aqua",
        KeepAlive={"SuccessfulExit": False}, ThrottleInterval=60,       # 没网等原因失败就隔一分钟再试，成功后不再跑
        StandardErrorPath="/private/var/tmp/refract-ios-activate.log")))
    (root / APSD_WATCH_PLIST).parent.mkdir(parents=True, exist_ok=True)
    (root / APSD_WATCH_PLIST).write_bytes(plistlib.dumps(dict(            # 投递目录有文件就搬进 root 专用目录，内容变了才重启 apsd
        Label="com.refract.ios.apsd-identity", WatchPaths=["/" + IDENTITY_DIR], RunAtLoad=True,
        ProgramArguments=["/bin/sh", "-c", MOVE_SCRIPT])))
    (root / SETUP_PLIST).write_bytes(plistlib.dumps(dict(
        Label="com.refract.ios.setup-activate", RunAtLoad=True,
        ProgramArguments=["/bin/sh", "-c", SETUP_SCRIPT.format(ident=IDENTITY_DIR, dirs=" ".join(STATE_DIRS))])))
    (root / MAD_PLIST).write_bytes(plistlib.dumps(_agent(
        "com.refract.ios.activationd", MAD, "mobileactivationd", [b"com.refract.ios.activationd"], "refract-ios-mad")))
    (root / FPD_PLIST).write_bytes(plistlib.dumps(_agent(
        "com.refract.ios.fairplayd", FPD, "fairplayd.A2", list(map(str.encode, FPD_SERVICES)), "refract-ios-fairplayd")))
    shutil.copytree(ipad / CERTS, root / CERTS)
    (root / DEMOKIT).parent.mkdir(parents=True)          # mad 软链接加载演示机框架：指向桩库里的同名类
    (root / DEMOKIT).symlink_to("/" + STUBS)
    lockdown = root / "System/Library/Lockdown"           # 激活记录验证用的 iPhone CA（macOS 没有这个目录）
    lockdown.mkdir(parents=True)
    for name in ("iPhoneCA.pem", "iPhoneDeviceCA.pem"):
        shutil.copy2(ipad / "System/Library/Lockdown" / name, lockdown / name)
    log.log(f"iOS 激活守护进程层：桩库 {hashes[0]} / mobileactivationd {hashes[1]} / fairplayd {hashes[2]} / activate {hashes[3]} / apsid {hashes[4]}")
    return hashes


def install(ctx):
    layer, _ = build(ctx)
    ctx.ssh.deploy_layer(layer)
    # 守护进程在用户域里跑：SEP 引用密钥只在用户会话域里能建，所以状态目录归 501（设置助理里激活时临时归 248）
    dirs = " ".join(f"/mnt6/private/var/{d}" for d in STATE_DIRS)
    ctx.ssh.sh(f"umask 022; mkdir -p {dirs} && /usr/sbin/chown -R 501:20 {dirs}")
    ident = f"/mnt6/{IDENTITY_DIR}"                    # 投递目录：501 写，root 任务立即搬走
    ctx.ssh.sh(f"umask 022; mkdir -p {ident} && /usr/sbin/chown 501:20 {ident} && chmod 700 {ident}")
    ident_root = f"/mnt6/{IDENTITY_ROOT}"              # 私钥的落点：只有 root 能读（apsd 钩子以 root 读）
    ctx.ssh.sh(f"umask 022; mkdir -p {ident_root} && /usr/sbin/chown 0:0 {ident_root} && chmod 700 {ident_root}")
    # 旧版直接把 key.der/cert.der 留在投递目录里：搬走由开机时 RunAtLoad 的同一任务完成
    # MSUDataAccessor 按 DT 的 boot-objects-path 找 apticket；Preboot 不挂载，票据放在系统卷里的同名目录
    caches = f"/mnt6/System/Volumes/Preboot/{BOOT_OBJECTS}/System/Library/Caches"
    ctx.ssh.sh(f"mkdir -p {caches}")
    ctx.ssh.deploy_path(ctx.im4m(), f"{caches}/apticket.der")
    ctx.ssh.sh(f"/usr/sbin/chown 0:0 {caches}/apticket.der && chmod 644 {caches}/apticket.der")


class IosActivation(layer.Layer):
    id = "rootfs.ios_activation"
    note = "iPadOS 15.8.8 的 mobileactivationd 并列改名搬来（com.refract.ios.activationd，按需启动）"

    build = staticmethod(build)

    def apply(self, ctx, art=None):
        ctx.installation.mount_system()
        install(ctx)
        ctx.ssh.sync()
