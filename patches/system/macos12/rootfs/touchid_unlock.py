"""锁屏和切换用户时不锁用户钥匙包，Touch ID 才能解锁。

loginwindow 的 -[LWKeybagSupport lockKeybagForScreenLock:] 在锁屏时调 MKBLockDeviceNow/MKBLockDevice(NULL)，
把用户 501 的钥匙包锁掉。Touch ID 匹配成功后 loginwindow 走 PAM（pam_localauthentication → pam_aks），
pam_aks 起 LocalAuthentication 的 lastatus 查钥匙包状态：锁着就退出码 1，PAM_AUTH_ERR（9），界面报"密码错误"。
真 Mac 的 sepOS 匹配成功会直接在 SEP 里解开用户包；A8X 的 iOS sepOS 只会解设备包，解不开 macOS 按用户建的包，
所以锁了就只能输密码。切换用户时 -[LWKeybagSupport lockKeybagForOffConsole] 也会锁，回来时一样只能输密码。
这里把三处 MKBLock 调用换成"返回 0（成功）"，不再锁钥匙包。

代价（设计如此）：锁屏后用户包仍是解开的，设备包口令又明文存在 /private/var/db/refract-kbtoken，
checkm8 设备的启动链也无法保护，拿到设备的人能读出 Data——这台机器的 macOS 不提供数据静态保护。

手指抬得快：指纹匹配后 45–80 毫秒（忙时 1 秒）PAM 才核对授权，那时手指已离开传感器就被 iOS 的 sepOS 拒绝。
给 loginwindow 插一条弱依赖 unlockfix.dylib（touchid/unlockfix.m，由 touchid_enroll 构建安装），
收到匹配事件就先做同样的核对。

认出但没拿到授权：授权对话框里手指抬得更快时，SEP 报匹配却不给授权，对话框当成功关掉，实际什么也没解开。
给 MechTouchId.bundle 插弱依赖 retryfix.dylib，当成没认出来：对话框晃一下，继续等手指。
登录窗口和授权对话框随后的核对来得晚，同一个 dylib 里的 lateauth.m 处理。
"""
import struct

from patches.system.macos12.rootfs import ios_binary

BASE = 0x100000000
UNLOCKFIX_PATH = "/usr/libexec/unlockfix.dylib"
RETRYFIX_PATH = "/usr/libexec/retryfix.dylib"
SITES = (
    (0x1000648D4, 0x940169BF, 0x52800000),   # 切走会话（lockKeybagForOffConsole）：bl _MKBLockDevice → mov w0, #0
    (0x100064CA4, 0x940168CF, 0x52800000),   # bl _MKBLockDeviceNow → mov w0, #0
    (0x100064D50, 0x940168A0, 0x52800000),   # bl _MKBLockDevice → mov w0, #0
)


def loginwindow(data):
    for va, old, new in SITES:
        at = va - BASE
        if struct.unpack_from("<I", data, at)[0] != old:
            raise ValueError("loginwindow 不是 21G115 版本")
        struct.pack_into("<I", data, at, new)
    ios_binary.insert_weak_dylib(data, UNLOCKFIX_PATH, "loginwindow")


def mechanism(data):
    ios_binary.insert_weak_dylib(data, RETRYFIX_PATH, "MechTouchId")


FIXUPS = {"System/Library/CoreServices/loginwindow.app/Contents/MacOS/loginwindow": loginwindow,
          "System/Library/Frameworks/LocalAuthentication.framework/Support/MechanismPlugins/MechTouchId.bundle/Contents/MacOS/"
          "MechTouchId": mechanism}
