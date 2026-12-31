"""macOS 12 的 IOHIDSystem、Sandbox 等 kext 搬进宿主内核（见 build.py）。"""
from patches.lib.kernel.step import KernelStep


class Kextport(KernelStep):
    id = "kc.kextport"
    feature = "macos"
    after = ("kc.lse_emul", "kc.syscalls")
    note = "macOS kext 移植：IOHIDSystem、Sandbox 等"

    def build(self, ctx, source, work):
        from patches.system.macos12.kc.kextport.build import build
        return build(source, work, ctx.derived("mac_kernel"),
                     extra_kexts=ctx.t.get("macos_extra_kexts", ()))
