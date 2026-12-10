"""给 tvOS 16.6 J42d KC 的 AppleMultitouchSPI 补 N61 触摸 personality。

参数逐项取自本机 12.5.8（16H88）原生内核的 `com.apple.driver.AppleMultitouchSPIN61`
（`AppleMultitouchSPI - C1,N61`）。与 N56 的模板对比，只有两处不同：

  IONameMatch          ["multi-touch,n61"]
  mt-merge-personality "C1F59,1"

寄存器地址、fll-mval、touch-size-id(2)、ref-clk-div-val(2)、parser-type(1)
等数值两边完全一致（已用 16H88 内核 __PRELINK_INFO 逐一核对），因此直接复用 N56 模板。
"""
from pathlib import Path

from patches.n56.ios16.impl.kc.touch_personality import (
    ANCHOR, EMPTY, KEXT, PERSONALITY as N56_PERSONALITY, _xml,
)
from patches.n56.shared.impl.common.macho import Kernel

KEY = "AppleMultitouchSPI - C1,N61"
PERSONALITY = {**N56_PERSONALITY,
               "IONameMatch": ["multi-touch,n61"],
               "mt-merge-personality": "C1F59,1"}


def build(input_path, output_dir):
    input_path, output_dir = Path(input_path), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    k = Kernel(input_path)
    if k.xml.count(ANCHOR + EMPTY) != 1:
        raise ValueError(f"{KEXT} 的 IOKitPersonalities 不是空 dict，或锚点不唯一")
    entry = f"<key>{KEY}</key>{_xml(PERSONALITY)}".encode()
    xml = k.xml.replace(ANCHOR + EMPTY, ANCHOR + b"<dict>" + entry + b"</dict>", 1)
    seg = next(s for s in k.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) > seg["fs"]:
        raise ValueError("新 plist 比 __PRELINK_INFO 还大")
    data = bytearray(k.data)
    data[seg["fo"]:seg["fo"] + seg["fs"]] = xml + bytes(seg["fs"] - len(xml))
    out = output_dir / "kernel.touch_n61.raw"
    out.write_bytes(data)
    return dict(output_kernel=str(out), kext=KEXT, personality=KEY,
                plist=dict(before=len(k.xml), after=len(xml), capacity=seg["fs"]))
