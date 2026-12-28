"""14.8 首次开机时完成 Cydia 安装、登记 Loader 图标的命令，其余见 jailbreak/checkra1n/rootfs/checkra1n_bootstrap.py。"""
from patches.jailbreak.checkra1n.rootfs import checkra1n_bootstrap


class Checkra1nBootstrap(checkra1n_bootstrap.Checkra1nBootstrap):
    id = "rootfs.checkra1n_bootstrap"
    cydia_script = """\
        export PATH=/usr/bin:/bin:/usr/sbin:/sbin:$PATH
        sleep 30
        mount -uw /
        /usr/libexec/firmware.sh > /var/log/refract-cydia.log 2>&1 &&
            /usr/bin/dpkg --configure -a >> /var/log/refract-cydia.log 2>&1 &&
"""
    loader_script = """\
if [ -d /Applications/loader.app ] && [ ! -e /private/var/.refract-loader-registered ]; then
    (
        sleep 30
        /binpack/usr/bin/uicache -p /Applications/loader.app >> /var/log/refract-checkra1n.log 2>&1 &&
            touch /private/var/.refract-loader-registered
    ) &
fi
"""
