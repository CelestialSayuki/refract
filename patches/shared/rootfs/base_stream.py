"""写系统：把系统镜像写进目标 System 卷。优先排成 APFS 镜像整卷翻，不行再逐个文件写（Ramdisk.write_system）。

  - 源 dmg 要保留原始属主：macOS 用 hdiutil -owners on，Linux 用 apfs-fuse（不传 uid= / gid=）。只有 root 能读的文件由 core/rootread 处理。
  - 不能在设备上放 dmg 再复制（空间不够），从主机流式写。透明压缩的文件按原始压缩数据写（core/decmpfs），省约 1.5～2 GiB；
    REFRACT_DECMPFS=0 退回纯 tar。
  - 没写完的旧树不续传：没有完成标记就先清空，再整体写。
"""
from core import log, rootread
from core.patch import Patch, stream_skip


class BaseStream(Patch):
    id = "rootfs.base_stream"
    layer = "rootfs"
    role = "stream"
    versions = ("ios13", "ios14", "ios15")
    note = "系统镜像写进 System 卷"

    def apply(self, ctx, art=None):
        rootread.require_owner_access()
        ctx.hook("before_system_write")
        ctx.installation.mount_system()
        ssh, marker = ctx.ssh, f"/mnt6/.refract-{ctx.t['version']}-rootfs"
        if ssh.sh(f'test -f "{marker}" && echo yes || true').strip() == b"yes":
            return
        # 先确认 /mnt6 上确实是目标 System 卷
        device = f"/dev/disk0s1s{ctx.t['mounts']['system_b']}"
        ssh.sh(f'test "$(/sbin/mount | /usr/bin/grep -c "{device} on /mnt6")" -eq 1 && /bin/rm -rf /mnt6/.[!.]* /mnt6/*')
        log.log(f"写入 {ctx.t['os_version']} 系统 → s{ctx.t['mounts']['system_b']}…")
        ssh.write_system(ctx.mount_userland(), skip=stream_skip(ctx))
        ssh.ensure()
        ssh.sh(f'test -s /mnt6/sbin/launchd && touch "{marker}"')
