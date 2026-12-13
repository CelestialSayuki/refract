"""在内核可执行段的零填充区里找一段不与已有内容重叠的代码空间。"""
import re


def allocate_hook(kernel, size):
    host = next(s for s in kernel.segs if s["name"] == "__TEXT_EXEC")
    start = max(s["addr"] + s["size"] for s in host["sections"])
    end = host["vm"] + host["fs"]
    claims = kernel.claims()
    for gap in re.finditer(rb"\0{%d,}" % size, kernel.read(start, end - start)):
        address = (start + gap.start() + 15) & ~15
        while address + size <= start + gap.end():
            if not any(address < hi and lo < address + size for lo, hi, _ in claims):
                return address
            address += 16
    raise ValueError("内核执行段没有可用的代码空间")


def allocate_section_padding(kernel, size, segment="__TEXT_EXEC"):
    """段内节与节之间的零填充（如 __hib_text 与 __text 之间）；离前一节尾留 0x100，权限按段（RX）。"""
    host = next(s for s in kernel.segs if s["name"] == segment)
    sections = sorted((s["addr"], s["addr"] + s["size"]) for s in host["sections"])
    for (_, end), (start, _) in zip(sections, sections[1:]):
        lo = (end + 0x10F) & ~0xF
        if lo + size <= start and not any(kernel.read(lo, start - lo)):
            return lo
    raise ValueError(f"{segment} 节间没有 {size:#x} 字节的零填充")


def allocate_prelink(kernel, size, near=None, reach=1 << 20):
    """Use only unclaimed, file-backed, zero padding of executable prelink text.

    Existing nonzero hooks are skipped, including hooks inserted by other
    stages. No metadata/pointer slides are needed: payloads are PC-relative.
    near: the cave must be within reach of this address (b.cond/cbz reach ±1MB).
    """
    host = next(s for s in kernel.segs if s["name"] == "__PLK_TEXT_EXEC")
    if not host["prot"] & 4:
        raise ValueError("__PLK_TEXT_EXEC 不可执行")
    lower, upper = host["vm"], host["vm"] + host["fs"]
    if near is not None:
        lower, upper = max(lower, near - reach + 16), min(upper, near + reach - size)
    claims = sorted((max(lower, lo), min(upper, hi)) for lo, hi, _ in kernel.claims()
                    if lo < upper and lower < hi)
    cursor = lower
    for lo, hi in claims + [(upper, upper)]:
        start = (cursor + 15) & ~15
        if start + size <= lo:
            gap = kernel.read(start, lo - start)
            # A previously allocated cave can occupy a prefix of the same gap.
            for offset in range(0, len(gap) - size + 1, 16):
                if not any(gap[offset:offset + size]):
                    return start + offset
        cursor = max(cursor, hi)
    raise ValueError(f"__PLK_TEXT_EXEC 没有 {size:#x} 字节的空闲代码空间")
