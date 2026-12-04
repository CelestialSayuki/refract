"""在内核 __TEXT_EXEC 末尾的零填充区里找一段不与已有内容重叠的代码空间。"""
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
