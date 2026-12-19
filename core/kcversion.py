"""内核版本串：编译时间改成这次 KC 重组的时间，分支 RELEASE_ARM64_<芯片> 改成 REFRACT_ARM64_<芯片>。
芯片取设备原机官方内核串里的写法（J81 官方写 T7000，不管硬件是 T7001）：设备配置有 `kernel_chip` 就用它（J72 的 13 内核底子是 A8 的，串里是 T7000，要改成 S5L8960X），没有就沿用内核里原有的。

内核里这个串有两份相邻的拷贝：前一份没有任何引用（代码 adrp/adr、数据指针、符号表都查过），后一份是 `version`。
后一份就地改写，芯片名比原来长时吃掉它后面的对齐零字节（引用都指向串首，不受影响）；前一份是死拷贝，整份清零。
"""
import re
import time

VERSION = re.compile(rb"Darwin Kernel Version [0-9.]+: [A-Z][a-z]{2} [A-Z][a-z]{2} [ 0-9][0-9] [0-9:]{8} [A-Z]{3,5} [0-9]{4}"
                     rb"; root:xnu-[^/\0]+/RELEASE_ARM64_\w+")
OLD = re.compile(rb"(Darwin Kernel Version [0-9.]+: )[^;]+(; root:xnu-[^/\0]+/)RELEASE_ARM64_(\w+)")


def stamp(src, dst, chip=None, now=None):
    """读 src 的 raw 内核，改写版本串后写到 dst；返回版本串。"""
    data = bytearray(open(src, "rb").read())
    when = time.localtime(now)
    if len(time.strftime("%Z", when)) != 3:      # 时区缩写不是 3 个字母会撑长日期字段：改用 UTC
        when = time.gmtime(now)
    date = time.strftime("%a %b %e %H:%M:%S %Z %Y", when).encode()
    copies = [m for m in VERSION.finditer(bytes(data))]
    if not copies or len(copies) > 2:
        raise ValueError(f"内核里的版本串有 {len(copies)} 份，只认 1~2 份")
    live = copies[-1]
    head, root, old_chip = OLD.match(live.group()).groups()
    new = head + date + root + b"REFRACT_ARM64_" + (chip.upper().encode() if chip else old_chip)
    end = live.end()
    room = len(data[end:end + 64]) - len(data[end:end + 64].lstrip(b"\0"))   # 串尾 NUL 起的连续零字节
    if len(new) + 1 > len(live.group()) + room:
        raise ValueError(f"版本串 {len(new)} 字节放不下：原 {len(live.group())} 字节，后面只有 {room} 个零字节")
    data[live.start():live.start() + len(new) + 1] = new + b"\0"
    for dead in copies[:-1]:
        if dead.end() + 1 != live.start():
            raise ValueError("两份版本串不相邻，不能确定哪份是死拷贝")
        data[dead.start():dead.end() + 1] = bytes(dead.end() + 1 - dead.start())
    open(dst, "wb").write(data)
    return new.decode()
