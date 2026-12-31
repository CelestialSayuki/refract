"""设置助理的两处改动。改写层那份的 cdhash 仍在信任缓存里，没换文件也能用。
- 临时主目录：mbsystemadministration 每次登录建一个 200 MB 的内存盘（全部锁在内存，实际只用几 MB），1 GB 内存的设备吃不消，改成 50 MB。
- 建账户页点“继续”后，助理在裁剪头像前后段错误（日志只到最后一次查询用户，裁剪是推断）：跳过裁剪，走它自带的后备分支，直接用原图。"""
from pathlib import Path
import shutil

from patches.lib.userland import arm64e
from patches.system.macos12.rootfs import ios_binary, layer, userland

APP = "System/Library/CoreServices/Setup Assistant.app/Contents/"
TOOL, MAIN = APP + "Resources/mbsystemadministration", APP + "MacOS/Setup Assistant"
OLD, NEW = b"ram://400000\0", b"ram://100000\0"                 # 单位是 512 字节的扇区


CROP = 0x4a330                                                  # [image croppedImagewithRect:]，11.6 的文件偏移
CROP_OLD, CROP_NEW = bytes.fromhex("a4970294"), bytes.fromhex("000080d2")   # bl objc_msgSend → mov x0, #0


def skip_crop(data):
    if data[CROP:CROP + 4] != CROP_OLD:
        raise ValueError("设置助理：裁剪头像处的指令对不上")
    data[CROP:CROP + 4] = CROP_NEW


@layer.overlay("setup-ramdisk")
def build(ctx, root):
    done = Path(userland.build(ctx))
    target, main = root / TOOL, root / MAIN
    target.parent.mkdir(parents=True)
    main.parent.mkdir(parents=True)
    shutil.copyfile(done / TOOL, target)
    ios_binary.replace_cstring(target, OLD, NEW)
    digest = ios_binary.sign(target, ios_binary.entitlements(done / TOOL), "com.apple.mbsystemadministration")
    data = bytearray((done / MAIN).read_bytes())                 # 在 .app 里，codesign 会当成残缺的包；只重算页哈希
    skip_crop(data)
    hashes = [h.hex() for h, _ in arm64e.rehash_macho(data)]
    main.write_bytes(data)
    target.chmod(0o755)
    main.chmod(0o755)
    return [digest, *hashes]


class SetupRamdisk(layer.Layer):
    id = "rootfs.setup_ramdisk"
    note = "设置助理：内存盘 200 MB 改 50 MB，不裁剪头像"
    build = staticmethod(build)
