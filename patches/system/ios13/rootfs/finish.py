# -*- coding: utf-8 -*-
"""rootfs 收尾：var→DataB、xarts/preboot、SEP 固件、keybags。

移植自 install_ios13.sh cmd_finish。各步踩坑：
  - private/var → DataB(s5)：iOS13 的 /private/var 在独立 Data 卷。
  - SEP 固件：从 iOS12 s1 拷个性化 sep-firmware.img4（与 IM4M 自签逐字节一致），
    iOS13 用户态自行加载；缺了 data-protection 启动失败。
  - keybags 来自越狱 iOS12（ramdisk 挂不了加密 s2）。
  - 远端 tar 后不接 | head；设备端 tar --numeric-owner。
"""
import os

from core import log
from core import target
from core.patch import Patch
from patches.lib.keys import keep_data
from patches.lib.keys.systembag import (
    DataBCleanupError, ensure_systembag, filter_residual,
)


def install_sep_firmware(ssh):
    source = "/mnt1/usr/standalone/firmware/sep-firmware.img4"
    if ssh.sh(f'test -s "{source}" && echo yes || true').strip() == b"yes":
        ssh.sh(f'/bin/cp -a "{source}" /mnt6/usr/standalone/firmware/')
        return
    staged = "/mnt6/.refract-sep-firmware.img4"
    if ssh.sh(f'test -s "{staged}" && echo yes || true').strip() == b"yes":
        ssh.sh(f'/bin/cp "{staged}" /mnt6/usr/standalone/firmware/sep-firmware.img4 && '
               f'rm -f "{staged}"')
        return
    if ssh.sh("test -s /mnt6/usr/standalone/firmware/sep-firmware.img4 && echo yes || true").strip() == b"yes":
        return
    log.die("找不到可安装的 SEP firmware IMG4（原系统和 SystemB 均缺失）")


class RootfsFinish(Patch):
    id = "rootfs.finish"
    layer = "rootfs"
    role = "finalize"
    feature = "core"
    scope = "version"
    requires = ("rootfs.base_stream",)
    note = "var→DataB / SEP固件 / keybags 等收尾"

    @staticmethod
    def _clean_data_b(ssh, data):
        """清空 DataB 顶层内容，但原地保留 keybags（含 systembag.kb）。

        之前失败的写入会在 DataB 留下带保护类/flags 的残留；普通 mount 下
        rm -rf 可能静默跳过它们，后续 tar 再写同名路径就报 EPERM。这里先尽力
        清 flags，再删除，最后核验确实只剩 keybags，避免把残留带进流式写入。
        """
        entries = (f'for p in {data}/.[!.]* {data}/..?* {data}/*; do '
                   '{ [ -e "$p" ] || [ -L "$p" ]; } || continue; '
                   f'[ "$p" = {data}/keybags ] || ')
        ssh.sh('if command -v chgflags >/dev/null 2>&1; then '
               + entries + 'chgflags -R nouchg,noschg "$p" 2>/dev/null || true; done; fi')
        # rm 遇到受保护残留会非 0 退出，交给 filter_residual 判定
        ssh.sh(entries + '/bin/rm -rf "$p"; done', check=False)
        leftover = filter_residual(ssh, ssh.sh(entries + 'echo "$p"; done', check=False))
        if leftover:
            raise DataBCleanupError("DataB 清理后仍有残留，拒绝继续写入:\n" + leftover)

    def apply(self, ctx, art=None):
        ssh, data = ctx.ssh, ctx.data_mount
        encrypted = ctx.t.get("data_protection") == "encrypted"
        keybags = None if encrypted else os.path.join(target.generation_dir(), "keybags.tar")

        ssh.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        data_b = ctx.t["mounts"]["data_b"]
        if not ctx.donor_dir:
            ssh.mount(ctx.t["mounts"]["native"], "/mnt1", ro=True)

        def finish_encrypted():
            # ensure_systembag 已在当前 ramdisk 会话里重建并发布 systembag，
            # 并完成 protect 挂载下的写入预检。不要再卸载/重挂：卷映射依赖
            # 这次挂载的 APFS cookie，重挂后容易回到 EPERM。
            ensure_systembag(ctx, force=True)
            log.log("清理 DataB（保留 keybags）…")
            self._clean_data_b(ssh, data)

        try:
            if ctx.keep_data:
                ctx.installation.mount_data()
                if encrypted:
                    ensure_systembag(ctx)
            elif encrypted:
                finish_encrypted()
            else:
                ssh.mount(data_b, data)
                self._clean_data_b(ssh, data)
        except DataBCleanupError as exc:
            log.die(f"{exc}\n\n重跑 volumes（建系统卷）会重建 Data，再接着装。")

        # 早期失败能立刻定位，而不是在几万个文件后才报 EPERM。
        mount_line = ssh.sh(f'/sbin/mount | grep "on {data} " || true').decode(errors="replace").strip()
        log.log(f"DataB 写入前挂载状态: {mount_line}")
        ssh.sh(f"echo refract-write-test > {data}/.refract-write-test && "
               f"/bin/rm -f {data}/.refract-write-test")

        log.log("private/var → DataB…")
        # 设备端 cp -a 会在目的端重放 com.apple.decmpfs / UF_COMPRESSED 这类
        # Apple 压缩元数据并 EPERM；设备端 tar 又读不了这些文件。改为从主机
        # apfs-fuse 挂载点整树流式 tar：主机读到的已是透明解压后的内容，
        # tar 用 --no-xattrs 丢掉压缩元数据，同时保留属主、权限、时间和符号链接。
        # 之前的 EPERM 是 systembag 未发布到 SEP 导致的；修复后保持 protect 挂载。
        stock_var = os.path.join(ctx.mount_userland(), "private", "var")
        if ctx.keep_data:
            keep_data.merge(ctx, stock_var)
        else:
            ssh.deploy_path(stock_var, data)

        log.log("xarts / preboot 目录…")
        ssh.sh("mkdir -p /mnt6/private/xarts /mnt6/private/preboot && "
               "chmod 755 /mnt6/private/xarts /mnt6/private/preboot")

        # 以前装的把 fsck、apfs.fs 换成了 14 的，原件留在 *Backup：换回来（sbin/fsck 由 rootfs.mount_volumes 写）
        ssh.sh("cd /mnt6 && rm -f sbin/fsckBackup && cd System/Library/Filesystems && "
               "if [ -d apfs.fsBackup ]; then rm -rf apfs.fs && mv apfs.fsBackup apfs.fs; fi")

        if ctx.donor_dir:
            log.log("SEP 固件（来自 donor 快照）…")
            ssh.deploy_path(os.path.join(ctx.donor_dir, "usr/standalone/firmware/sep-firmware.img4"),
                            "/mnt6/usr/standalone/firmware/sep-firmware.img4")
        else:
            log.log("SEP 固件（来自 iOS12 s1 / staged 回退）…")
            install_sep_firmware(ssh)

        if encrypted or ctx.keep_data:
            ssh.sh(f"test -s {data}/keybags/systembag.kb")
        else:
            log.log("keybags → DataB…")
            with open(keybags, "rb") as f:
                ssh.deploy_tar_bytes(f.read(), data)

        ssh.sh("ls -ln /mnt6/sbin/fsck /mnt6/usr/standalone/firmware/sep-firmware.img4 "
               f"{data}/keybags/systembag.kb")
        ssh.sync()
        ssh.umount("/mnt1", data, "/mnt6")
        log.log("finish 完成，卷已卸载。")
