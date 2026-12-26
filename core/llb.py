"""LLB 位置：取本机 ticket（IM4M）、备份原版 LLB、换成 logo 让设备默认进 DFU、写回原版。

N56 没有 NOR。ASP 存储下挂三个块设备：LLB（IOLLBFirmwareDevice，SecureROM 读）、固件区
（IOFirmwareDevice，iBoot/logo/DeviceTree 等依次排列，LLB 和 iBoot 读）、panic 日志。
SecureROM 只认 LLB 位置上类型为 illb 的 img4；换成 logo（同一张 ticket，类型不对）就加载失败
落进 DFU。写入做法照 restored_external，见 tools/refract-llb.c。

备份放 <这一代>/llb/<ECID>/llb.img4（target.generation_dir）：每次读到原版 LLB 都更新（刷机后 ticket 会变），读到 logo 时不动。
"""
import os
import re
import shlex
import subprocess
import tempfile

from . import log, target
from .context import REPO
from .tools import run
from .preboot import preboot_roots

LLB_CLASS = "IOLLBFirmwareDevice"
FIRMWARE_CLASS = "IOFirmwareDevice"
TOOL_MOUNT = "/mnt4"          # ramdisk 根只读；/mnt1、/mnt5–7 由安装和卷识别占用
TOOL = f"{TOOL_MOUNT}/refract-llb"


def img4_items(data):
    """依次排列的 img4（DER SEQUENCE），返回 [(类型, 字节)]，遇到非 SEQUENCE（结束标记）停。"""
    items, off = [], 0
    while off + 4 < len(data) and data[off] == 0x30:
        first = data[off + 1]
        if first < 0x80:
            length, body = first, off + 2
        else:
            n = first & 0x7f
            length, body = int.from_bytes(data[off + 2:off + 2 + n], "big"), off + 2 + n
        end = body + length
        im4p = data.find(b"IM4P", body, body + 32)
        kind = data[im4p + 6:im4p + 10].decode("ascii", "replace") if im4p > 0 else "?"
        items.append((kind, data[off:end]))
        off = end
    return items


def _write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Llb:
    def __init__(self, ctx, rd):
        self.ctx, self.rd = ctx, rd
        self._ready = False

    # ---- 设备端工具 ----
    def _helper(self):
        output = self.ctx.wk("refract-llb")
        os.makedirs(os.path.dirname(output), exist_ok=True)
        sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
        subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64", "-isysroot", sdk,
                        "-miphoneos-version-min=12.0", "-Os", "-Wall", "-Werror",
                        "-framework", "IOKit", "-framework", "CoreFoundation",
                        self.ctx.local("tools/refract-llb.c"), "-o", output], check=True, capture_output=True)
        subprocess.run(["codesign", "-s", "-", "-f", "--entitlements", self.ctx.local("tools/refract-llb.entitlements"),
                        output], check=True, capture_output=True)
        return output

    def _tool(self):
        if self._ready:
            return
        self.rd.ensure()
        if f" on {TOOL_MOUNT} " not in self.rd.sh("/sbin/mount").decode():
            # 内存盘：只在 ramdisk 的 RAM 里，重启即消失
            self.rd.sh(f'd=$(/usr/sbin/hdik -nomount ram://8192 | grep -o "/dev/disk[0-9]*" | head -1) && '
                       f'/sbin/newfs_hfs "$d" >/dev/null && /sbin/mount_hfs "$d" {TOOL_MOUNT}')
        self.rd.sh(f"rm -f {TOOL}")      # 覆盖同名可执行文件会因签名缓存被杀，先删
        self.rd._deploy_file(self._helper(), TOOL)
        self.rd.sh(f"chmod 755 {TOOL}")
        self._ready = True

    def node(self, cls):
        self._tool()
        return "/dev/" + self.rd.sh(f"{TOOL} node {cls}").decode().strip()

    def _read(self, cls):
        return self.rd.sh(f"dd if={self.node(cls)} bs=4096 2>/dev/null", timeout=300)

    def current(self):
        items = img4_items(self._read(LLB_CLASS))
        if not items:
            log.die("LLB 位置开头不是 img4，无法识别，不做任何操作")
        return items[0]

    # ---- 备份与 ticket ----
    def backup_path(self):
        ecid = self.rd.device_ecid or self.rd.read_ecid_ramdisk()
        if not ecid:
            log.die("读不到设备 ECID，无法定位 LLB 备份")
        return os.path.join(target.generation_dir(), "llb", ecid, "llb.img4")

    def _im4m(self, img4, *, optional=False):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = os.path.join(tmp, "in.img4"), os.path.join(tmp, "IM4M")
            with open(src, "wb") as f:
                f.write(img4)
            result = run([self.ctx.tool("img4"), "-i", src, "-m", out], check=not optional)
            if optional and (result.returncode or not os.path.isfile(out)):
                return None
            with open(out, "rb") as f:
                return f.read()

    def _native_ticket(self):
        """N66 的票据和个性化 SEP 固件位于 Preboot 的活动目录。"""
        self.rd.ensure()
        ecid = self.rd.device_ecid or self.rd.read_ecid_ramdisk()
        if not ecid:
            log.die("读不到设备 ECID，无法核对原机 IM4M")
        index = self.ctx.t["slices"]["preboot"]
        matches = {}
        with preboot_roots(self.rd, index) as roots:
            for root in roots:
                for filename in ("System/Library/Caches/apticket.der",
                                 "usr/standalone/firmware/apticket.der",
                                 "usr/standalone/firmware/sep-firmware.img4"):
                    path = f"{root}/{filename}"
                    data = self.rd.sh(f"cat {shlex.quote(path)}", check=False)
                    if not data:
                        continue
                    ticket = data if filename.endswith("/apticket.der") else self._im4m(data, optional=True)
                    if ticket and self._matches_ticket(ticket, ecid):
                        matches[ticket] = path
                        break
                    log.warn(f"{path} 无完整匹配票据，继续查找")
        if not matches:
            log.die(f"Preboot disk0s1s{index} 检查了 {len(roots)} 个目录，"
                    "未能从 System/Library/Caches 或 usr/standalone/firmware 中的 apticket.der 或 sep-firmware.img4 "
                    "取得符合本机 ECID、CHIP、BORD 的 IM4M")
        if len(matches) > 1:
            log.die("多个 Preboot 目录含不同的本机票据，无法唯一确定，未覆盖 IM4M")
        ticket, path = next(iter(matches.items()))
        log.log(f"已从 Preboot {path} 取得 IM4M，未读取或备份 LLB")
        return ticket

    def _matches_ticket(self, ticket, ecid):
        # DER SEQUENCE 的长度须覆盖整个文件，排除截断的 SSH 输出。
        if (len(ticket) < 10 or ticket[:2] != b"\x30\x82" or
                int.from_bytes(ticket[2:4], "big") != len(ticket) - 4 or
                ticket[4:10] != b"\x16\x04IM4M"):
            return False
        device = self.ctx.t["device"]
        for key, expected in ((b"ECID", int(ecid, 16)), (b"CHIP", device["chip"]), (b"BORD", device["board"])):
            field = re.search(b"\x16\x04" + key + b"\x02([\x01-\x09])", ticket)
            if not field or int.from_bytes(ticket[field.end():field.end() + field[1][0]], "big") != expected:
                return False
        return True

    def extract_im4m(self):
        """原机 N66 从 Preboot 读取，其他设备从 LLB 读取，写入当前代目录。"""
        if self.ctx.t["device"]["id"] == "n66":
            return self._save_ticket(self._native_ticket())
        kind, img4 = self.current()
        if kind not in ("illb", "logo"):
            log.die(f"LLB 位置是未知类型 {kind}，不提取")
        # 先取出 ticket（img4 能完整解析）再动备份；备份与 IM4M 都先写临时文件再替换，中途失败不留半个文件
        im4m = self._im4m(img4)
        if kind == "illb":
            path = self.backup_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _write_atomic(path, img4)
            log.log(f"LLB 为原版，已备份 → {path}")
        else:
            log.log("LLB 位置当前是 logo（默认进 DFU），ticket 相同，照常提取")
        return self._save_ticket(im4m)

    def _save_ticket(self, im4m):
        directory = target.generation_dir()
        os.makedirs(directory, exist_ok=True)
        out = os.path.join(directory, "IM4M.bin")
        _write_atomic(out, im4m)
        log.log(f"新 IM4M: {out} ({os.path.getsize(out)} 字节)")
        return out

    # ---- 写入 ----
    def _write(self, img4, expect):
        self._tool()
        staged = f"{TOOL_MOUNT}/llb-new.img4"
        with tempfile.NamedTemporaryFile(suffix=".img4") as f:
            f.write(img4)
            f.flush()
            self.rd._deploy_file(f.name, staged)
        log.log(self.rd.sh(f"{TOOL} write {staged}", timeout=120).decode().strip())
        kind, now = self.current()
        if kind != expect or now[:len(img4)] != img4:
            log.die(f"写入后重新读取不符（类型 {kind}），请勿重启，先排查")

    def _backup_for(self, img4):
        """本机备份必须存在，且和当前 LLB 位置上的 img4 是同一张 ticket。"""
        path = self.backup_path()
        if not os.path.exists(path):
            log.die(f"没有本机原版 LLB 备份（{path}）：先在原版状态下运行 extract-im4m 或 llb status")
        with open(path, "rb") as f:
            backup = f.read()
        if img4_items(backup)[0][0] != "illb" or self._im4m(backup) != self._im4m(img4):
            log.die("本机 LLB 备份与设备当前 ticket 不一致（可能刷过机），先重新备份")
        return backup

    def dfu(self):
        """LLB 位置写入固件区里的 logo，此后开机默认进 DFU。"""
        kind, img4 = self.current()
        if kind == "logo":
            log.log("LLB 位置已经是 logo，无需再写")
            return
        if kind != "illb":
            log.die(f"LLB 位置是未知类型 {kind}，不写")
        self.extract_im4m()                     # 先刷新备份
        self._backup_for(img4)
        logo = next((data for k, data in img4_items(self._read(FIRMWARE_CLASS)) if k == "logo"), None)
        if logo is None:
            log.die("固件区里没找到 logo")
        if self._im4m(logo) != self._im4m(img4):
            log.die("固件区 logo 的 ticket 与 LLB 不同，不写")
        log.log(f"LLB 位置写入 logo（{len(logo)} 字节）…")
        self._write(logo, "logo")
        log.log("完成：以后开机默认进 DFU；恢复用 refract.py llb restore")

    def restore(self):
        """LLB 位置写回本机原版备份，恢复正常开机。"""
        kind, img4 = self.current()
        if kind == "illb":
            log.log("LLB 位置已经是原版，无需写回")
            return
        backup = self._backup_for(img4)
        log.log(f"LLB 位置写回原版（{len(backup)} 字节）…")
        self._write(backup, "illb")
        log.log("完成：已恢复正常开机")

    def status(self):
        kind, img4 = self.current()
        path = self.backup_path()
        state = {"illb": "原版 LLB（正常开机）", "logo": "logo（默认进 DFU）"}.get(kind, f"未知类型 {kind}")
        log.log(f"LLB 位置：{state}，{len(img4)} 字节")
        log.log(f"本机备份：{path if os.path.exists(path) else '无'}")


def main(argv):
    import argparse
    from . import keep_awake
    from .context import Context
    from .ramdisk import Ramdisk
    p = argparse.ArgumentParser(prog="refract.py llb",
                                description="LLB 位置：status 查看；dfu 换成 logo，开机默认进 DFU；restore 写回原版")
    p.add_argument("action", choices=["status", "dfu", "restore"])
    args = p.parse_args(argv)
    if args.action != "status":
        keep_awake.start()
    ctx = Context(target.native(), workdir=os.path.join(REPO, "build", "llb"))
    rd = Ramdisk(ctx)
    try:
        getattr(Llb(ctx, rd), args.action)()
    finally:
        rd.close()
    return 0
