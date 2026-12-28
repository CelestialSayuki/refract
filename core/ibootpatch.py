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
