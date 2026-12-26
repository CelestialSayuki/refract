"""iOS 14 的 checkra1n overlay：Cydia 先跑 firmware.sh，首次开机注册 Loader 图标。"""
from patches.shared.impl.rootfs import checkra1n

CYDIA = """\
        export PATH=/usr/bin:/bin:/usr/sbin:/sbin:$PATH
        sleep 30
        mount -uw /
        /usr/libexec/firmware.sh > /var/log/refract-cydia.log 2>&1 &&
            /usr/bin/dpkg --configure -a >> /var/log/refract-cydia.log 2>&1 &&
"""
LOADER_ICON = """\
if [ -d /Applications/loader.app ] && [ ! -e /private/var/.refract-loader-registered ]; then
    (
        sleep 30
        /binpack/usr/bin/uicache -p /Applications/loader.app >> /var/log/refract-checkra1n.log 2>&1 &&
            touch /private/var/.refract-loader-registered
    ) &
fi
"""


def prepare(ctx):
    return checkra1n.prepare(ctx, CYDIA, LOADER_ICON)
