"""tvOS 16.6 J42d KC 上的 N56 移植步骤（实现在 patches/system/ios16/impl/kc/<名字>.py；OWN_STEPS 在 patches/device/t7000/ios16/impl/kc）。

顺序固定：沙盒和 Wi-Fi 的补丁用 strip_tv 腾出来的地方，之后才扩容、搬驱动。
每步 build(input, workdir) -> report，report["output_kernel"] 是输出内核。
"""
import importlib

from core import firmware
from core.patch import Patch
from patches.shared.impl.model import device_model

# (步骤, feature, 硬依赖, 说明)
STEPS = (
    ("boot_volumes", "core", (), "System16/Data16 显式选卷"),
    ("rtbuddy_legacy", "core", (), "RTBuddy 旧版 ANS 桥"),
    ("legacy_sep", "core", (), "12 SEP 端点与凭据通道"),
    ("sks_rpc", "core", ("legacy_sep",), "新式 SKS → 12 v0 封装"),
    ("sks_data", "core", ("legacy_sep",), "APFS 媒体密钥走旧式记录"),
    ("art_wait", "core", (), "ARTStorage 等 SEP 加载不超时"),
    ("strip_tv", "core", (), "剥 tvOS 专用 kext 腾空间"),
    ("lse_emul", "core", (), "A8 上模拟 LSE 原子指令"),
    ("apfs_unenc", "core", (), "允许未加密 Data 卷"),
    ("pmu_null", "core", (), "AppleARMPMU 采样判空"),
    ("touch_personality", "core", (), "原机触摸 personality"),
    ("sandbox_builtin", "core", (), "内置 profile 缺失按无 profile 放行"),
    ("sandbox_protobox", "core", (), "关 Protobox"),
    ("sandbox_platform", "core", (), "平台 profile 换 iPhone 版"),
    ("sandbox_collection", "core", ("strip_tv",), "内置 profile 集合换 iPhone 版"),
    ("usb_device", "core", (), "按不支持 TRM 处理"),
    ("wlan_4345", "wifi", (), "BCM4345 Wi-Fi"),
    ("native_drivers", "core", ("strip_tv",), "扩容并搬入 15.8.8 和原机 12.5.8 的驱动"),
    ("paleinfo_runtime", "palera1n", (), "AMFI 私有调用 0x1000 导出运行时 paleinfo（照 15）"),
    ("palera1n", "palera1n", (), "palera1n KPF"),
)

# 这几步按机型取参数（device/<名>/model.py）或原机 12 内核
MODEL_STEPS = OWN_STEPS = {"touch_personality", "wlan_4345", "native_drivers"}

# 实现各版本共用（patches/shared/impl/kc/<名字>.py），build 多收一个版本名
SHARED_STEPS = {"boot_volumes", "rtbuddy_legacy", "paleinfo_runtime", "palera1n"}
STOCK = "j42d-20M73/kernel.raw"


class KcStep(Patch):
    layer = "kc"
    step = None

    def apply(self, ctx, art):
        home = "shared" if self.step in SHARED_STEPS else "device.t7000.ios16" if self.step in OWN_STEPS else "system.ios16"
        module = importlib.import_module(f"patches.{home}.impl.kc.{self.step}")
        if self.step == "palera1n":
            from core.jailbreak_mode import selected_mode
            report = module.build(firmware.get(STOCK), art, ctx.wk(self.step), selected_mode(ctx.t) or "rootless", ssv=False)
        elif self.step == "paleinfo_runtime":
            from core.jailbreak_mode import selected_mode
            report = module.build(art, ctx.wk(self.step), "ios16", "disk1", ctx.t["mounts"]["system_b"],
                                  selected_mode(ctx.t))
        elif self.step in SHARED_STEPS:
            report = module.build(art, ctx.wk(self.step), "ios16")
        elif self.step in MODEL_STEPS:
            report = module.build(art, ctx.wk(self.step), model=device_model(ctx))
        else:
            report = module.build(art, ctx.wk(self.step))
        ctx.patch_reports[self.id] = report
        return report["output_kernel"]


_done = []
for _step, _feature, _deps, _note in STEPS:
    type(_step, (KcStep,), dict(
        id=f"kc.{_step}", step=_step, feature=_feature, note=_note,
        requires=("kc.j42d_clean",) + tuple(f"kc.{d}" for d in _deps),
        after=tuple(_done)))
    _done.append(f"kc.{_step}")
