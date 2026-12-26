"""构建 ARM64 汇编，返回代码与符号偏移。"""
import shutil
import struct
import sys
from pathlib import Path

from . import log
from .tools import run


def _compiler():
    """macOS keeps its clang-backed ``cc``; Linux needs clang for ELF targets."""
    if sys.platform == "darwin":
        return "cc"
    clang = shutil.which("clang")
    if not clang:
        log.die("缺少 clang：Linux 构建 ARM64 汇编需要 clang（cc 通常是 GCC）")
    return clang


def assemble(source, output, defines=None):
    flags = [f"-D{k}" if v is None else f"-D{k}={v}" for k, v in (defines or {}).items()]
    run([_compiler(), "-target", "aarch64-none-elf", "-c", "-x", "assembler-with-cpp",
         *flags, str(source), "-o", str(output)])
    obj = output.read_bytes()
    section_offset = struct.unpack_from("<Q", obj, 40)[0]
    section_size, count, names_index = struct.unpack_from("<HHH", obj, 58)
    sections = [struct.unpack_from("<IIQQQQIIQQ", obj, section_offset + index * section_size)
                for index in range(count)]
    names_section = sections[names_index]
    names = obj[names_section[4]:names_section[4] + names_section[5]]
    text_index, text = next((index, section) for index, section in enumerate(sections)
                            if names[section[0]:].split(b"\0")[0] == b".text")
    if any(section[1] == 4 and section[7] == text_index and section[5] for section in sections):
        raise ValueError("ARM64 汇编包含未解析的重定位")
    code = bytearray(obj[text[4]:text[4] + text[5]])
    table = next(section for section in sections if section[1] == 2)
    strings_section = sections[table[6]]
    strings = obj[strings_section[4]:strings_section[4] + strings_section[5]]
    symbols = {}
    for offset in range(table[4], table[4] + table[5], 24):
        name, _, _, section, value, _ = struct.unpack_from("<IBBHQQ", obj, offset)
        if section == text_index:
            symbols[strings[name:].split(b"\0")[0].decode()] = value
    return code, symbols


def assemble_labels(source, work, defines=None):
    """汇编到 work 目录；符号去掉开头的下划线、丢掉 $x 之类的映射符号。"""
    Path(work).mkdir(parents=True, exist_ok=True)
    code, labels = assemble(Path(source), Path(work) / (Path(source).stem + ".o"), defines)
    return code, {name.lstrip("_"): at for name, at in labels.items() if not name.startswith("$")}
