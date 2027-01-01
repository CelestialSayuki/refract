"""macOS 的 Data 卷：建 systembag，把系统卷 firmlink 目录里的内容搬进 Data，设 firmlink，装开机加载 systembag 的包装。

macOS 12 开机时 launchd 的 mount-phase-2 调 `apfs_boot_util 2`，在根卷所在卷组里找 Data 挂到
/System/Volumes/Data，firmlink 随之生效：系统卷上 /private、/Library、/Users、/usr/local… 这些目录
（清单在 usr/share/firmlinks）只是落点，内容在 Data 卷对应位置。之前各补丁（SSH、
LaunchDaemons…）都写在系统卷这些目录里，这里整体搬过去，系统卷上只留空目录，不必逐个改补丁；再把系统自带的模板拷进 Data。

顺序和 iOS 一样：加密 Data 先建 systembag（保留 BAG1，不重置 effaceable 区，见 patches/lib/keys/systembag），
再写文件。firmlink 的 fsctl 要求系统卷 role 已是 System，建卷时就设了（flow._slot_prepare_volumes）；
其余卷组字段由 rootfs.set_roles 最后写。

firmlink：支持 FSIOC_FIRMLINK_CTL 的 ramdisk 在迁移后设置。旧版 APFS（清单的 firmlinks_in_image）由主机写进 System 镜像；System 是逐个文件写的、
镜像里没有时，搬完后把卷卸下离线设（_set_raw）。

systembag 放在 Data 卷根下的 keybags/（iOS 的位置）。macOS 的 keybagd --init 是空壳，不找这里，Data 的类密钥
只能照 iOS 的路子由 systembag 提供：apfs_boot_util 改名，原位放一个脚本，先跑原程序，参数是 2 且 Data 上有
keybags/systembag.kb 时，再用 create_systembag 的 macOS 版（macos12-21G115，按 macOS DSC 的 MobileKeyBag 偏移）
--load 加载。加载器在系统卷 /usr/libexec，不在 firmlink 目录里，并入 TrustCache。
"""
import os
import re
import shutil
import stat
import sys
from pathlib import Path

from core import log
from core.apfs import RDEV, Apfs
from core.context import REPO
from core.patch import Patch
from patches.lib.keys import keep_data
from patches.system.macos12.rootfs import firmlinks, ios_binary, layer

BOOT_UTIL = "System/Library/Filesystems/apfs.fs/Contents/Resources/apfs_boot_util"
BOOT_UTIL_ORIG = BOOT_UTIL + ".refract-orig"
LOADER = "usr/libexec/refract-systembag"
# 不能写 Data：加载前类密钥还没有，在 Data 上建文件 AKS new_key 失败（e00002e2），重定向失败 sh 就不执行加载器
LOG = "/dev/console"
FIRMLINKS = "/mnt6/usr/share/firmlinks"
TEMPLATE = "/mnt6/System/Library/Templates/Data"
TOOL = "/mnt6/.refract-firmlinks"
RAW_TOOL = "/refract-firmlinks"            # 离线改盘时卷都卸了，工具放 ramdisk 上
STAGING = ".refract-incoming"
# 用户在设备上改过的，重跑时不用我们写的盖掉：launchctl disable 的结果，包括在设置里关掉的 SSH
USER_OWNED = ("/private/var/db/com.apple.xpc.launchd/disabled.plist",)
KEYS = Path(REPO) / "patches/lib/keys"
FIRMLINKS_SRC = Path(__file__).with_name("refract-firmlinks.c")

WRAPPER = f"""#!/bin/sh
# Refract：Data 挂上后加载 systembag（patches/system/macos12/rootfs/data_volume.py）
/{BOOT_UTIL_ORIG} "$@"
rc=$?
if [ "$1" = 2 ] && [ -s /System/Volumes/Data/keybags/systembag.kb ]; then
    /{LOADER} --load /System/Volumes/Data >> {LOG} 2>&1
    echo "refract-systembag rc=$?" >> {LOG}
fi
exit $rc
"""


def build_firmlinks(ctx):
    """ramdisk 上跑的 firmlink 工具（iOS 平台）。"""
    from core.iosbuild import build_macho
    from core.tools import run
    if sys.platform != "darwin":
        log.die("firmlink 工具需要在 macOS 上编译（iOS SDK 的 xattr 头）")
    output = Path(ctx.wk("macos-data/refract-firmlinks"))
    build_macho(FIRMLINKS_SRC, output, min_version="12.0", optimize="-O2")
    run(["codesign", "-s", "-", "-f", "--generate-entitlement-der", "--entitlements", str(FIRMLINKS_SRC.with_suffix(".entitlements")),
         str(output)])
    return output


def _run_firmlinks(ctx, verify_count=None):
    session = ctx.ssh
    verify = verify_count is not None
    option = " --verify" if verify else ""
    session.deploy_path(str(build_firmlinks(ctx)), TOOL)
    out = session.sh(f'chmod 755 {TOOL} && {TOOL} /mnt6{option}; rc=$?; /bin/rm -f {TOOL}; exit $rc').decode(errors="replace")
    summary = out.strip().split("\n")[-1]
    if verify:
        if not verify_count or summary != f"firmlinks: {verify_count} verified, 0 failed":
            log.die(f"System 镜像 firmlink 校验失败（预期 {verify_count} 个），没有搬动 Data：\n{out}")
    elif not re.fullmatch(r"firmlinks: [1-9]\d* set, 0 failed", summary):
        log.die(f"设 firmlink 失败：\n{out}")
    log.log(summary)


def _has_firmlinks(ctx, count):
    """旧版 APFS：System 上 count 个 firmlink 是否都已写好。一个不缺返回 True，一个都没有返回 False，缺一部分也算没有（离线那步会补齐）。"""
    session = ctx.ssh
    session.deploy_path(str(build_firmlinks(ctx)), TOOL)
    out = session.sh(f'chmod 755 {TOOL} && {TOOL} /mnt6 --verify 2>&1; /bin/rm -f {TOOL}', check=False).decode(errors="replace")
    summary = re.fullmatch(r"firmlinks: (\d+) verified, (\d+) failed", out.strip().split("\n")[-1])
    if not count or not summary or int(summary[1]) + int(summary[2]) != count:
        log.die(f"查不了 System 上的 firmlink，没有搬动 Data：\n{out}")
    return (int(summary[1]), int(summary[2])) == (count, 0)


def _set_raw(ctx, count):
    """旧版 APFS 没有设 firmlink 的 fsctl：先写占位属性，容器里的卷全卸下后直接改盘（firmlinks_raw.h），再挂回 System 核对。"""
    session, tool = ctx.ssh, str(build_firmlinks(ctx))
    session.deploy_path(tool, RAW_TOOL)
    out = session.sh(f"chmod 755 {RAW_TOOL} && {RAW_TOOL} /mnt6 --mark 2>&1", check=False).decode(errors="replace")
    if out.strip().split("\n")[-1] != f"firmlinks: {count} marked, 0 failed":
        log.die(f"firmlink 的占位属性没写全（预期 {count} 个），盘没有改：\n{out}")
    session.sync()
    Apfs(ctx).unmount_all()
    out = session.sh(f"{RAW_TOOL} --raw {RDEV} {ctx.t['mounts']['system_b']} 2>&1", check=False, timeout=900).decode(errors="replace")
    if not re.match(rf"firmlinks: {count} set, 0 failed", out.strip().split("\n")[-1]):
        log.die(f"离线设 firmlink 失败：\n{out}")
    log.log(out.strip().split("\n")[-1])
    session.sh(f"/bin/rm -f {RAW_TOOL}")
    ctx.installation.mount_system()
    _run_firmlinks(ctx, count)


def clear_firmlinks(ctx):
    """重跑 patch-rootfs 前（System 已挂好）：把设过的 firmlink 去掉，各补丁才写得进 /Library、/private、/usr/local…
    ramdisk 里 APFS 对 firmlink 目录的写入一律 EPERM。收尾时 DataVolume 把内容搬进 Data 再设回去。
    返回去掉了几个；不是 0 时 DataVolume 必须重跑，否则系统开不了机。"""
    session = ctx.ssh
    if ctx.t.get("firmlinks_in_image") or session.sh(f"test -s {FIRMLINKS} && echo yes || true").strip() != b"yes":
        return 0                                 # 前者：旧版 APFS 没有这个 fsctl，去不掉
    session.deploy_path(str(build_firmlinks(ctx)), TOOL)
    out = session.sh(f'chmod 755 {TOOL} && {TOOL} /mnt6 --clear; rc=$?; /bin/rm -f {TOOL}; exit $rc', check=False).decode(errors="replace")
    summary = re.fullmatch(r"firmlinks: (\d+) cleared, 0 failed", out.strip().split("\n")[-1])
    if not summary:
        log.die(f"去掉 firmlink 失败，没有写系统文件：\n{out}")
    return int(summary[1])


@layer.overlay("macos-data/system", *KEYS.glob("create_systembag.*"), KEYS / "systembag.py")
def build(ctx, root):
    """加载器 4K 页重签；apfs_boot_util 的包装是脚本。"""
    from patches.lib.keys.systembag import build_helper
    loader, wrapper = root / LOADER, root / BOOT_UTIL
    loader.parent.mkdir(parents=True)
    shutil.copyfile(build_helper(ctx, "macos12-21G115"), loader)
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text(WRAPPER)
    for path in (loader, wrapper):
        path.chmod(0o755)
    return [ios_binary.sign(loader, (KEYS / "create_systembag.entitlements").read_bytes(), "com.refract.systembag")]


def _move_in(ctx, source, src, dst):
    """把 src 里的东西换进 dst，旧文件换掉，不成就停，src 和旧文件都还在。

    Data 开过机、设了密码（开着 Touch ID 就有）时，ramdisk 里只有 D 级文件能写：往 /Library 这些目录里直接写会建出空文件，
    旧文件也打不开。所以先在 Data 根下备一份（调用者用 open_root 让它是 D 级），核对内容，再逐个改名换过去，级别跟着文件走。"""
    session, staging = ctx.ssh, f"{ctx.data_mount}/{STAGING}"

    def check(where, what):
        differ = session.sh(f'{TOOL} --compare "{src}" "{where}" 2>&1 || echo "rc=$?"', check=False, timeout=3600).strip()
        if differ:
            log.die(f"{source} {what}，源文件没有删：\n{differ.decode(errors='replace')}")
    # ramdisk 写不了 SIP 属性会让 cp 返回非零，成没成看下面的比对
    session.sh(f'/bin/rm -rf "{staging}"; umask 022; mkdir "{staging}" && /bin/cp -Rp "{src}/." "{staging}/" 2>/dev/null; true',
               timeout=3600)
    check(staging, "拷到 Data 的内容不一致，原来的文件没有动")
    failed = session.sh(f'{TOOL} --move "{staging}" "{dst}" 2>&1 || echo "rc=$?"', check=False, timeout=3600).strip()
    if failed:
        log.die(f"{source} 有文件没换进 Data，源文件没有删：\n{failed.decode(errors='replace')}")
    check(dst, "换进 Data 后内容不一致")
    session.sh(f'/bin/rm -rf "{staging}"')


class DataVolume(Patch):
    id = "rootfs.data_volume"
    layer = "rootfs"
    role = "finalize"
    feature = "macos"
    requires = ("rootfs.userland",)
    after = ("rootfs.finish",)
    own_bag_key = True                       # 只用自己的密钥标签：macOS 的 keybagd 不换这把密钥，不用改它
    note = "加密 Data：建 systembag，系统卷 firmlink 目录的内容搬进 Data"

    def apply(self, ctx, art=None):
        from patches.lib.keys.systembag import ensure_systembag
        installation = ctx.installation
        installation.mount_system()
        session = ctx.ssh
        manifest = session.sh(f"cat {FIRMLINKS}").decode(errors="replace")
        in_image = ctx.t.get("firmlinks_in_image")
        if in_image:
            root = ctx.mount_userland()
            if manifest != firmlinks.table(root, ctx.t):
                log.die("System 上的 firmlink 清单和镜像不一致，停止迁移 Data")
            count = len(firmlinks.image_links(root, ctx.t))
            ready = _has_firmlinks(ctx, count)
        installation.mount_data()
        ensure_systembag(ctx)
        session.deploy_path(str(build_firmlinks(ctx)), TOOL)
        session.sh(f"chmod 755 {TOOL}")
        with keep_data.open_root(ctx):
            moved = self.move(ctx, manifest)
        log.log(f"Data 卷：systembag 已建，{moved} 个 firmlink 目录的内容已搬入")

        if in_image:
            session.sh(f"/bin/rm -f {TOOL}")
            if not ready:
                _set_raw(ctx, count)
        else:
            _run_firmlinks(ctx)

        layer, _ = build(ctx)
        orig, util = f"/mnt6/{BOOT_UTIL_ORIG}", f"/mnt6/{BOOT_UTIL}"
        session.sh(f'[ -e "{orig}" ] || /bin/mv "{util}" "{orig}"')
        session.deploy_path(str(layer), "/mnt6", uid=0, gid=0)
        session.sync()
        log.log("apfs_boot_util 已包装：挂上 Data 后加载 systembag")

    def move(self, ctx, manifest):
        """把各 firmlink 目录的内容搬进 Data，返回搬了几个。"""
        session, moved = ctx.ssh, 0
        for line in manifest.splitlines():
            if not line.startswith("/") or "\t" not in line:
                continue
            source, target = line.split("\t", 1)
            src, dst = f"/mnt6{source}", f"{ctx.data_mount}/{target.strip()}"
            # 目标目录不存在时 APFS 缝 firmlink 查不到（vnode_lookupat ENOENT），空的源目录（如 /Volumes）也要建；
            # ramdisk 的 umask 是 0，属主和权限照 macOS 原版的源目录（/Users、/Applications 是 root:admin，/cores 1775）
            origin = os.path.join(ctx.mount_userland(), source.lstrip("/"))
            if not os.path.isdir(origin):           # 原版系统卷上没有落点（如 /AppleInternal），不设 firmlink
                continue
            st = os.stat(origin)
            attrs = (f'/usr/sbin/chown {st.st_uid}:{st.st_gid} "{dst}" && '
                     f'/bin/chmod {stat.S_IMODE(st.st_mode):o} "{dst}"')
            session.sh(f'umask 022; mkdir -p "{dst}" && {attrs}')
            # firmlink 设过之后，ramdisk 里 src 可能就是 dst：再搬就是把 Data 上的内容删掉。
            # 在 dst 放个标记，看 src 里有没有
            mark = ".refract-same-dir"
            where = session.sh(f'touch "{dst}/{mark}" && {{ [ -e "{src}/{mark}" ] && echo same || echo different; }}; '
                               f'/bin/rm -f "{dst}/{mark}"', check=False).strip()
            if where == b"same":
                log.log(f"{source} 已经在 Data 上")
                continue
            if where != b"different":
                log.die(f"确认不了 {source} 是不是已经在 Data 上，停止，没有搬也没有删")
            for path in USER_OWNED if ctx.keep_data else ():
                if path.startswith(source + "/"):
                    kept = f"{dst}{path[len(source):]}"
                    session.sh(f'if [ -e "{kept}" ]; then /bin/rm -f "/mnt6{path}"; fi')
            # 先搬我们写的，再用模板补上没有的（-n）：中断后重跑也不会盖掉前者。沿用原来的 Data 时不拷模板，用户改过、删掉的不动
            filled = [path for path in [src] + ([] if ctx.keep_data else [TEMPLATE + source]) if session.sh(
                f'test -d "{path}" && [ -n "$(/bin/ls -A "{path}" 2>/dev/null)" ] && echo yes || true', check=False).strip() == b"yes"]
            if not filled:
                continue
            for path in filled:
                if path == src:
                    _move_in(ctx, source, src, dst)
                    continue
                # cp -Rp 保留属主与权限；ramdisk 写不了 SIP 属性会让 cp 返回非零（由开机时 rootless-init 补），不当失败
                session.sh(f'mkdir -p "{dst}" && /bin/cp -Rpn "{path}/." "{dst}/" 2>/dev/null; true', timeout=3600)
                missing = session.sh(f'cd "{path}" && for p in * .[!.]* ..?*; do '
                                     f'{{ [ -e "$p" ] || [ -L "$p" ]; }} || continue; '
                                     f'[ -e "{dst}/$p" ] || [ -L "{dst}/$p" ] || echo "$p"; done', check=False).strip()
                if missing:
                    log.die(f"{source} 有条目没搬进 Data：\n{missing.decode(errors='replace')}")
            # cp -Rp 也会把源目录自己的属主/权限套到 dst 上。源目录（如 /Applications）不一定和原版
            # 的属性相同，会把上面的 chown/chmod 覆盖掉：权限变成 root:wheel 755，管理员在 Finder
            # 里拖不进 App。复制内容后再照原版设一次目录本身的属主和权限。
            session.sh(attrs)
            session.sh(f'cd "{src}" && for p in * .[!.]* ..?*; do {{ [ -e "$p" ] || [ -L "$p" ]; }} || continue; '
                       f'/bin/rm -rf "$p"; done', check=False, timeout=3600)
            moved += 1
            log.log(f"{source} → Data/{target.strip()}")
        return moved
