"""iBEC/iBoot root-matching 补丁（替代 kairos 的 -d）。

把 iBoot 里按 IOMedia / Partition ID 匹配根卷的那段 IOKit 匹配字典，改成按
BSD Name = disk0s1s<分区> 匹配，并相应改两条指令，让 iBEC 启动指定分区。
移植自 edwin170/kairos 的 set_rootdev；按本项目实际 ship 的二进制逐字节对齐
（该版本无上游源码里的 iOS 11 偏移特判，统一走 ref-0x2C / ref-0xC）。
"""
from . import patchfinder as pf

# kairos 据以定位的原始匹配字典（含结尾 NUL，共 147 字节）
_OLD_DICT = (b'<dict><key>IOProviderClass</key><string>IOMedia</string>'
             b'<key>IOPropertyMatch</key><dict><key>Partition ID</key>'
             b'<integer>%u</integer></dict></dict>\x00')


def set_rootdev(data, part):
    """data: 解密后的 iBEC；part: 根分区号（int 或 str）→ 打完补丁的 bytes。"""
    part = str(part)
    buf = bytearray(data)
    loc = buf.find(_OLD_DICT)
    if loc < 0:
        raise ValueError("iBEC 里找不到 root-matching 字典字符串")
    ref = pf.xref64(buf, 0, len(buf), loc)
    if not ref:
        raise ValueError("iBEC 里找不到 root-matching 字典的 xref")

    # 重写匹配字典：snprintf(loc, 146, 模板, part)，即最多 145 字符 + 1 个 NUL，
    # 其余旧字节原样保留（新串更短，尾部旧内容被 NUL 截断，不影响 C 字符串）。
    new = (b'<dict ID="0"><key>IOProviderClass</key><string ID="1">IOService'
           b'</string><key>BSD Name</key><string ID="2">disk0s1s'
           + part.encode() + b'</string></dict>')
    new = new[:145] + b'\x00'
    buf[loc:loc + len(new)] = new

    # 两条指令：mov w0, #0（返回值占位）和 mov_w0_disk（分区号编码，仅取首位数字，
    # 与工具一致）。
    pf.w32(buf, ref - 0x2C, 0x52800000)
    pf.w32(buf, ref - 0xC, 0x52800100 | (ord(part[0]) - ord("0")))
    return bytes(buf)


# ---- iBoot64Patcher -n 找错函数时的纠正 ----
_RET0 = bytes.fromhex("000080d2c0035fd6")            # mov x0, #0; ret
_NVRAM_NAMES = (b"auto-boot", b"boot-args", b"debug-uarts")


def _nvram_whitelist(data):
    """iBEC 里按白名单放行 setenv 的函数偏移：它引用以 auto-boot、boot-args、debug-uarts 开头的指针表。
    认不出（别的 iBoot 版本写法不同）返回 None。"""
    names = [data.find(b"\0" + n + b"\0") + 1 for n in _NVRAM_NAMES]
    if 0 in names:
        return None
    base = int.from_bytes(data[0x300:0x308], "little")          # 加载地址
    table = data.find(b"".join((base + n).to_bytes(8, "little") for n in names))
    ref = pf.xref64(data, 0, len(data), table) if table >= 0 else 0
    return pf.bof64(data, max(ref - 0x40, 0), ref) or None if ref else None


def fix_nvram_unlock(original, patched):
    """iBoot64Patcher -n 应当让三个函数直接返回 0，第一个是 setenv 的白名单。J96 的 15.8.8 iBEC 上它把
    第一个找成了更靠前的一个加载 Trustcache 的函数：setenv 写不进自定义变量（refract-id），那个函数也被废掉。
    只在正好是这种情况时纠正（还原错的，补上对的），其余一律原样返回。"""
    right = _nvram_whitelist(original)
    if right is None or patched[right:right + 8] == _RET0:
        return patched
    done = [o for o in range(0, len(original) - 7, 4)
            if patched[o:o + 8] == _RET0 and original[o:o + 4] != _RET0[:4] and original[o + 4:o + 8] != _RET0[4:]]
    if len(done) != 3 or not done[0] < right < done[1]:
        return patched
    wrong, buf = done[0], bytearray(patched)
    buf[wrong:wrong + 8] = original[wrong:wrong + 8]
    buf[right:right + 8] = _RET0
    return bytes(buf)


if __name__ == "__main__":                           # SSHRD 脚本用：解密的 iBEC、打完补丁的 iBEC（原地改）
    import sys
    from pathlib import Path
    _out = Path(sys.argv[2])
    _out.write_bytes(fix_nvram_unlock(Path(sys.argv[1]).read_bytes(), _out.read_bytes()))
