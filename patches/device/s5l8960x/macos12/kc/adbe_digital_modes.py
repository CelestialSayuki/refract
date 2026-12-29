"""AppleH6ADBE0 personality 补 TimingElements / ColorElements（1536×2048 @ 60 Hz）。"""
from patches.device.s5l8960x.macos12.kc.xnu_sites import DIGITAL_COLOR_ID, DIGITAL_TIMING_ID
from patches.lib.kernel.step import KernelStep

BUNDLE = b"<string>com.apple.driver.AppleH6ADBE0</string><key>IOKitPersonalities</key><dict><key>AppleADBE0-8960X</key><dict>"
WIDTH, HEIGHT, HZ = 1536, 2048, 60


def _i(key, value):
    return f"<key>{key}</key><integer>{value}</integer>"


def _b(key, value):
    return f"<key>{key}</key><{'true' if value else 'false'}/>"


def _color(ident, score):
    return ("<dict>" + _i("ID", ident) + _i("ElementType", 1) + _i("PixelEncoding", 0) + _i("Depth", 8)
            + _i("Colorimetry", 16) + _i("EOTF", 0) + _i("DynamicRange", 0) + _b("IsVirtual", False)
            + _i("Score", score) + "</dict>")


def elements():
    v_rate = HZ << 16
    h_rate = round(HEIGHT * HZ / 1000 * 65536)
    horizontal = ("<dict>" + _i("Active", WIDTH) + _i("PreciseSyncRate", h_rate)
                  + _i("SyncRate", h_rate) + _i("PixelRepetition", 0) + "</dict>")
    vertical = ("<dict>" + _i("Active", HEIGHT) + _i("PreciseSyncRate", v_rate)
                + _i("SyncRate", v_rate) + _i("PixelRepetition", 0) + "</dict>")
    timing = ("<dict>" + _i("ID", DIGITAL_TIMING_ID) + _i("ElementType", 0) + "<key>HorizontalAttributes</key>" + horizontal
              + "<key>VerticalAttributes</key>" + vertical + _b("IsVirtual", False) + _b("IsPreferred", True)
              + _b("IsOverscanned", False) + _i("Score", 1000) + "</dict>")
    colors = _color(DIGITAL_COLOR_ID, 2) + _color(DIGITAL_COLOR_ID + 1, 1)
    return f"<key>TimingElements</key><array>{timing}</array><key>ColorElements</key><array>{colors}</array>".encode()


class AdbeDigitalModes(KernelStep):
    id = "kc.adbe_digital_modes"
    feature = "macos"
    note = "AppleH6ADBE0 personality 加 TimingElements/ColorElements（1536×2048 @ 60 Hz）"

    def edit(self, ctx, ed):
        xml = ed.kernel.xml
        if xml.count(BUNDLE) != 1:
            raise ValueError("AppleH6ADBE0 personality 结构变化")
        at = xml.index(BUNDLE) + len(BUNDLE)
        ed.set_prelink_info(xml[:at] + elements() + xml[at:])
