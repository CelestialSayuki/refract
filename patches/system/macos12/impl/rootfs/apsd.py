"""apsd 的推送客户端身份改用 iPad 的激活身份（有身份文件时）。

macOS apsd 自己拼 ActivationInfoXML 向 Albert 申请推送证书（deviceActivation?device=MacOS），服务器回"未知设备"
（序列号是 iPad 的，不是 Mac），证书状态一直 Failed，akd 登录要等满 30 秒 APS 令牌超时。
iPadOS 的 mobileactivationd 激活出的设备身份（Apple iPhone Device CA 签发，钥匙串组 lockdown-identities）是这块硬件的原生推送身份，
APNs 认它。做法：
  1. refract-apsid.dylib（tools/apsd_identity/apsid.m）：只在 apsd 进程里把管理器/信使取身份的几处换成
     /private/var/db/refract-ios-identity/{cert,key}.der 建出的身份；文件不存在就什么都不改；
  2. apsd 的 arm64e 切片插一条弱依赖指向 /usr/libexec/refract-apsid.dylib（FIXUP，dylib 缺失时 apsd 照常起）；
  3. dylib 由设备层（device/t7001/macos12 的 ios_activation）编译、并入 TrustCache、装到系统卷；身份文件由 refract-ios-activate 导出。
纯 arm64 的 dylib。相关：[[macos12-apsd-albert-reject]]。
"""
from patches.system.macos12.impl.rootfs import ios_binary

DYLIB_PATH = "/usr/libexec/refract-apsid.dylib"


def apsd(data):
    ios_binary.insert_weak_dylib(data, DYLIB_PATH, "apsd")


FIXUPS = {"System/Library/PrivateFrameworks/ApplePushService.framework/apsd": apsd}
