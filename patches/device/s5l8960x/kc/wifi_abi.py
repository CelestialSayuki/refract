"""16、17：给从 12.5.8 直接搬过去的 IO80211Family 接上用户态格式转换（wifi_abi.c）。

地址都是 12.5.8 的。合成时代码整段线性平移，两张处理函数表从搬好的分发代码里取。
"""
import struct
from pathlib import Path

from core import firmware
from patches.device.s5l8960x.kc.native_source import K12_PATH
from patches.lib.kernel import kcc
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes.transplant import HOSTS_BY_KIND, _alloc, _claims
from patches.lib.epitaxy.classes.kc import KC

FAMILY = "com.apple.iokit.IO80211Family"
CODE, SIZE = 0xfffffff007f64d28, 0x7a928                         # 12.5.8 里框架的代码
COPYIN, COPYOUT, POST = 0xfffffff007fb2794, 0xfffffff007fb4c08, 0xfffffff007fd6108
TABLES = dict(get_table=(0xfffffff007fb1f84, 0xfffffff007475f40), set_table=(0xfffffff007fb205c, 0xfffffff007476798))      # (取表地址的 adrp+add, 12 里的表)
KERNEL = dict(IOMalloc="_IOMalloc", IOFree="_IOFree", IOLog="_IOLog", bzero="_bzero", memmove="_memmove")
# 位置: (原指令，或原来 bl 到哪, 换成调谁)
SITES = {
    0xfffffff007fb1fac: (0xd63f0100, "wifi_get"),            # 分发处的 blr x8：处理函数
    0xfffffff007fb20a4: (0xd63f0300, "wifi_set"),            # blr x24
    0xfffffff007fab1f4: (COPYIN, "scan_in"),                 # 写 10
    0xfffffff007fab4f8: (COPYIN, "associate_in"),            # 写 20
    0xfffffff007fae2d4: (COPYIN, "service_in"),              # 写 120
    0xfffffff007fae314: (COPYOUT, "service_out"),
    0xfffffff007fa3c34: (COPYIN, "result_in"),               # 读 11
    0xfffffff007fa3dfc: (COPYOUT, "result_out"),
    0xfffffff007fa6e00: (COPYIN, "result_in"),               # 读 103
    0xfffffff007fa6e80: (COPYOUT, "result_out"),
    0xfffffff007fbd384: (POST, "wifi_post"),                 # 所有事件都经过这里排队
}


def install(source, version, output_dir):
    kc, old = KC(source), Kernel(firmware.get(K12_PATH))
    if FAMILY not in kc.k.kexts:
        raise ValueError(f"{FAMILY} 没有搬成，没法接格式转换")
    home = next(s for s in kc.k.ksegments(FAMILY) if s["name"] == "__TEXT_EXEC")
    word = lambda k, a: struct.unpack("<I", k.read(a, 4))[0]

    def moved(a):
        if not CODE <= a < CODE + SIZE <= CODE + home["vs"]:
            raise ValueError(f"{a:#x}: 不在 {FAMILY} 的代码里")
        return a - CODE + home["vm"]
    for site, (was, _) in SITES.items():
        want = was if was < 1 << 32 else isa.bl(site, was)
        if word(old, site) != want or word(kc.k, moved(site)) != want:
            raise ValueError(f"{site:#x}: 不是要换的那条指令")
    symbols = {n: kc.k.symbols()[s] for n, s in KERNEL.items()} | dict(old_copyin=moved(COPYIN), old_copyout=moved(COPYOUT), old_post=moved(POST))
    for name, (site, was) in TABLES.items():
        if isa.address_target(word(old, site), word(old, site + 4), site) != was:
            raise ValueError(f"{site:#x}: 不是取 {name}")
        symbols[name] = isa.address_target(word(kc.k, moved(site)), word(kc.k, moved(site) + 4), moved(site))
    objs = kcc.compile_sources([Path(__file__).with_name("wifi_abi.c")], Path(output_dir) / "wifi_abi", {"VERSION": version})
    claims = _claims(kc)
    code, size, _ = kcc.link(objs, home["vm"], home["vm"], symbols)
    at = _alloc(kc, len(code), 16, HOSTS_BY_KIND["code"], claims)[0]
    bss = _alloc(kc, size, 16, HOSTS_BY_KIND["data"], claims)[0]
    code, _, labels = kcc.link(objs, at, bss, symbols)
    data = bytearray(kc.k.data)
    for a, raw in ((at, code), *((moved(s), struct.pack("<I", isa.bl(moved(s), labels[to]))) for s, (_, to) in SITES.items())):
        o = kc.k.offset(a, len(raw))
        data[o:o + len(raw)] = raw
    out = Path(output_dir) / "kernel.wifi.raw"
    out.write_bytes(data)
    return str(out)
