"""16、17 直搬的无线部分：连 12.5.8 的 corecapture 和 IO80211Family 一起搬（原因见 common.py 的 OLD_WIFI），用户态格式转换见 wifi_abi.py。"""
from patches.device.s5l8960x.kc import common as C
from patches.lib.kernel.image import Kernel

CAPTURE, FAMILY = C.OLD_WIFI
CORE = "com.apple.driver.AppleBCMWLANCoreLegacy"
BUS = [f"com.apple.driver.AppleBCMWLAN{x}" for x in ("BusInterfaceHSIC", "BusInterfaceHSICShim", "HSICDevice")]
FIELDS = {("IO80211PeerManager", 0x80): "IO80211VirtualInterface", ("IO80211PeerManager", 0x88): "IO80211Interface"}
SITES = {
    **dict.fromkeys((0xfffffff007f99b88, 0xfffffff007f73dfc, 0xfffffff007f96748, 0xfffffff007f97338, 0xfffffff007f977e8, 0xfffffff007f97c6c, 0xfffffff007f9821c, 0xfffffff007f987a0,
                     0xfffffff007f9a12c, 0xfffffff007f9b1f0, 0xfffffff007f9d798, 0xfffffff007f9ed6c, 0xfffffff007f9f120, 0xfffffff007f9f294), "IO80211Interface"),
    **dict.fromkeys((0xfffffff0080a96dc, 0xfffffff0080a990c), "IOMemoryDescriptor"),
}
# 后一个是命令门回调，分析的可达范围没盖到，账本也不报
RECEIVERS = {0xfffffff007fc6644: {0: "IO80211VirtualInterface"}, 0xfffffff007fd5f1c: {1: "IO80211Controller"}}
_KERNEL = {"OSKext", "IODTNVRAM", "IONVRAMController", "IOCPUInterruptController", "IOSharedInterruptController", "IOUserIterator", "IODTPlatformExpert"}
_DRIVER = _KERNEL | {"IOSkywalkBSDClient", "AppleARMIO", "IOSlowAdaptiveClockingManager", "AppleARMCFIFlashController", "AppleARMNORFlashController", "AppleARMSPMIDevice",
                     "AppleARMSPIFlashController", "AppleARMNORFlashDevice", "IOReportHub", "IOUSBHostIOSource", "AppleUSBHostController", "AppleUSBHostPort"}
ABSENT = {**dict.fromkeys((CAPTURE, FAMILY), _KERNEL), **dict.fromkeys((CORE, *BUS), _DRIVER)}
# 12 的内核函数 → 名字。_kev_post_msg 自动会配到多一个参数的内部函数
NAMES = {
    0xfffffff007a8d07c: "_kev_post_msg",
    0xfffffff0077f7bd0: "_bpf_tap_out",
    0xfffffff0077f7c3c: "_bpf_tap_in",
    0xfffffff00785da24: "_ifnet_lladdr",
    0xfffffff00785dbd4: "_ifnet_lladdr_copy_bytes",
    0xfffffff007ab5568: "_proc_suser",
    0xfffffff007720414: "___memmove_chk",
    0xfffffff00781d744: "_ifnet_start",
    0xfffffff00781f1e0: "_ifnet_dequeue_service_class_multi",
    0xfffffff00781f61c: "_ifnet_event",
    0xfffffff007822984: "_ifnet_attach",
    0xfffffff00782617c: "_ifnet_detach",
    0xfffffff00782adb0: "_ether_del_proto",
    0xfffffff00782ae5c: "_ether_add_proto",
    0xfffffff00785a3b8: "_ifnet_allocate_extended",
    0xfffffff00785b14c: "_ifnet_set_eflags",
    0xfffffff00785e234: "_ifnet_remove_multicast",
    0xfffffff00785f648: "_ifnet_get_local_ports_extended",
    0xfffffff00785f81c: "_ifnet_notice_master_elected",
    0xfffffff007ab3984: "_proc_self",
    0xfffffff007ab4884: "_proc_selfpid",
    0xfffffff007ae6b24: "_mbuf_dup",
    0xfffffff007ae72d0: "_mbuf_inet_cksum",
    0xfffffff007ae8468: "_mbuf_set_traffic_class",
    0xfffffff007ae8798: "_mbuf_get_service_class",
    0xfffffff007ae8fe8: "_mbuf_get_timestamp_requested",
    0xfffffff007af4b3c: "_enodev",
    0xfffffff007af4b44: "_enodev_strat",
    0xfffffff007af8da8: "_selrecord",
    0xfffffff007af8e5c: "_selwakeup",
    0xfffffff007af8ec0: "_selthreadclear",
    0xfffffff007bdb270: "_cdevsw_remove",
    0xfffffff007c24be0: "_aes_decrypt_key",
    0xfffffff007c26810: "_IOMallocAligned",
    0xfffffff007c35874: "__ZN15IORegistryEntry9makePlaneEPKc",
    0xfffffff007c4c534: "__ZN9IOService23registryEntryIDMatchingEyP12OSDictionary",
    0xfffffff007c708f8: "__ZN10IOWorkLoopC2EPK11OSMetaClass",
    0xfffffff0075fa0d0: "_IOMallocData",
    0xfffffff00785e20c: "_ifnet_add_multicast",
    0xfffffff00785f760: "_ifnet_notice_node_presence",
    0xfffffff00781dfd0: "_ifnet_enqueue",
    0xfffffff00782b260: "_ether_demux",
    0xfffffff00782b5dc: "_ether_frameout",
}
ETHERNET = {16: 0xfffffff006dc6bc0, 17: 0xfffffff006da7a70}                                   # IOEthernetInterface 的虚表
CLEAR = (0xb4000080, 0x3800143f, 0xf1000400, 0x54ffffc1, 0xd65f03c0)                         # corecrypto 的清零函数，新内核里没有单独一份


def apply(out, version):
    symbols, at = Kernel(C.new(version)).symbols(), out["ORDER"].index("wlan")
    merge = lambda name, more: out.__setitem__(name, {**out.get(name, {}), **more})
    out["ORDER"] = [*out["ORDER"][:at], CAPTURE, FAMILY, *out["ORDER"][at:]]
    out["REPLACED"], out["NOOP_OWNERS"] = frozenset((CAPTURE, FAMILY)), set()
    out["CODE_EDITS"] = {b: rows for b, rows in out["CODE_EDITS"].items() if b != CORE}      # 框架也是 12 的，ioctl 号不用换
    merge("FIELD_SEEDS", FIELDS)
    merge("SITE_SEEDS", SITES)
    merge("RECEIVER_SEEDS", {FAMILY: RECEIVERS})
    out["ABSENT"] = {b: out["ABSENT"].get(b, set()) | ABSENT.get(b, set()) for b in {*out["ABSENT"], *ABSENT}}
    out["MANUAL"] = {**{a: symbols[n] for a, n in NAMES.items()}, **out["MANUAL"], 0xfffffff0073f3c20: ETHERNET[version]}
    merge("WRITTEN", {0xfffffff007d87d2c: CLEAR})
