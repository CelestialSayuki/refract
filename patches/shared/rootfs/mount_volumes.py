"""sbin/mount、sbin/fsck 原来按角色找 System/Data，没有或不止一个就退出，launchd 随即 panic。
只有原机那一对卷带角色（rootfs.set_roles），所以一律用设备树卷表里写明的 vol.fs_spec（dt.base / dt.boot_volumes 写入）。

14 起  libinfo 的 getfsent / getfsfile 读内核的 vfs.generic.apfs.edt_fstab，kc.boot_volumes 已让它按 vol.fs_spec 给卷，
       fsck、umount 都走这条。只有 mount 自己又按角色查一遍 Data：改问 getfsfile("/private/var")。
13     mount、umount、fsck 各带一份同样的卷表解析。里面有一支给带 vol.fs_ephemeral 的条目填 "ramdisk"，
       卷表里没有这个属性：把它换成 vol.fs_spec，条目带着就直接用，没带的照旧按角色找。
启动容器  mount、fsck 等都问 APFS.framework 的 APFSContainerGetBootDevice，它只认带 System 角色的卷所在的容器；
       和原机 12 并存时两套系统都没有角色，开机第一步 fsck -q 就失败（#197）。容器只有一个：改成取第一个卷所在的容器。
"""
import struct
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch

BASE = 0x100000000
MOUNT, UMOUNT, FSCK = "sbin/mount", "sbin/umount", "sbin/fsck"
NOP = 0xd503201f

# 14 起：multiple = “found multiple data volumes” 那一段（10 条指令，后面紧跟 mov x19, #0），leave = 返回 x19 处，
# buffer = 存结果的 32 字节全局缓冲区，path = "/private/var"
DATA_LOOKUP = {
    "18H17": dict(multiple=0x100003850, leave=0x1000038b0, buffer=0x10000c314, path=0x100007ac9,
                  getfsfile=0x1000068c0, strncpy=0x100006a40),
    "19H422": dict(multiple=0x100004b10, leave=0x100004b3c, buffer=0x10000c024, path=0x100007ac5,
                   getfsfile=0x100006c54, strncpy=0x100006de0),
    "20H392": dict(multiple=0x1000049b8, leave=0x1000049e4, buffer=0x10000c024, path=0x100007abd,
                   getfsfile=0x100006b9c, strncpy=0x100006d28),
    "21H472": dict(multiple=0x100004c3c, leave=0x100004c68, buffer=0x10000c024, path=0x100007ab9,
                   getfsfile=0x100006e54, strncpy=0x100006fc8),
}
# 13：find = bl _APFSVolumeRoleFind，copy = 按键取属性的函数，key = CFSTR("vol.fs_ephemeral")
FSTAB_PARSER = {
    "17H35": {MOUNT: dict(find=0x10000348c, copy=0x10000384c, key=0x100008240),
              UMOUNT: dict(find=0x100002170, copy=0x10000247c, key=0x1000040a0),
              FSCK: dict(find=0x100001928, copy=0x100001c38, key=0x1000040a0)},
}

APFS = "/System/Library/PrivateFrameworks/APFS.framework/APFS"
# APFSContainerGetBootDevice 里的偏移：取 "Role" 键、取到之后、角色对上之后、取 "BSD Name" 键、看下一个卷、遍历结束
BOOT_DEVICE_13 = 0xd0, 0x118, 0x158, 0x258, 0x204, 0x3ac
BOOT_DEVICE = 0xd4, 0x124, 0x164, 0x264, 0x210, 0x3b8              # 14～17


def _word(data, va):
    return struct.unpack_from("<I", data, va - BASE)[0]


def _put(data, va, words):
    struct.pack_into(f"<{len(words)}I", data, va - BASE, *words)


def _expect(ok, what):
    if not ok:
        raise ValueError(f"{what} 与预期不符")


def data_lookup(data, at):
    """mount（14 起）：不按角色查 Data，返回卷表里 /private/var 那条的 fs_spec。"""
    start, missing = at["multiple"], at["multiple"] + 40
    _expect(data[at["path"] - BASE:][:13] == b"/private/var\0", "/private/var 字符串")
    message = isa.adr_target(_word(data, start + 12), start + 12)
    _expect(data[message - BASE:][:28] == b"found multiple data volumes\n", "多个 Data 的分支")
    _expect(_word(data, missing) == 0xd2800013, "分支后的 mov x19, #0")
    find = [va for va in range(start - 0x80, start, 4)
            if _word(data, va - 4) == 0x52800801 and _word(data, va) >> 26 == 0x25]      # mov w1, #0x40；bl _APFSVolumeRoleFind
    _expect(len(find) == 1, "按角色查 Data 的调用")
    _put(data, find[0], [isa.b(find[0], start)])
    _put(data, start, [
        isa.adr(start, at["path"], 0),
        isa.bl(start + 4, at["getfsfile"]),
        isa.cbz(start + 8, missing, 0),
        0xf9400001,                                  # ldr x1, [x0]（fs_spec）
        isa.adr(start + 16, at["buffer"], 0),
        0xaa0003f3,                                  # mov x19, x0
        0x528003e2,                                  # mov w2, #31（缓冲区初值全 0，末尾留着）
        isa.bl(start + 28, at["strncpy"]),
        isa.b(start + 32, at["leave"]),
        NOP,
    ])


def fstab_parser(data, at):
    """13 的 mount / umount / fsck：条目带 vol.fs_spec 就用它，否则按 vol.fs_role 查。"""
    find, key = at["find"], at["key"] - BASE
    skip, load, tail = find - 0x4c, find - 0x10, find + 0xac
    _, _, text, length = struct.unpack_from("<QQQQ", data, key)
    text = (text & 0xffffffff)
    _expect(length == 16 and data[text:text + 17] == b"vol.fs_ephemeral\0", "vol.fs_ephemeral 键")
    _expect(_word(data, skip) == isa.cbz(skip, find - 0x28, 26), "vol.fs_ephemeral 的判断")
    _expect(_word(data, load) == 0x794053e1 and _word(data, load + 4) == 0x910083e2 and _word(data, load + 12) == NOP,
            "按角色查卷的参数")
    _expect(_word(data, tail) == 0xb9402be8, "查卷后的 Data 判断")
    data[text:text + 12] = b"vol.fs_spec\0"
    struct.pack_into("<Q", data, key + 24, 11)
    device = isa.adr_target(_word(data, load + 8), load + 8)
    spec = skip + 4                                  # 原来填 "ramdisk" 的 8 条
    _put(data, skip, [isa.b(skip, find - 0x28)])     # 先照常取角色：后面靠它认 Data
    _put(data, spec, [
        0xf90013ff,                                  # str xzr, [sp, #0x20]（没有查卷结果要释放）
        0xf9400ff4,                                  # ldr x20, [sp, #0x18]
        0xf9400281,                                  # ldr x1, [x20]
        0xf9401fe2,                                  # ldr x2, [sp, #0x38]（条目的属性表）
        isa.adr(spec + 16, at["key"], 0),
        isa.bl(spec + 20, at["copy"]),
        isa.b(spec + 24, tail),
        NOP,
    ])
    _put(data, load, [
        isa.cbz(load, spec, 26, nonzero=True),
        0x794053e1,                                  # ldrh w1, [sp, #0x28]
        0x910083e2,                                  # add x2, sp, #0x20
        isa.adr(load + 12, device, 0),
    ])


def patched(build):
    """{系统卷上的路径: 改写函数}"""
    if build in FSTAB_PARSER:
        return {path: lambda data, at=at: fstab_parser(data, at) for path, at in FSTAB_PARSER[build].items()}
    return {MOUNT: lambda data: data_lookup(data, DATA_LOOKUP[build])}


def boot_container(cache, at):
    """APFSContainerGetBootDevice：不看角色，第一个卷所在的容器就是。角色换成每个卷都有的 BSD Name，后面照常释放。"""
    start = cache.images[APFS].exports[b"_APFSContainerGetBootDevice"]
    role_key, got_role, matched, name_key, following, done = (start + offset for offset in at)
    read = lambda va, count=1: struct.unpack(f"<{count}I", cache.read(va, 4 * count))
    page, low = read(name_key, 2)
    _expect(read(got_role - 4) == (0xaa0003fa,) and read(matched) == (0x9100a3e2,)      # mov x26, x0；add x2, sp, #0x28
            and read(following) == read(done) == (0xb9402fe0,)                               # ldr w0, [sp, #0x2c]（遍历器）
            and low & 0xffc003ff == 0x91000021, "APFSContainerGetBootDevice")
    name = isa.adr_target(page, name_key) + (low >> 10 & 0xfff)
    edits = {role_key: (isa.adrp(role_key, name, 23), isa.add_lo12(name, 23)),
             got_role: (isa.b(got_role, matched),),
             following: (isa.b(following, done),)}
    return tuple((va, cache.read(va, 4 * len(new)), struct.pack(f"<{len(new)}I", *new)) for va, new in edits.items())


def build(ctx, relative):
    data = bytearray((Path(ctx.mount_userland()) / relative).read_bytes())
    patched(ctx.t["build"])[relative](data)
    output = Path(ctx.wk("mount-volumes")) / Path(relative).name
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
    return str(output)


def machos(ctx):
    """写进系统卷的程序，进 TrustCache。"""
    return [build(ctx, relative) for relative in patched(ctx.t["build"])]


class MountVolumes(SourceOverlay):
    id = "rootfs.mount_volumes"
    feature = "core"
    versions = ("ios13", "ios14", "ios15", "ios16", "ios17")
    note = "mount、fsck 按设备树写明的卷和实际的容器，不看角色"

    def cache_edits(self, ctx, cache):
        return self.located_edits(ctx, cache) if ctx.t["version"] in ("ios16", "ios17") else ()

    def located_edits(self, ctx, cache):
        return boot_container(cache, BOOT_DEVICE_13 if ctx.t["version"] == "ios13" else BOOT_DEVICE)

    def items_for(self, ctx):
        return [SourceItem(source="patch:mount-volumes", dest=path, op="patch", depends_on_signing=True,
                           mode=0o755, uid=0, gid=0) for path in patched(ctx.t["build"])]

    def patch(self, ctx, name, item):
        return build(ctx, item.dest)
