"""rootfs 二进制的共用改写：核对原字节再改、重签、取 cdhash。各版本只写“改哪里、改成什么、为什么”。"""
import re
import struct
import subprocess
from pathlib import Path

PRESERVE = "--preserve-metadata=identifier,entitlements,requirements,flags"
PAGE_4K = ("--pagesize", "4096")                       # A7/A8 内核只认 4K 页签名，宿主 codesign 默认可能给 16K
SHA256 = ("--digest-algorithm=sha256",)
SHA1_SHA256 = ("--digest-algorithm=sha1,sha256",)


def _bytes(value):
    if isinstance(value, int):
        return value.to_bytes(4, "little")             # 一条指令
    return bytes.fromhex(value) if isinstance(value, str) else bytes(value)


def edit(data, sites, what):
    """sites = [(文件偏移, 原内容, 新内容)]，内容可以是 bytes、十六进制串或一条指令的整数。原地改 bytearray 并返回它。"""
    data = data if isinstance(data, bytearray) else bytearray(data)
    for offset, before, after in sites:
        before, after = _bytes(before), _bytes(after)
        if data[offset:offset + len(before)] != before:
            raise ValueError(f"{what} 不是补丁对应的版本：{offset:#x} 处原内容不符")
        data[offset:offset + len(after)] = after
    return data


def add_library(data, library):
    """在加载命令末尾加一条 LC_LOAD_DYLIB（library 不带开头的 /）；已有导入的序号不变。"""
    count, size = struct.unpack_from("<II", data, 16)
    name = ("/" + library).encode() + b"\0"
    length = (24 + len(name) + 7) & ~7
    command = struct.pack("<6I", 0xc, length, 24, 0, 0x10000, 0x10000) + name
    command += bytes(length - len(command))
    text = data.find(b"__text\0\0\0\0\0\0\0\0\0\0__TEXT")
    first, end = struct.unpack_from("<I", data, text + 48)[0], 32 + size
    if end + length > first or any(data[end:end + length]):
        raise ValueError(f"Mach-O 头部没有空间加入 /{library}")
    data[end:end + length] = command
    struct.pack_into("<II", data, 16, count + 1, size + length)


def sign(path, *options, entitlements=None, identifier=None, verify=False):
    """ad-hoc 重签（options 用上面的常量），权限置 0755。"""
    command = ["codesign", "-s", "-", "-f", *options]
    if identifier:
        command += ["--identifier", identifier]
    if entitlements:
        command += ["--entitlements", str(entitlements)]
    subprocess.run([*command, str(path)], check=True, capture_output=True)
    if verify:
        subprocess.run(["codesign", "--verify", "--strict", str(path)], check=True, capture_output=True)
    Path(path).chmod(0o755)


def sign_detached(path, identifier=None):
    """launchd 缓存这类 plist 的分离签名，写到旁边的 .sig 并返回其路径；launchd 按它的 cdhash 认，要进 TrustCache。"""
    signature = Path(f"{path}.sig")
    signature.unlink(missing_ok=True)
    name = ["--identifier", identifier] if identifier else []
    subprocess.run(["codesign", "-s", "-", "-f", "--timestamp=none", *name, "--digest-algorithm=sha1,sha256", *PAGE_4K,
                    "--detached", str(signature), str(path)], check=True, capture_output=True)
    subprocess.run(["codesign", "--verify", "--strict", "--detached", str(signature), str(path)],
                   check=True, capture_output=True)
    return str(signature)


def cdhash(path):
    info = subprocess.run(["codesign", "-dvvv", str(path)], capture_output=True, text=True).stderr
    found = re.search(r"CDHash=([0-9a-f]{40})", info)
    if found is None:
        raise ValueError(f"{path}: 读不到 CDHash")
    return found.group(1)
