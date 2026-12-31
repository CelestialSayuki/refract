"""每个用户首次登录时设一次的默认值：LaunchAgent com.refract.firstlogin-defaults。

现在只有一项：关掉滚轮式滚动加速。触摸滚动经过它以后，划得稍快内容就飞出去。做完在用户域 com.refract.firstlogin 记一笔，
用户之后自己改了不会再被改回；要重新设：defaults delete com.refract.firstlogin。
"""
import plistlib

from patches.system.macos12.rootfs import layer

SCRIPT = "usr/libexec/refract-firstlogin-defaults"
PLIST = "System/Library/LaunchAgents/com.refract.firstlogin-defaults.plist"
# 以前的精简后台服务（现在在 Refract.app 的“后台服务”页）
OBSOLETE = ("usr/libexec/refract-trim", "System/Library/LaunchDaemons/com.refract.trim.plist")

FIRSTLOGIN_SH = r"""#!/bin/sh
PATH=/usr/bin:/bin:/usr/sbin:/sbin
DOMAIN=com.refract.firstlogin
[ "$(id -u)" -ge 501 ] || exit 0              # _mbsetupuser 等系统账户不碰
[ "$(defaults read $DOMAIN ScrollAccel 2>/dev/null)" = 1 ] && exit 0
defaults write -g com.apple.scrollwheel.scaling -float -1 && defaults write $DOMAIN ScrollAccel -bool true &&
  logger -t refract-firstlogin "滚动加速：已关（下次登录生效）"
"""
JOB = dict(Label="com.refract.firstlogin-defaults", ProgramArguments=["/bin/sh", "/" + SCRIPT], RunAtLoad=True,
           ProcessType="Background", LimitLoadToSessionType=["Aqua"])


@layer.overlay("macos-first-login")
def build(ctx, root):
    for path, data, mode in ((SCRIPT, FIRSTLOGIN_SH.encode(), 0o755), (PLIST, plistlib.dumps(JOB), 0o644)):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
        (root / path).chmod(mode)
    return []


class FirstLogin(layer.Layer):
    id = "rootfs.first_login"
    note = "每个用户首次登录时关掉滚轮式滚动加速（触摸滚动才跟手）"

    build = staticmethod(build)

    def remove(self, ctx):
        return OBSOLETE
