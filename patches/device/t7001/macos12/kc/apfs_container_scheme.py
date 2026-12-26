"""APFS 容器改成 macOS 的 IOKit 层级：分区 → AppleAPFSContainerScheme → 合成整盘 AppleAPFSMedia → AppleAPFSContainer。

iOS 15 的 apfs personality 让 AppleAPFSContainer 直接匹配 APFS 分区（Content Hint 7C3457EF），卷名是 disk0s1sN；
macOS 用户态（diskutil、磁盘工具、apfs_boot_util、DiskArbitration）按 macOS 层级认盘：容器是整盘 diskX、卷是 diskXsN，
iOS 层级下 diskutil apfs list 报 -69603，磁盘工具也显示成分区下挂卷。
内核里 AppleAPFSContainerScheme / AppleAPFSMedia 的代码和 EF57347C 字符串都在，只是没有 personality（iOS 16 的
apfs 原生就是这套层级，卷名 disk1sN，见 t7000/ios16/dt/xnu22.py）。改法：
- iPad 用不到的 AppleAPFSRecovery personality 改成 AppleAPFSContainerScheme，匹配 7C3457EF 与 Recovery 两种分区；
- AppleAPFSContainer 改为匹配 Scheme 合成的 EF57347C 整盘。
只改启动 KC；SSH ramdisk 用另一个内核，卷名仍是 disk0s1sN。根设备名见 systems/macos12.py 的 root_device。
"""
from core.patch import Patch
from patches.lib.kernel.image import Kernel

PARTITION = b"7C3457EF-0000-11AA-AA11-00306543ECAC"
SYNTHESIZED = b"EF57347C-0000-11AA-AA11-00306543ECAC"
RECOVERY = b"52637672-7900-11AA-AA11-00306543ECAC"
CLASS = b"<key>IOClass</key><string>AppleAPFSContainer</string>"


def _hint(value):
    return b"<dict><key>Content Hint</key><string>" + value + b"</string></dict>"


def _block(xml, key):
    tag = b"<key>" + key + b"</key><dict>"
    if xml.count(tag) != 1:
        raise ValueError(f"{key.decode()} personality 结构变化")
    start = xml.index(tag)
    end = xml.index(b"</array>", start) + len(b"</array>")
    return start, end


def configure(xml):
    start, end = _block(xml, b"AppleAPFSContainer")
    region = xml[start:end]
    if region.count(CLASS) != 1 or region.count(_hint(PARTITION)) != 1:
        raise ValueError("AppleAPFSContainer personality 内容变化")
    xml = xml[:start] + region.replace(_hint(PARTITION), _hint(SYNTHESIZED)) + xml[end:]
    start, end = _block(xml, b"AppleAPFSRecovery")
    region = xml[start:end]
    if region.count(CLASS) != 1 or region.count(_hint(RECOVERY)) != 1:
        raise ValueError("AppleAPFSRecovery personality 内容变化")
    region = (region.replace(b"<key>AppleAPFSRecovery</key>", b"<key>AppleAPFSContainerScheme</key>")
              .replace(CLASS, b"<key>IOClass</key><string>AppleAPFSContainerScheme</string>")
              .replace(_hint(RECOVERY), _hint(PARTITION) + _hint(RECOVERY)))
    return xml[:start] + region + xml[end:]


class ApfsContainerScheme(Patch):
    id = "kc.apfs_container_scheme"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "APFS 容器用 macOS 层级（Scheme 合成整盘，卷名 diskXsN），diskutil/磁盘工具按 macOS 认盘"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        xml = configure(kernel.xml)
        seg = next(s for s in kernel.segs if s["name"] == "__PRELINK_INFO")
        if len(xml) > seg["fs"]:
            raise ValueError("prelink plist 超出段")
        data = bytearray(kernel.data)
        data[seg["fo"]:seg["fo"] + seg["fs"]] = xml.ljust(seg["fs"], b"\0")
        out = ctx.wk("kc.apfs-container-scheme.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
