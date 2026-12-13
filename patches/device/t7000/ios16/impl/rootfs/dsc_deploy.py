"""把 dsc_resign 产出的 4K 页签名写回设备 System16 上的 shared cache（头里的签名大小、签名尾部、rootfs.telephony / avgestalt / gpu_compat / motion 的补丁）。

只改动有区别的部分，不整份重写（子缓存共约 3 GB）。.symbols 只供符号化，dyld 不加载，System16 上删掉（约 590 MB）。
"""
import struct
import tempfile

from patches.device.t7000.ios16.impl.rootfs.common import DYLD4K as SRC, image
from patches.device.t7000.ios16.impl.rootfs.dsc_resign import DYLD

DIR = "private/preboot/Cryptexes/OS/System/Library/Caches/com.apple.dyld"
BS = 0x4000


def deploy(rd, mnt, model="N56"):
    """System16 已挂在 mnt。"""
    from patches.device.t7000.ios16.impl.rootfs import dsc_resign
    remote_dir = f"{mnt}/{DIR}"
    rd.sh(f'rm -f "{remote_dir}/dyld_shared_cache_arm64.symbols"')
    # 按 cryptex 原版的子缓存清单写回（和 dsc_resign 一致）；dyld4k/ 里可能混着分析工具留下的文件（如 ipsw 的 .a2s）
    for src in sorted((image("cryptex_os") / DYLD).glob("dyld_shared_cache_arm64*")):
        if src.name.endswith(".symbols"):
            continue
        f = SRC / src.name
        data = f.read_bytes()
        off, size = struct.unpack_from("<QQ", data, 0x28)
        remote = f"{remote_dir}/{f.name}"
        old = rd.read_range(remote, 0, 0x38)
        if old[:0x28] != data[:0x28] or struct.unpack_from("<Q", old, 0x28)[0] != off:
            raise ValueError(f"{f.name}: 设备上的文件和本地原件对不上")
        from patches.device.t7000.ios16.impl.rootfs import motion
        legacy_motion = motion.legacy_bytes(data)
        pending = []
        for module in dsc_resign.modules(model):
            pending += module.file_edits(data, model)
        for pos, before, after in pending:
            if rd.read_range(remote, pos, len(after)) not in (before, after, legacy_motion.get(pos)):
                raise ValueError(f"{f.name} {pos:#x}: 设备上的原指令对不上")
            rd.write_range(remote, pos, after)
            if rd.read_range(remote, pos, len(after)) != after:
                raise ValueError(f"{f.name} {pos:#x}: 代码补丁写回校验失败")
        with tempfile.NamedTemporaryFile() as tmp:
            tmp.write(data[off:])
            tmp.flush()
            rd.deploy_path(tmp.name, f"{mnt}/.dsc.sig")
        rd.sh(f'dd if={mnt}/.dsc.sig of="{remote}" bs={BS} seek={off // BS} conv=notrunc 2>/dev/null && rm {mnt}/.dsc.sig')
        rd.write_range(remote, 0x30, data[0x30:0x38])
        length = int(rd.sh(f'ls -l "{remote}"').split()[4])
        if rd.read_range(remote, 0x28, 0x10) != data[0x28:0x38] or length != len(data):
            raise ValueError(f"{f.name}: 写回校验失败")
        print(f"{f.name} ok", flush=True)
    rd.sh("sync")

