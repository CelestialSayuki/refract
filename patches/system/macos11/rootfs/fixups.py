"""macOS 11.6 用户态的定点修补：ports 的 userland_fixups 指向这里，代替 macOS 12 的那张表。"""
import plistlib

from patches.lib.userland import arm64e, macho_patch

SKIP = "/usr/bin/true"
# launchd 内嵌的开机任务表：(任务, 换成的参数)。单卷：没有 Preboot/Data 等卷要挂，根卷改成读写即可
BOOT_TASKS = {
    "mount-phase-1": [SKIP],
    "mount-phase-2": ["/sbin/mount", "-uw", "/"],
    "data-protection": [SKIP],              # 要 SEP/keybag，数据不加密
    "fsck": [SKIP],
    "fsck-safe": [SKIP],
    "bootroot": [SKIP],                     # kextcache：内核集合不在这里
    "fips": [SKIP],                         # 指令改写后 corecrypto 自检必然不符
    "rootless-init": [SKIP],                # 打上 restricted 标志后 ramdisk 就改不动系统文件了
    "EndpointSecurity": [SKIP],
}
# 服务目录：只有收尾步骤放进去的基本服务（finish.py），其余由 rootfs.startup 按次序启动
SERVICE_DIRS = ["/Library/Refract/LaunchDaemons", "/Library/LaunchDaemons"]


def launchd(data):
    start = data.find(b"<?xml", data.find(b"Darwin Bootstrapper</string>"))
    end = data.find(b"</plist>", start) + len(b"</plist>")
    plist = plistlib.loads(bytes(data[start:end]))
    for name, argv in BOOT_TASKS.items():
        task = plist["Boot"][name]
        task["Program"], task["ProgramArguments"] = argv[0], argv
    plist["Bootstrap"]["Paths"] = plist["Bootstrap"]["SafeBootPaths"] = SERVICE_DIRS
    # 长度不能变：去掉缩进换行腾地方，再用空白补齐
    new = b"".join(line.strip() for line in plistlib.dumps(plist, sort_keys=False).splitlines())
    if len(new) > end - start:
        raise ValueError(f"launchd 开机任务表放不下（{len(new)} > {end - start}）")
    data[start:end] = new.ljust(end - start)


GROUP_WAIT = 0x18bdc                    # bl dispatch_group_wait(group, FOREVER)，11.6 的 arm64e 切片偏移


def sharedfilelistd(data):
    """等 diskarbitrationd 报完磁盘才答复；这里不开它（会挂载 iOS 分区），于是点苹果菜单（“最近使用的项目”）的 App 全部卡死。不等。"""
    if data[GROUP_WAIT:GROUP_WAIT + 4] != bytes.fromhex("53110094"):
        raise ValueError("sharedfilelistd：等待处的指令对不上")
    data[GROUP_WAIT:GROUP_WAIT + 4] = bytes.fromhex("1f2003d5")


KEYCHAIN_ERROR = 0x1ebfc                # associateToWiFiNetworkUsingSystemKeychain：sxtw x25, w0（查密码失败的错误码）


def airportd(data):
    """系统钥匙串里没有这个网络的密码时，这里 Security 报的不是 errSecItemNotFound（日志见 -50）。WiFiAgent 只认
    -25300 才弹密码框，否则直接说连不上。查不到一律当没有：mov x25, #-25300。"""
    if data[KEYCHAIN_ERROR:KEYCHAIN_ERROR + 4] != bytes.fromhex("197c4093"):
        raise ValueError("airportd：错误码处的指令对不上")
    data[KEYCHAIN_ERROR:KEYCHAIN_ERROR + 4] = (0x92800000 | 0x62d3 << 5 | 25).to_bytes(4, "little")


POWERCHIME = (                          # 11.6 arm64e 切片偏移；原理见 system/macos12/rootfs/powerchime.py
    (0x9324, "ba078052", "e00314aa"),       # -[SMCClient init]：mov w26, #0x3d → mov x0, x20
    (0x9328, "bb0000b0", "fc210094"),       # adrp x27, … → bl objc_release
    (0x932C, "77db0710", "140080d2"),       # adr x23, … → mov x20, #0
    (0x9330, "1f2003d5", "2a000014"),       # nop → b 0x1000093d8（正常收尾，返回 nil）
    (0x9FBC, "682300b4", "1f2003d5"),       # cbz x8, 断言 mSMC != nil → nop
)


def powerchime(data):
    """充电提示音：没有 AppleSMC 时每次等 60 秒再断言崩掉，launchd 又拉起，没完没了。找不到就当没有 SMC，照常响。"""
    macho_patch.edit(data, POWERCHIME, "PowerChime")


def user_event_agent(data):
    """电量计插件（rootfs.gasgauge）要开 AppleHDQGasGaugeControl 的用户客户端。"""
    arm64e.add_entitlements(data, ["com.apple.gasgauge.user-access-device"])


EMPTY_EXPORTS = True                                  # 见 arm64e.threaded_to_chained
NVRAM_NODE = b"\0IODeviceTree:/options\0"             # 整个字符串；另一处是报错文字的结尾


def bluetoothd(data):
    """蓝牙的链路信息存在 NVRAM（IODeviceTree:/options）。这台的 NVRAM 和原机 iOS 共用：路径改成不存在的，读写都落空。"""
    if data.count(NVRAM_NODE) != 1:
        raise ValueError("bluetoothd：NVRAM 节点路径变化")
    at = data.index(NVRAM_NODE)
    data[at:at + len(NVRAM_NODE)] = NVRAM_NODE.replace(b"/options", b"/-ptions")


FIXUPS = {"sbin/launchd": launchd, "System/Library/CoreServices/sharedfilelistd": sharedfilelistd,
          "usr/sbin/bluetoothd": bluetoothd, "usr/libexec/airportd": airportd, "usr/libexec/UserEventAgent": user_event_agent,
          "System/Library/CoreServices/PowerChime.app/Contents/MacOS/PowerChime": powerchime}
DSC_MODULES = ()
