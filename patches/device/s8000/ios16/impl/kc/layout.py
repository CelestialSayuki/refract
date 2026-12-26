"""J71s 的预链接字典使用原有 ID/IDREF 格式，复用相同的长字符串。"""
import re

from patches.lib.kernel import Kernel


def compact(kernel):
    # 20H392 有多份完全相同的键盘映射。只共享字符串，不共享可变的匹配字典。
    match = re.search(rb"<key>NumLockKeyboardUsageMap</key>(<string>[^<]{900,}</string>)", kernel.xml)
    if not match or kernel.xml.count(match[1]) != 25:
        raise ValueError("J71s 预链接字符串布局不符")
    ident = str(max(map(int, kernel.ids)) + 1).encode()
    first = match[1].replace(b"<string>", b'<string ID="' + ident + b'">', 1)
    ref = b'<string IDREF="' + ident + b'"/>'
    return kernel.xml.replace(match[1], first, 1).replace(match[1], ref)


def apply(ctx, art, patch_id):
    kernel = Kernel(art)
    xml = compact(kernel)
    seg = next(s for s in kernel.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) >= len(kernel.xml):
        raise ValueError("没有释放预链接信息空间")
    data = bytearray(kernel.data)
    data[seg["fo"]:seg["fo"] + seg["fs"]] = xml.ljust(seg["fs"], b"\0")
    out = ctx.driver_work / "layout.raw"
    out.write_bytes(data)
    if Kernel(out).info != kernel.info:
        raise ValueError("共享预链接字符串后字典内容发生变化")
    ctx.patch_reports[patch_id] = {"saved": len(kernel.xml) - len(xml)}
    return out
