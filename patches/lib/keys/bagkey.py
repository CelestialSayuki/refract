"""每套系统用自己的钥匙包密钥，不再共用 BAG1。

systembag.kb 用可擦除存储里的一把密钥（locker）加密，标签记在文件的 _MKBWIPEID 里。苹果只有一套系统，标签固定 BAG1；
设、改锁屏密码和登记 iCloud 备份钥匙包时 keybagd 都会换一把新的，只重新加密自己那份，共用 BAG1 的别的系统从此开不了机
（fileIV to wipeIV mismatch，进恢复模式）。

这里按 Data 分区号给每套系统起标签（s4 → RS04），原机系统留着 BAG1：
  patch_keybagd  keybagd 里写密钥用的标签换成自己的（读取按文件里的标签找，不用改）
  reserve        动设备之前先占好位置，存储放不下时在这里就停
  adopt          装完后把当前密钥复制到自己的标签下，再改文件里的标签；已装的系统重跑 patch-rootfs 就会迁移，不动数据
  sweep          擦掉没有系统在用的（删了系统、装到一半换了分区）；建过哪些记在系统记录文件的 bag_keys 里
"""
import contextlib
import plistlib
import re
import struct
import subprocess
from pathlib import Path

from core import log
from core.context import REPO
from core.iosbuild import build_macho
from patches.lib.userland import macho_patch

STOCK = "BAG1"
TOOL = Path(REPO) / "tools/systembag/locker.c"
SOURCE = "usr/libexec/keybagd"
KEYBAG = "/mnt7/keybags/systembag.kb"


def tag(data_slice):
    if not 1 <= data_slice <= 99:
        raise ValueError(f"Data 分区号 {data_slice} 起不了密钥标签（只支持 1～99）")
    return f"RS{data_slice:02d}"


def number(name):
    return int.from_bytes(name.encode(), "big")


def wanted(selection):
    return any(getattr(p, "own_bag_key", False) for p in selection.get("rootfs", []))


def patch_keybagd(data, name, count):
    """把 movz wN, #低16位 + movk wN, #高16位 拼出的 BAG1 全换成 name。count：这个版本应有几处，对不上就停。"""
    data = bytearray(data)
    old, new = number(STOCK), number(name)
    movz = lambda value, reg: 0x52800000 | (value & 0xffff) << 5 | reg
    movk = lambda value, reg: 0x72a00000 | (value >> 16) << 5 | reg
    done = []
    for at in range(0, len(data) - 15, 4):
        word, = struct.unpack_from("<I", data, at)
        reg = word & 31
        if word != movz(old, reg):
            continue
        for high in range(at + 4, at + 16, 4):
            if struct.unpack_from("<I", data, high)[0] == movk(old, reg):
                struct.pack_into("<I", data, at, movz(new, reg))
                struct.pack_into("<I", data, high, movk(new, reg))
                done.append(at)
                break
    if len(done) != count:
        raise ValueError(f"keybagd 里找到 {len(done)} 处 BAG1，应为 {count} 处：{[hex(x) for x in done]}")
    return data


def build_keybagd(ctx):
    """这套系统的 keybagd。13～16 都是三处：保存系统钥匙包、登记备份钥匙包、xART 设备擦旧密钥；多用户的 BAG2 不动。"""
    output = Path(ctx.wk("keybag-own")) / "keybagd"
    output.parent.mkdir(parents=True, exist_ok=True)
    if ctx.t.get("userland"):
        root = ctx.mount_userland()
    else:                                                        # 16 起取目标自己的系统镜像（ports 的 userland_profile）
        from patches.system.ios16.impl.rootfs.common import source as userland
        root = userland(ctx).os_root()
    source = (Path(root) / SOURCE).read_bytes()
    output.write_bytes(patch_keybagd(source, tag(ctx.t["mounts"]["data_b"]), 3))
    macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
    return str(output)


def retag(raw, name):
    """返回 (偏移, 新的 4 或 10 字节)：systembag.kb 里 _MKBWIPEID 的值，等长替换。"""
    before = plistlib.loads(raw)
    old, new = before["_MKBWIPEID"], number(name)
    for a, b in ((b"\x12" + struct.pack(">I", old), b"\x12" + struct.pack(">I", new)),
                 (f"<integer>{old}</integer>".encode(), f"<integer>{new}</integer>".encode())):
        if raw.count(a) == 1 and len(a) == len(b):
            at = raw.index(a)
            if plistlib.loads(raw[:at] + b + raw[at + len(a):]) == {**before, "_MKBWIPEID": new}:
                return at, b
    raise ValueError("systembag.kb 里找不到唯一的 _MKBWIPEID，拒绝改写")


def build_tool(ctx):
    output = Path(ctx.wk("systembag/locker"))
    build_macho(TOOL, output)
    subprocess.run(["codesign", "-s", "-", "-f", "--entitlements", str(TOOL.with_name("create_systembag.entitlements")),
                    str(output)], check=True, capture_output=True)
    return output


@contextlib.contextmanager
def _locker(ctx, rd):
    """把工具放进 ramdisk 的内存盘（不往任何卷上写），给出 run(参数…) → (返回码, 输出)。"""
    tool = build_tool(ctx)
    directory, release_disk = rd._sep_stage_in_ram(tool.stat().st_size)
    remote = f"{directory}/locker"

    def run(*args):
        for _ in range(2):                                       # 首次执行偶尔被 AMFI 杀掉（137），重放一次
            out = rd.sh(f'"{remote}" {" ".join(args)} 2>&1; echo "rc=$?"', check=False).decode(errors="replace")
            code = int(re.search(r"rc=(\d+)\s*$", out).group(1))
            if code != 137:
                break
            rd.deploy_path(str(tool), remote)
            rd.sh(f'chmod 755 "{remote}"')
        return code, out[:out.rindex("rc=")].strip()
    try:
        rd.deploy_path(str(tool), remote)
        rd.sh(f'chmod 755 "{remote}"')
        yield run
    finally:
        rd.sh(f'rm -f "{remote}"', check=False)
        release_disk()


def _iv(run, name):
    code, out = run("iv", name)
    return bytes.fromhex(out.split()[1]) if code == 0 else None


def _record(change, *args):
    from core import slots
    from core.slots_cli import state_path
    return slots.mutate(state_path(), lambda state: change(state, *args))


def _sweep(run, leaving=None):
    from core import slots
    from core.slots_cli import state_path
    state = slots.load_state(state_path())
    used = {tag(r["data"]) for sid, r in state["systems"].items() if sid != leaving}
    for name in set(state.get("bag_keys", [])) - used:
        code, out = run("free", name)
        if code:
            log.warn(f"密钥位 {name} 没擦掉（{out}），只是多占 60 字节，下次再试")
        else:
            _record(slots.drop_bag_key, name)
            log.log(f"密钥位 {name} 没有系统在用，已擦掉")


def sweep(ctx, rd, leaving=None):
    """leaving：正在删除的系统，它的密钥算没人用。没有要擦的就不碰设备。"""
    from core import slots
    from core.slots_cli import state_path
    state = slots.load_state(state_path())
    if set(state.get("bag_keys", [])) - {tag(r["data"]) for sid, r in state["systems"].items() if sid != leaving}:
        with _locker(ctx, rd) as run:
            _sweep(run, leaving)


def reserve(ctx, rd, data_slice):
    from core import slots
    name = tag(data_slice)
    _record(slots.add_bag_key, name)
    with _locker(ctx, rd) as run:
        _sweep(run)                                              # 先腾位置
        code, out = run("copy", STOCK, name, "new")
    if code:
        full = "可擦除存储可能放满了，先删掉不用的系统。" if "store failed" in out else ""
        log.die(f"给 s{data_slice} 占密钥位 {name} 失败（{out}）。{full}设备上还没有改动")
    log.log(f"密钥位 {name}：{out}")


def adopt(ctx, rd, data_slice):
    """/mnt7 已挂好。顺序：先存好并核对自己的密钥，再改文件标签；中途断掉时文件仍指着原来那把，照常能开机。"""
    from core import slots
    name = tag(data_slice)
    _record(slots.add_bag_key, name)
    local = ctx.wk("systembag/systembag.kb")
    try:
        raw = Path(rd.pull_file(KEYBAG, local)).read_bytes()
        info = plistlib.loads(raw)
        current = info["_MKBWIPEID"].to_bytes(4, "big").decode("latin1")
        with _locker(ctx, rd) as run:
            if _iv(run, current) != info["_MKBIV"]:
                log.die(f"systembag.kb 和它的密钥 {current} 对不上（被别的系统换掉了），不能迁移")
            if current == name:
                log.log(f"钥匙包已在用自己的密钥 {name}")
                return name
            code, out = run("copy", current, name)
            if code or _iv(run, name) != info["_MKBIV"]:
                log.die(f"存密钥 {name} 失败（{out}）；钥匙包没有改动，仍用 {current}")
        at, value = retag(raw, name)
        rd.write_range(KEYBAG, at, value)
        rd.sync()
        if Path(rd.pull_file(KEYBAG, local)).read_bytes() != raw[:at] + value + raw[at + len(value):]:
            log.die(f"systembag.kb 写回后读出来不一致；{current} 和 {name} 两把密钥都还在，别重启，先排查")
    finally:
        Path(local).unlink(missing_ok=True)
    log.log(f"钥匙包改用自己的密钥：{current} → {name}")
    return name

