"""macOS 的 Data 卷：建 systembag，把系统卷 firmlink 目录里的内容搬进 Data，设 firmlink，装开机加载 systembag 的包装。

macOS 12 开机时 launchd 的 mount-phase-2 调 apfs_boot_util，在根卷所在卷组里找 Data 挂到
/System/Volumes/Data，firmlink 随之生效：系统卷上 /private、/Library、/Users、/usr/local… 这些目录
（清单在 usr/share/firmlinks）只是落点，内容在 Data 卷对应位置。之前各补丁（firstboot 铺的模板、
SSH、LaunchDaemons…）都写在系统卷这些目录里，这里整体搬过去，系统卷上只留空目录，不必逐个改补丁。

顺序和 iOS 一样：加密 Data 先建 systembag（保留 BAG1，不重置 effaceable 区，见 patches/lib/keys/systembag），
再写文件。systembag 放在 Data 卷根下的 keybags/（iOS 的位置，macOS keybagd 不找这里），开机时由
apfs_boot_util 的包装在挂上 Data 后加载（impl/rootfs/data_volume）。firmlink 的 fsctl 要求系统卷 role 已是
System，建卷时就设了（flow._slot_prepare_volumes）；其余卷组字段由 rootfs.set_roles 最后写。
"""
import os
import stat

from core import log
from core.patch import Patch

FIRMLINKS = "/mnt6/usr/share/firmlinks"
TOOL = "/mnt6/.refract-firmlinks"


class MacosData(Patch):
    id = "rootfs.macos_data"
    layer = "rootfs"
    role = "finalize"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    after = ("rootfs.finish",)
    own_bag_key = True                       # 只用自己的密钥标签：macOS 的 keybagd 不换这把密钥，不用改它
    note = "加密 Data：建 systembag，系统卷 firmlink 目录的内容搬进 Data"

    def apply(self, ctx, art=None):
        from patches.lib.keys.systembag import ensure_systembag
        from patches.system.macos12.impl.rootfs import data_volume
        installation = ctx.installation
        installation.mount_system()
        installation.mount_data()
        session = ctx.ssh
        ensure_systembag(ctx)
        # --keep-data：/private 下的这些文件是用户/设备配置，必须随 Data 原样留住。
        # /private 的 firmlink 目录会被 cp -Rp 搬移（系统卷同名文件会覆盖 Data 上的内容），
        # 设备上的 stat 未必把 /mnt6/private 与 /mnt7/private 认成同一目录；先读回，搬完原样写回。
        backup = b""
        if getattr(ctx, "keep_data", False):
            paths = [p for p in ("private/etc/sudoers", "private/etc/sudoers.d",
                                 "private/var/db/dslocal/nodes/Default", "private/var/db/.AppleSetupDone")
                     if session.sh(f'test -e "/mnt7/{p}" && echo yes || true',
                                   check=False).strip() == b"yes"]
            if paths:
                try:
                    backup = session.read_tar("-C /mnt7 " + " ".join(paths))
                except Exception as exc:
                    log.warn(f"--keep-data：读不出 Data 上的配置，跳过恢复：{exc}")
                    backup = b""
                if backup:
                    log.log("--keep-data：已读出 Data 上的可恢复配置，搬移后恢复")
        moved = 0
        private_moved = False
        for line in session.sh(f"cat {FIRMLINKS}").decode(errors="replace").splitlines():
            if not line.startswith("/") or "\t" not in line:
                continue
            source, target = line.split("\t", 1)
            src, dst = f"/mnt6{source}", f"/mnt7/{target.strip()}"
            # 目标目录不存在时 APFS 缝 firmlink 查不到（vnode_lookupat ENOENT），空的源目录（如 /Volumes）也要建；
            # ramdisk 的 umask 是 0，属主和权限照 macOS 原版的源目录（/Users、/Applications 是 root:admin，/cores 1775）
            origin = os.path.join(ctx.mount_userland(), source.lstrip("/"))
            if not os.path.isdir(origin):           # 原版系统卷上没有落点（如 /AppleInternal），不设 firmlink
                continue
            st = os.stat(origin)
            session.sh(f'umask 022; mkdir -p "{dst}" && '
                       f'(/usr/sbin/chown {st.st_uid}:{st.st_gid} "{dst}" 2>/dev/null || true) && '
                       f'/bin/chmod {stat.S_IMODE(st.st_mode):o} "{dst}"')
            # 在删除源内容前，用标记文件确认 src 与 dst 不是同一目录（firmlink 已生效时
            # 设备的 stat 两侧可能不一致；依赖 stat 会误判并把 Data 连同 /Users、/Library
            # 等一起 rm -rf 清空）。标记触到 dst 却在 src 也能看到，说明是同一个目录。
            state = session.sh(f'm="{dst}/.refract-same-dir"; touch "$m" 2>/dev/null; '
                               f'if [ ! -e "$m" ]; then echo error; '
                               f'elif [ -e "{src}/.refract-same-dir" ]; then echo same; else echo different; fi; '
                               f'/bin/rm -f "$m"', check=False).strip()
            if state == b"same":
                log.log(f"{source} 已指向 Data（标记互相可见），跳过搬移")
                continue
            if state != b"different":
                log.die(f"无法确认 {source} 是否已指向 Data，中止，不删除任何内容：{state.decode(errors='replace') or '(空)'}")
            if session.sh(f'test -d "{src}" && [ -n "$(/bin/ls -A "{src}" 2>/dev/null)" ] && echo yes || true',
                          check=False).strip() != b"yes":
                continue
            # cp -Rp 保留属主与权限；ramdisk 写不了 SIP 属性会让 cp 返回非零（由开机时 rootless-init 补），不当失败
            session.sh(f'mkdir -p "{dst}" && /bin/cp -Rp "{src}/." "{dst}/" 2>/dev/null; true', timeout=3600)
            if source == "/private":
                private_moved = True
            missing = session.sh(f'cd "{src}" && for p in * .[!.]* ..?*; do '
                                 f'{{ [ -e "$p" ] || [ -L "$p" ]; }} || continue; '
                                 f'[ -e "{dst}/$p" ] || [ -L "{dst}/$p" ] || echo "$p"; done', check=False).strip()
            if missing:
                log.die(f"{source} 有条目没搬进 Data：\n{missing.decode(errors='replace')}")
            session.sh(f'cd "{src}" && for p in * .[!.]* ..?*; do {{ [ -e "$p" ] || [ -L "$p" ]; }} || continue; '
                       f'/bin/rm -rf "$p"; done', check=False, timeout=3600)
            moved += 1
            log.log(f"{source} → Data/{target.strip()}")
        if backup and private_moved:
            session.sh("umask 022; mkdir -p /mnt7/private/etc")
            session.deploy_tar_bytes(backup, "/mnt7")
            log.log("--keep-data：Data 上的 sudoers 配置已恢复")
        log.log(f"Data 卷：systembag 已建，{moved} 个 firmlink 目录的内容已搬入")

        session.deploy_path(str(data_volume.build_firmlinks(ctx)), TOOL)
        out = session.sh(f'chmod 755 {TOOL} && {TOOL} /mnt6; rc=$?; /bin/rm -f {TOOL}; exit $rc',
                         check=False).decode(errors="replace")
        if "0 failed" not in out:
            log.die(f"设 firmlink 失败：\n{out}")
        log.log(out.strip().splitlines()[-1])

        layer, _ = data_volume.build(ctx)
        orig, util = f"/mnt6/{data_volume.BOOT_UTIL_ORIG}", f"/mnt6/{data_volume.BOOT_UTIL}"
        session.sh(f'[ -e "{orig}" ] || /bin/mv "{util}" "{orig}"')
        session.deploy_path(str(layer), "/mnt6", uid=0, gid=0)
        session.sync()
        log.log("apfs_boot_util 已包装：挂上 Data 后加载 systembag")
