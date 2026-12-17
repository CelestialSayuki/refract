#!/usr/bin/env python3
# 往通用 Mach-O 的 arm64e 切片插入一条 LC_LOAD_DYLIB（原地利用加载命令后的 padding，不改切片大小/偏移）。
# 用法：add_dylib.py <in> <out> <dylib_path>
import sys, struct

FAT_MAGIC = 0xcafebabe; FAT_MAGIC_64 = 0xcafebabf
MH_MAGIC_64 = 0xfeedfacf
CPU_ARM64 = 0x0100000c; CPU_SUBTYPE_ARM64E = 2
LC_LOAD_DYLIB = 0xc

def insert_into_macho(buf, off, dylib_path):
    magic, = struct.unpack_from('<I', buf, off)
    assert magic == MH_MAGIC_64, f'非 64 位 Mach-O @{off:#x}'
    # mach_header_64: magic,cputype,cpusubtype,filetype,ncmds,sizeofcmds,flags,reserved
    cputype, cpusub, ftype, ncmds, sizeofcmds, flags, _r = struct.unpack_from('<iiIIIII', buf, off+4)
    lc_start = off + 32
    # 找加载命令区末尾，以及第一个段内有效数据的最小文件偏移（padding 上界）
    p = lc_start
    min_data_off = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<II', buf, p)
        if cmd in (0x19, 0x1b):  # LC_SEGMENT_64 / LC_SEGMENT_64(encrypt 无所谓)
            segname = buf[p+8:p+24].rstrip(b'\0')
            fileoff, = struct.unpack_from('<Q', buf, p+8+16+16)  # vmaddr,vmsize,fileoff
            nsects, = struct.unpack_from('<I', buf, p+8+16+16+8+8+4+4)
            secp = p + 0x48
            for _s in range(nsects):
                soff, = struct.unpack_from('<I', buf, secp+0x30)  # section_64.offset
                ssize, = struct.unpack_from('<Q', buf, secp+0x28)  # section_64.size
                if ssize > 0 and soff > 0:
                    min_data_off = soff if min_data_off is None else min(min_data_off, soff)
                secp += 0x50
        p += cmdsize
    lc_end = p
    # 新命令
    raw = dylib_path.encode() + b'\0'
    name_off = 24
    pad = (-(name_off + len(raw))) % 8
    cmdsize = name_off + len(raw) + pad
    newcmd = struct.pack('<IIIIII', LC_LOAD_DYLIB, cmdsize, name_off, 0, 0, 0) + raw + b'\0'*pad
    avail = min_data_off - (lc_end - off)  # section offset 相对切片起点；padding 字节数
    print(f'  arm64e: ncmds={ncmds} sizeofcmds={sizeofcmds} lc_end=+{lc_end-off:#x} '
          f'min_data_off=+{min_data_off:#x} 可用 padding={avail} 需要={cmdsize}')
    if avail < cmdsize:
        raise RuntimeError('padding 不足，无法插入')
    # 写入：在 lc_end 处放新命令，更新 ncmds/sizeofcmds
    buf[lc_end:lc_end+cmdsize] = newcmd
    struct.pack_into('<II', buf, off+16, ncmds+1, sizeofcmds+cmdsize)
    return True

def main():
    inp, outp, dylib = sys.argv[1], sys.argv[2], sys.argv[3]
    buf = bytearray(open(inp,'rb').read())
    magic, = struct.unpack_from('>I', buf, 0)
    if magic in (FAT_MAGIC, FAT_MAGIC_64):
        nfat, = struct.unpack_from('>I', buf, 4)
        big = magic == FAT_MAGIC_64
        ent = 8
        found = False
        for i in range(nfat):
            if big:
                ct, cs, offv, size, align = struct.unpack_from('>iiQQI', buf, ent); ent += 32
            else:
                ct, cs, offv, size, align = struct.unpack_from('>iiIII', buf, ent); ent += 20
            if ct == CPU_ARM64 and (cs & 0xff) == CPU_SUBTYPE_ARM64E:
                print(f'arm64e 切片 @ {offv:#x} size={size:#x}')
                insert_into_macho(buf, offv, dylib)
                found = True
        if not found:
            raise RuntimeError('未找到 arm64e 切片')
    else:
        insert_into_macho(buf, 0, dylib)
    open(outp,'wb').write(buf)
    print('写出', outp, len(buf), '字节')

main()
