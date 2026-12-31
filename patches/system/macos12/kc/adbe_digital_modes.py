"""AppleMobileADBE0（A8X 在 AppleH7GADBE0 里，A8 在 AppleH7ADBE0 里，A7 在 AppleH6ADBE0 里）的 personality 补 TimingElements / ColorElements（macOS 的数字输出模式表）。

macOS IOMobileFramebufferGetSupportedDigitalOutModes 从 IOMFB 服务的注册表属性取这两个数组；
iOS 驱动不发布它们，CoreAnimation 就没有模式表，当前模式是哨兵 16383x16383。
CA（QuartzCore 0x28c490）对这类显示器要求 color 数 > 1 或 timing 数 >= 2 才建表，
所以放两个参数相同的 color：模式键与 color ID 无关，键相同的后者因 Score 不更高被丢弃（b.hs），C1 稳定胜出。
当前模式（getBlock 块 0x3f，hooks.S hk_adbe_getblock）返回 C1 / T1 的 ID；CA 随后按它 SetDigitalOutMode
（IOMFB 选择子 0x17 → ADBE0::setDigitalOutMode，hk_adbe_setmode 对这组 ID 空操作返回成功，失败 CA 会 abort）。

数值：面板原生 1536x2048（IOMFB/SkyLight 报的尺寸；横屏由 SkyLight 内部按 90° 合成，对外报 0°，
见 rootfs/native_rotation.py），60 Hz；
PreciseSyncRate/SyncRate 为 16.16 定点（垂直 Hz、水平 kHz，同 Apple Silicon 内屏）；
color 取 Apple 内屏的 RGB 8bit：PixelEncoding 0、Depth 8、Colorimetry 16、EOTF 0、DynamicRange 0。
"""
import re

from patches.system.macos12.kc.xnu_sites import DIGITAL_COLOR_ID, DIGITAL_TIMING_ID
from patches.lib.kernel.step import KernelStep
from patches.lib.model import hw

PERSONALITY = r"<string>{}</string><key>IOKitPersonalities</key><dict><key>AppleADBE0-\w+</key><dict>"      # 名字随芯片：8970X、8960X
WIDTH, HEIGHT, HZ = 1536, 2048, 60


def _i(key, value):
    return f"<key>{key}</key><integer>{value}</integer>"


def _b(key, value):
    return f"<key>{key}</key><{'true' if value else 'false'}/>"


def _color(ident, score):
    return ("<dict>" + _i("ID", ident) + _i("ElementType", 1) + _i("PixelEncoding", 0) + _i("Depth", 8)
            + _i("Colorimetry", 16) + _i("EOTF", 0) + _i("DynamicRange", 0) + _b("IsVirtual", False)
            + _i("Score", score) + "</dict>")


def elements(color_id=DIGITAL_COLOR_ID, timing_id=DIGITAL_TIMING_ID):
    v_rate = HZ << 16
    h_rate = round(HEIGHT * HZ / 1000 * 65536)
    horizontal = "<dict>" + _i("Active", WIDTH) + _i("PreciseSyncRate", h_rate) + _i("SyncRate", h_rate) + _i("PixelRepetition", 0) + "</dict>"
    vertical = "<dict>" + _i("Active", HEIGHT) + _i("PreciseSyncRate", v_rate) + _i("SyncRate", v_rate) + _i("PixelRepetition", 0) + "</dict>"
    timing = ("<dict>" + _i("ID", timing_id) + _i("ElementType", 0) + "<key>HorizontalAttributes</key>" + horizontal
              + "<key>VerticalAttributes</key>" + vertical + _b("IsVirtual", False) + _b("IsPreferred", True)
              + _b("IsOverscanned", False) + _i("Score", 1000) + "</dict>")
    colors = _color(color_id, 2) + _color(color_id + 1, 1)
    return f"<key>TimingElements</key><array>{timing}</array><key>ColorElements</key><array>{colors}</array>".encode()


class AdbeDigitalModes(KernelStep):
    id = "kc.adbe_digital_modes"
    feature = "macos"
    note = "ADBE0 personality 加 TimingElements/ColorElements（CA 当前显示模式）"

    def edit(self, ctx, ed):
        xml, bundle = ed.kernel.xml, hw(ctx)["display"]
        heads = list(re.finditer(PERSONALITY.format(re.escape(bundle)).encode(), xml))
        if len(heads) != 1:
            raise ValueError(f"{bundle} personality 结构变化")
        at = heads[0].end()
        xml = xml[:at] + elements() + xml[at:]
        ed.set_prelink_info(xml)
