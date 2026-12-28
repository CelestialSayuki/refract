"""13.7 首次开机时完成 Cydia 安装的命令，其余见 jailbreak/checkra1n/rootfs/checkra1n_bootstrap.py。"""
from patches.jailbreak.checkra1n.rootfs import checkra1n_bootstrap


class Checkra1nBootstrap(checkra1n_bootstrap.Checkra1nBootstrap):
    id = "rootfs.checkra1n_bootstrap"
    cydia_script = """\
        export PATH=/usr/bin:/bin:/usr/sbin:/sbin:$PATH
        sleep 30
        mount -uw /
        # Data 是独立卷，包里 /private/var 的内容不会进来，补 dpkg/apt 要用的；Cydia 以 mobile 运行，得能读。
        umask 022
        mkdir -p /private/var/lib/apt/lists/partial /private/var/lib/apt/periodic /private/var/lib/cydia
        mkdir -p /private/var/cache/apt/archives/partial /private/var/log/apt /private/var/log/dpkg /private/var/backups
        mkdir -p /private/var/mobile/Library/Caches/com.saurik.Cydia/lists
        chown -R mobile:mobile /private/var/mobile/Library/Caches/com.saurik.Cydia
        [ -e /private/var/lib/dpkg ] || ln -s /Library/dpkg /private/var/lib/dpkg
        # 先登记虚拟包 firmware，多数包依赖它
        /usr/libexec/firmware.sh > /var/log/refract-cydia.log 2>&1 &&
            /usr/bin/dpkg --configure -a >> /var/log/refract-cydia.log 2>&1 &&
"""
