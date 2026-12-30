"""APFS 卷操作：建 SystemB/DataB + 事后改 apfs_role（经 ramdisk 的 dd）。

移植自 apfs_setrole.py。为什么 role 要事后改：
  newfs_apfs(libapfs) 建卷时把 System 强制放进 fs 槽位 0、Data 放进槽位 1，
  这两个槽被 iOS12 的卷占用，所以 SystemB/DataB 只能先以 role 0 建出来，
  最后直接改卷超级块的 apfs_role 字段(偏移 0x3C4)并重算 Fletcher-64。
  iOS12 的卷都是 role 0，0x1/0x40 在容器内唯一，不冲突。

所有读写都是 /dev/rdisk0s1 的 4K 原始块（raw 节点在卷挂载时仍可读写），
写前本地备份、写后读回校验。
"""
import os
import struct
import time
import shlex

from . import log

BS = 4096
RDEV = "/dev/rdisk0s1"
ROLE_OFF = 0x3C4
PREBOOT_ROLE = 0x10
NAME_OFF = 0x2C0
FS_FLAGS_OFF = 0x108            # apfs_fs_flags (u64)；bit0=APFS_FS_UNENCRYPTED
APFS_FS_UNENCRYPTED = 0x1
ALLOC_COUNT_OFF = 0x58          # apfs_fs_alloc_count (u64)：卷已用块数（不挂载即可读）
FEATURES_OFF = 0x28             # apfs_features (u64)
NEXT_OBJ_ID_OFF = 0xB0          # apfs_next_obj_id (u64)：新 inode 从这里分配
UUID_OFF = 0xF0                 # apfs_vol_uuid
VOLGRP_OFF = 0x3F0              # apfs_volume_group_id (uuid)
# 卷组：macOS 原生卷组里 System/Data 都带 VOLGRP_SYSTEM_INO_SPACE；System 的 inode 从高位区间分配，
# Data 留在低位，两边 inode 号不撞（内核按这个区间在两卷间互译）。卷组 UUID 取 Data 卷自己的 UUID。
# 卷组只存在两个卷的超级块里（Mac 镜像上手改后 fsck_apfs 全 OK、diskutil 认出卷组）。
VOLGRP_SYSTEM_INO_SPACE = 0x10
SYSTEM_INO_BASE = 0x0FFFFFFF00000010


def human(n):
    f = float(n)
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if f < 1024 or u == "TiB":
            return f"{f:.0f}{u}" if u == "B" else f"{f:.2f}{u}"
        f /= 1024
ROLES = {0: "None", 0x1: "System", 0x2: "User", 0x4: "Recovery", 0x8: "VM",
         0x10: "Preboot", 0x20: "Installer", 0x40: "Data", 0x80: "Baseband",
         0xC0: "Update", 0x100: "xART", 0x140: "Hardware"}


class Apfs:
    def __init__(self, ctx):
        self.ctx = ctx
        self.backup_dir = ctx.wk("apfs-role-backup")

    @property
    def ssh(self):
        return self.ctx.ssh

    # ---- 原始块读写 ----
    READ_TRIES = 3

    def read_block(self, n):
        # 实机遇到过 ramdisk SSH 偶发认证失败，单个块读不到。只读操作重试，
        # 最终失败就中止，绝不带着空块或半个块继续解析。
        detail = ""
        for attempt in range(1, self.READ_TRIES + 1):
            r = self.ssh.sh(f"dd if={RDEV} bs={BS} skip={n} count=1 2>/dev/null", check=False)
            if len(r) == BS:
                return r
            detail = f"读到 {len(r)} 字节"
            if attempt < self.READ_TRIES:
                log.warn(f"块 {n} 读取失败（{detail}），重试 {attempt}/{self.READ_TRIES - 1}…")
                time.sleep(1)
        log.die(f"块 {n} 读取失败（{detail}，已重试 {self.READ_TRIES - 1} 次；检查 ramdisk SSH 是否稳定）")

    def read_blocks(self, starts, count=1):
        """一次 SSH 读回多段块：starts 为起始块号列表，每段 count 块。按 starts 顺序返回每段的字节。
        每次新开 SSH 要零点几秒，逐块读一次扫描就要几十次连接；拼成一条命令只连一次。
        读回长度不对就退回逐块读（带重试），绝不带着半段数据继续解析。"""
        starts = list(starts)
        if not starts:
            return []
        cmd = "; ".join(f"dd if={RDEV} bs={BS} skip={n} count={count} 2>/dev/null" for n in starts)
        r = self.ssh.sh(cmd, check=False)
        size = BS * count
        if len(r) == size * len(starts):
            return [r[i * size:(i + 1) * size] for i in range(len(starts))]
        log.warn(f"批量读块长度不符（{len(r)} 字节），改为逐块读")
        return [b"".join(self.read_block(n + k) for k in range(count)) for n in starts]

    def write_block(self, n, data):
        assert len(data) == BS
        self.ssh.sh(f"dd of={RDEV} bs={BS} seek={n} count=1 conv=notrunc 2>/dev/null && sync",
                    data=data)

    # ---- Fletcher-64 校验和 ----
    @staticmethod
    def fletcher64(block):
        s1 = s2 = 0
        for (w,) in struct.iter_unpack("<I", block[8:]):
            s1 = (s1 + w) % 0xFFFFFFFF
            s2 = (s2 + s1) % 0xFFFFFFFF
        lo = 0xFFFFFFFF - ((s1 + s2) % 0xFFFFFFFF)
        hi = 0xFFFFFFFF - ((s1 + lo) % 0xFFFFFFFF)
        return (hi << 32) | lo

    def checksum_ok(self, block):
        return struct.unpack_from("<Q", block, 0)[0] == self.fletcher64(block)

    def with_checksum(self, block):
        b = bytearray(block)
        struct.pack_into("<Q", b, 0, self.fletcher64(b))
        return bytes(b)

    # ---- 遍历卷 ----
    def _latest_nxsb(self):
        nx = self.read_block(0)
        if nx[32:36] != b"NXSB":
            log.die("块 0 不是 APFS 容器超级块")
        xp_blocks = struct.unpack_from("<I", nx, 0x68)[0] & 0x7FFFFFFF
        xp_base = struct.unpack_from("<Q", nx, 0x70)[0]
        best = nx
        area = self.read_blocks([xp_base], xp_blocks)[0] if xp_blocks else b""
        for i in range(xp_blocks):
            b = area[i * BS:(i + 1) * BS]
            if (b[32:36] == b"NXSB" and self.checksum_ok(b)
                    and struct.unpack_from("<Q", b, 16)[0] > struct.unpack_from("<Q", best, 16)[0]):
                best = b
        return best

    def slice_by_role(self, role):
        """role 对应的卷编号（sN）；容器里没有返回 None。原机的 Hardware/Update 谁在 s3 谁在 s5 每次刷机不固定，按 role 认。"""
        return next((idx for idx, _, sb in self.volumes()
                     if struct.unpack_from("<H", sb, ROLE_OFF)[0] == role), None)

    def volumes(self, nx=None):
        """[(sN, paddr, superblock)]，按 fs 槽位顺序。nx 为已读到的最新容器超级块（省一次扫描）。"""
        nx = nx or self._latest_nxsb()
        omap_oid = struct.unpack_from("<Q", nx, 0xA0)[0]
        max_fs = struct.unpack_from("<I", nx, 0xB4)[0]
        fs_oids = struct.unpack_from(f"<{max_fs}Q", nx, 0xB8)
        om = self.read_block(omap_oid)
        tree = self.read_block(struct.unpack_from("<Q", om, 0x30)[0])
        flags, level, nkeys = struct.unpack_from("<HHI", tree, 32)
        if level != 0:
            log.die("omap 树不是单叶，解析器需扩展")
        toff, tlen = struct.unpack_from("<HH", tree, 40)
        keystart = 56 + toff + tlen
        valend = BS - (40 if flags & 1 else 0)
        m = {}
        for i in range(nkeys):
            ko, vo = struct.unpack_from("<HH", tree, 56 + toff + i * 4)
            oid, xid = struct.unpack_from("<QQ", tree, keystart + ko)
            _, _, paddr = struct.unpack_from("<IIQ", tree, valend - vo)
            if oid not in m or xid > m[oid][0]:
                m[oid] = (xid, paddr)
        slots = [(idx, m[oid][1]) for idx, oid in enumerate(fs_oids, 1) if oid]
        blocks = self.read_blocks([paddr for _, paddr in slots])
        out = []
        for (idx, paddr), sb in zip(slots, blocks):
            if sb[32:36] != b"APSB":
                log.die(f"s{idx}: 块 {paddr} 不是卷超级块")
            out.append((idx, paddr, sb))
        return out

    def describe(self, idx, paddr, sb):
        role = struct.unpack_from("<H", sb, ROLE_OFF)[0]
        name = sb[NAME_OFF:NAME_OFF + 256].split(b"\0")[0].decode(errors="replace")
        return (f"s{idx}  {name:16s} "
                f"role=0x{role:x} ({ROLES.get(role, '?')})  {self.enc_state(sb):11s}  "
                f"已用 {human(self.used_bytes(sb)):>10s}")

    # ---- 加密状态（与 role 是独立字段）----
    def fs_flags(self, sb):
        return struct.unpack_from("<Q", sb, FS_FLAGS_OFF)[0]

    def enc_state(self, sb):
        return "UNENCRYPTED" if self.fs_flags(sb) & APFS_FS_UNENCRYPTED else "encrypted"

    # ---- 已用空间（apfs_fs_alloc_count × 块大小；不挂载即可读）----
    def alloc_count(self, sb):
        return struct.unpack_from("<Q", sb, ALLOC_COUNT_OFF)[0]

    def used_bytes(self, sb):
        return self.alloc_count(sb) * BS

    def capacity(self, nx):
        return struct.unpack_from("<Q", nx, 0x28)[0] * (struct.unpack_from("<I", nx, 0x24)[0] or BS)

    def space(self):
        """容器容量与大约剩余（字节）。"""
        nx = self._latest_nxsb()
        total = self.capacity(nx)
        return {"total": total, "free": max(0, total - sum(self.used_bytes(sb) for _, _, sb in self.volumes(nx)))}

    def list(self):
        nx = self._latest_nxsb()
        total = self.capacity(nx)
        vols = self.volumes(nx)
        used_sum = sum(self.used_bytes(sb) for _, _, sb in vols)
        log.log(f"容器 disk0s1：容量 {human(total)}，各卷已用合计 {human(used_sum)}"
                f"（APFS 空间共享，单卷无固定上限）")
        for v in vols:
            log.log(self.describe(*v))
        return vols

    # ---- 建卷 ----
    def volume_capacity(self, nx=None):
        return struct.unpack_from("<I", nx or self._latest_nxsb(), 0xB4)[0]

    def append_volume(self, name, *, encrypted=False, index=None):
        """在容器中建卷。index 缺省时用末尾的下一个号；指定时必须是空闲号（允许留空洞）。"""
        nx = self._latest_nxsb()
        volumes = self.volumes(nx)
        present = {v[0] for v in volumes}
        if index is None:
            index = max(present, default=0) + 1
        elif index in present:
            log.die(f"s{index} 已被占用，不能建 {name}")
        elif index < 1:
            log.die(f"分区号非法: s{index}")
        limit = self.volume_capacity(nx)
        if index > limit:
            log.die(f"APFS 容器没有 s{index} 槽位（上限 s{limit}）")
        protection = " -P" if encrypted else ""
        # 槽位 0（s1）建出来自动是 System 角色，槽位 1（s2）自动是 Data；容器里已有别的同角色卷（装好的系统）时
        # newfs_apfs 按角色唯一报 EEXIST：先把它们的 role 临时清 0，建完写回（J81 实测）
        forced = {1: 1, 2: 0x40}.get(index)
        others = {v[0]: struct.unpack_from("<H", v[2], ROLE_OFF)[0] for v in volumes} if forced else {}
        others = {n: role for n, role in others.items() if role == forced}
        if others:
            self.update_superblocks({n: {"role": 0} for n in others}, write=True)
        log.log(f"追加 {name} → s{index}")
        try:
            # newfs_apfs 的 fsindex 为零基索引；显式指定以保留布局中的空洞。
            self.ssh.sh(f"/sbin/newfs_apfs -A{protection} -o fsindex={index - 1} "
                        f"-v {shlex.quote(name)} /dev/disk0s1", timeout=180)
        finally:
            if others:
                self.update_superblocks({n: {"role": role} for n, role in others.items()}, write=True)
        volume = next((v for v in self.volumes()
                       if v[2][NAME_OFF:NAME_OFF + 256].split(b"\0")[0].decode() == name), None)
        if volume is None or volume[0] != index:
            log.die(f"{name} 的实际卷号与追加位置不符")
        if encrypted and (not self.checksum_ok(volume[2]) or self.enc_state(volume[2]) != "encrypted"):
            log.die(f"s{index} 创建后无法确认 APFS 加密状态，停止后续写入")
        return volume

    # ---- 改 role ----
    def update_superblocks(self, changes, write=False):
        """changes: {卷号: {"role": u16, "features_or": u64, "next_obj_id": u64, "volume_group": 卷号, "name": 卷名}}。
        与 set_roles 同样的流程：先卸载容器内所有卷，再按最新 checkpoint 读卷超级块，备份、写、读回、重新枚举核对。
        "volume_group": n 表示卷组 UUID 取 s{n} 的卷 UUID。不查角色唯一性（第二套 System/Data 本来就重复）。"""
        if write:
            mnt = self.ssh.sh("/sbin/mount").decode(errors="replace")
            for line in reversed(mnt.splitlines()):       # 后挂的先卸：Preboot 挂在 System 里面
                if line.startswith("/dev/disk0s1s") and " on " in line:
                    self.ssh.sh(f'/sbin/umount "{line.split(" on ", 1)[1].split(" (", 1)[0]}"')
            if "/dev/disk0s1s" in self.ssh.sh("/sbin/mount").decode(errors="replace"):
                log.die("容器内仍有卷挂载，无法改卷超级块")
        vols = {idx: (paddr, sb) for idx, paddr, sb in self.volumes()}
        expected = {}
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for idx, change in sorted(changes.items()):
            if idx not in vols:
                log.die(f"s{idx} 不存在")
            paddr, sb = vols[idx]
            if not self.checksum_ok(sb):
                log.die(f"s{idx}: 现有校验和无效，拒绝改动")
            new = bytearray(sb)
            if "role" in change:
                struct.pack_into("<H", new, ROLE_OFF, change["role"])
            if "features_or" in change:
                struct.pack_into("<Q", new, FEATURES_OFF,
                                 struct.unpack_from("<Q", new, FEATURES_OFF)[0] | change["features_or"])
            if "next_obj_id" in change:
                current = struct.unpack_from("<Q", new, NEXT_OBJ_ID_OFF)[0]
                if current > change["next_obj_id"]:
                    log.die(f"s{idx}: next_obj_id 已是 {current:#x}，不能往回改")
                struct.pack_into("<Q", new, NEXT_OBJ_ID_OFF, change["next_obj_id"])
            if "volume_group" in change:
                new[VOLGRP_OFF:VOLGRP_OFF + 16] = vols[change["volume_group"]][1][UUID_OFF:UUID_OFF + 16]
            if "name" in change:
                raw = change["name"].encode()
                if len(raw) > 255:
                    log.die(f"s{idx}: 卷名超过 255 字节")
                new[NAME_OFF:NAME_OFF + 256] = raw.ljust(256, b"\0")
            new = self.with_checksum(new)
            expected[idx] = bytes(new[0x28:0x400])   # 校验和之外的字段整体核对
            log.log(f"s{idx}: {', '.join(f'{k}={v:#x}' if isinstance(v, int) else f'{k}={v}' for k, v in change.items())}")
            if not write:
                continue
            bak = os.path.join(self.backup_dir, f"block-{paddr}-s{idx}-{stamp}.bin")
            with open(bak, "wb") as f:
                f.write(sb)
            self.write_block(paddr, new)
            if self.read_block(paddr) != new:
                log.die(f"s{idx}: 读回不一致！用备份恢复: {bak}")
        if write:
            fresh = {idx: sb for idx, _, sb in self.volumes()}
            for idx, want in expected.items():
                if fresh.get(idx, b"")[0x28:0x400] != want:
                    log.die(f"s{idx}: 改完重新枚举读到的超级块与写入的不一致（未生效）")
                log.log(self.describe(idx, 0, fresh[idx]))

    def set_roles(self, targets, write=False, allow_duplicates=False):
        """targets: {卷号: role}；write=False 只打印不写。写入前会卸载容器内所有卷。"""
        if write:
            # 容器里只要还有卷挂着（哪怕只读，如加载 SEP 时挂的 s1），写 /dev/rdisk0s1 就报 Resource busy。
            # 必须先卸载、再读卷超级块：卸载会提交事务，卷超级块写时复制到新的物理块；
            # 卸载前读到的块号已经作废，改了也不生效（第 98 次安装就是这样：读回是 1，开机还是 0）。
            mnt = self.ssh.sh("/sbin/mount").decode(errors="replace")
            for line in reversed(mnt.splitlines()):       # 后挂的先卸：Preboot 挂在 System 里面
                if line.startswith("/dev/disk0s1s") and " on " in line:
                    point = line.split(" on ", 1)[1].split(" (", 1)[0]
                    self.ssh.sh(f'/sbin/umount "{point}"')
            mnt = self.ssh.sh("/sbin/mount").decode(errors="replace")
            if "/dev/disk0s1s" in mnt:
                log.die("容器内仍有卷挂载，无法写 role：\n" + mnt)
        vols = self.volumes()
        for v in vols:
            log.log(self.describe(*v))

        used = {struct.unpack_from("<H", sb, ROLE_OFF)[0]: idx
                for idx, _, sb in vols if idx not in targets}
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for idx, role in sorted(targets.items()):
            vol = next((v for v in vols if v[0] == idx), None)
            if vol is None:
                log.die(f"s{idx} 不存在")
            _, paddr, sb = vol
            if not self.checksum_ok(sb):
                log.die(f"s{idx}: 现有校验和无效，拒绝改动")
            if role and role in used and not allow_duplicates:
                log.die(f"role 0x{role:x} 已被 s{used[role]} 占用")
            new = bytearray(sb)
            struct.pack_into("<H", new, ROLE_OFF, role)
            new = self.with_checksum(new)
            old_role = struct.unpack_from("<H", sb, ROLE_OFF)[0]
            log.log(f"s{idx}: role 0x{old_role:x} -> 0x{role:x}")
            if not write:
                continue
            bak = os.path.join(self.backup_dir, f"block-{paddr}-s{idx}-{stamp}.bin")
            with open(bak, "wb") as f:
                f.write(sb)
            self.write_block(paddr, new)
            if self.read_block(paddr) != new:
                log.die(f"s{idx}: 读回不一致！用备份恢复: {bak}")
            log.log(f"  已写入并校验（备份: {bak}）")
        if write:
            # 重新枚举（按最新 checkpoint 找卷超级块）核对 role 真正生效
            fresh = self.volumes()
            for v in fresh:
                log.log(self.describe(*v))
            for idx, role in targets.items():
                sb = next((v[2] for v in fresh if v[0] == idx), None)
                actual = struct.unpack_from("<H", sb, ROLE_OFF)[0] if sb else None
                if actual != role:
                    log.die(f"s{idx}: role 写入后重新枚举读到 0x{actual or 0:x}，不是 0x{role:x}（未生效）")
