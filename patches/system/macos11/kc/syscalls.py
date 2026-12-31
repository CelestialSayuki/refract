"""没编进内核的系统调用只返回 ENOSYS，见 system/macos12/kc/syscalls.py。"""
from patches.system.macos12.kc import syscalls


class Syscalls(syscalls.Syscalls):
    id = "kc.syscalls"
