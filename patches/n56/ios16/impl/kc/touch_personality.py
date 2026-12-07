"""给 tvOS 16.6 J42d KC 的 com.apple.driver.AppleMultitouchSPI 补 N56 触摸 personality。

  build(input_path, output_dir) -> report  (report["output_kernel"])

tvOS 的 AppleMultitouchSPI 已含 AppleMultitouchN1SPI 类，但 IOKitPersonalities 是空 dict，没有任何 N56 匹配。
personality 取自 N56 原生内核 com.apple.driver.AppleMultitouchSPIN56 的 "AppleMultitouchSPI - C1,N56"
（iOS 15 的 kc.mt_n56 步骤用的也是这一条，只是挂在 J96 的 codeless kext 下）。字段与 15 完全一致，不做改动：
IONameMatch 对应 N56 DT 的 spi2/multi-touch compatible 首项；寄存器地址与 J96 相同；
没有 parser-options（15 N56 也没有）。

写入方式与 strip_tv 相同：只改 __PRELINK_INFO 的 plist 文本，段大小不变。
注意：这一步只解决 personality 匹配。DT 的 function-power_ana 指向 display-pmu,chestnut，
tvOS 内核里没有 AppleChestnutDisplayPMU，需另行移植（N66 15 内核里有），否则 start 会阻塞。
"""
from pathlib import Path
from xml.sax.saxutils import escape

from patches.n56.shared.impl.common.macho import Kernel

REPO = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
NATIVE_12_KERNEL = REPO / "ipsw/cache/derived/ios15-19H422/n56/kernel.raw"
KEXT = "com.apple.driver.AppleMultitouchSPI"
KEY = "AppleMultitouchSPI - C1,N56"
N61_KEY = "AppleMultitouchSPI - C1,N61"
PERSONALITY = {
    "IOClass": "AppleMultitouchN1SPI",
    "CFBundleIdentifier": KEXT,
    "IOProviderClass": "AppleARMSPIDevice",
    "IOCFPlugInTypes": {"0516B563-B15B-11DA-96EB-0014519758EF":
                        "AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin"},
    "fll-mval": 0x17d3,
    "clk32-clock-enable-addr": 0x10003518,
    "fw-execute-addr": 0x10003400,
    "fll-mval-addr": 0x10003060,
    "IONameMatch": ["multi-touch,n56"],
    "cal-dl-addr": 0x10009000,
    "mt-merge-personality": "C1F5A,1",
    "reset-deassert-delay": 15,
    "touch-size-id": 2,
    "parser-type": 1,
    "prox-cal-addr": 0x10009600,
    "HIDServiceSupport": True,
    "ref-clk-div-val": 2,
    "clk32-clock-enable-val": 1,
}
ANCHOR = (f"<key>CFBundleIdentifier</key><string>{KEXT}</string>"
          "<key>IOKitPersonalities</key>").encode()
EMPTY = b"<dict></dict>"


def _xml(value):
    if value is True:
        return "<true/>"
    if isinstance(value, int):
        return f'<integer size="64">{value:#x}</integer>'
    if isinstance(value, str):
        return f"<string>{escape(value)}</string>"
    if isinstance(value, list):
        return "<array>" + "".join(_xml(v) for v in value) + "</array>"
    return "<dict>" + "".join(f"<key>{escape(k)}</key>{_xml(v)}" for k, v in value.items()) + "</dict>"


def native_n61_personality(native_kernel=NATIVE_12_KERNEL):
    native = Kernel(native_kernel)
    entry = native.kexts["com.apple.driver.AppleMultitouchSPIN61"]["IOKitPersonalities"][N61_KEY]
    if (entry.get("IONameMatch") != ["multi-touch,n61"]
            or entry.get("IOClass") != "AppleMultitouchN1SPI"
            or entry.get("CFBundleIdentifier") != KEXT
            or entry.get("IOProviderClass") != "AppleARMSPIDevice"
            or entry.get("mt-merge-personality") != "C1F59,1"):
        raise ValueError("native touch personality does not match N61")
    return entry


def build(input_path, output_dir, model="N56", native_kernel=NATIVE_12_KERNEL):
    input_path, output_dir = Path(input_path), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    k = Kernel(input_path)
    if k.xml.count(ANCHOR + EMPTY) != 1:
        raise ValueError(f"{KEXT} 的 IOKitPersonalities 不是空 dict，或锚点不唯一")
    if model == "N61":
        key, personality = N61_KEY, native_n61_personality(native_kernel)
    else:
        key, personality = KEY, PERSONALITY
    entry = f"<key>{escape(key)}</key>{_xml(personality)}".encode()
    xml = k.xml.replace(ANCHOR + EMPTY, ANCHOR + b"<dict>" + entry + b"</dict>", 1)
    seg = next(s for s in k.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) > seg["fs"]:
        raise ValueError("新 plist 比 __PRELINK_INFO 还大")
    data = bytearray(k.data)
    data[seg["fo"]:seg["fo"] + seg["fs"]] = xml + bytes(seg["fs"] - len(xml))
    out = output_dir / f"kernel.touch_{model.lower()}.raw"
    out.write_bytes(data)
    return dict(output_kernel=str(out), kext=KEXT, personality=key,
                plist=dict(before=len(k.xml), after=len(xml), capacity=seg["fs"]))
