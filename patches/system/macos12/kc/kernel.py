"""宿主 iOS 内核跑 macOS 用户态需要的内核补丁（按特征定位，与机型无关）。

实现在 patches/system/macos12/kc/<步骤>.py，build(input, workdir) -> report，
report["output_kernel"] 是输出内核。xnu 另需宿主挂钩点表：ports 的 xnu_sites 指向设备层模块；
kextport 另需 macOS KC（ports 的 derived 里声明 mac_kernel）。
"""
import importlib

from core.patch import Patch

STEPS = (
    ("lse_emul", "LSE/CAS/CASP/RCPC2/LDRAA/标量 FP16 陷入模拟"),
    ("syscalls", "nosys 不发 SIGSYS，只返回 ENOSYS"),
    ("kextport", "macOS kext 移植：IOHIDSystem、Sandbox 等（见 kextport/build.py）"),
    ("iosurface", "服务名/类名按 macOS 改：IOCoreSurfaceRoot → IOSurfaceRoot，IOAcceleratorES → IOAccelerator"),
    ("xnu", "iOS 裁掉的 xnu 功能编回（审计会话、setuid、SysV IPC、sendfile 等）；代码放 kextport 扩容留的空间"),
)


class MacosKernelStep(Patch):
    layer = "kc"
    step = None

    def apply(self, ctx, art):
        if self.step == "xnu":
            from patches.system.macos12.kc.xnu import build as xnu
            report = xnu.build(art, ctx.wk("macos_xnu"), importlib.import_module(ctx.t["xnu_sites"]))
        elif self.step == "kextport":
            from patches.system.macos12.kc.kextport import build as kextport
            report = kextport.build(art, ctx.wk("macos_kextport"), ctx.derived("mac_kernel"))
        else:
            module = importlib.import_module(f"patches.system.macos12.kc.{self.step}")
            options = {"sha512": bool(ctx.t.get("lse_sha512"))} if self.step == "lse_emul" else {}
            report = module.build(art, ctx.wk(f"macos_{self.step}"), **options)
        ctx.patch_reports[self.id] = report
        return report["output_kernel"]


_done = []
for _step, _note in STEPS:
    type(f"Macos_{_step}", (MacosKernelStep,), dict(
        id=f"kc.macos_{_step}", step=_step, note=_note, feature="macos", after=tuple(_done)))
    _done.append(f"kc.macos_{_step}")
