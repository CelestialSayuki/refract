"""macOS 的 Wi-Fi 程序用 iOS 的 IO80211 驱动：一是 ioctl 权限，二是扫描。

== 权限 ==
apple80211 ioctl（SIOCGA80211/SIOCSA80211）的权限按 macOS 的分工：读（GET）谁都能发，写（SET）要 root。

iOS 的 IO80211Family 只放行带 com.apple.wlan.authentication 的进程（root 也不行，返回 EACCES）。macOS 上
CoreWLAN/Apple80211 由各应用进程直接发 GET（Setup Assistant、系统设置、菜单栏），Apple80211GetIfListCopy 对每块
网卡探一次 ioctl，全被拒就报 -3903（没有 Wi-Fi 网卡）；关电、断开、关联、信道/国家码/功率、建 AWDL/P2P 接口这些
SET 在 macOS 上只有 root 的 airportd 发，普通进程发了内核回 EPERM。早先把权限检查整个改成恒真，任何进程（含沙盒里的、
非 root 的）都能发 SET，直接打进 iOS 驱动的参数解析，这里收回来。

权限检查函数 CHECK 没有参数（各 ioctl 入口共用；iPadOS 15.8.8 19H422，地址按 J81 的内核写，别的机型换算）：
    p = proc_self(); if (!p) return 1;
    ok = 1; if (AMFI 查 p 的 entitlement "com.apple.wlan.authentication" 出错 || !ok) ok = (proc_pid(p) == 0);
    proc_rele(p); return ok;
1. 兜底那次 bl proc_pid（经桩，GOT 里是 _proc_pid）换成 bl _proc_suser：proc_suser(p) 是 root 时返回 0，于是
   CHECK = 有 entitlement 或 euid 为 0（内核线程也是 root，原来放行的 pid 0 照样放行）。
2. 三个带 ioctl 命令字的调用点把 bl CHECK 换成 bl 各自的 cave：命令是 SIOCGA80211 一族（'i' 201、带 IOC_OUT 位，
   尺寸 0x20/0x28/0x30 不论）直接返回 1，其余 b CHECK。命令字在调用者的被调用者保存寄存器里（x20/x20/x21），
   调用点 1、3 后面按 64 位比较命令字，高 32 位不为 0 时不当 GET；调用点 2 的命令字是 32 位参数（后面 cmp w20），
   高 32 位可能是垃圾，只看低 32 位。cave 只用 x16/x17（调用点本来就是 bl，x0-x18 随便改）。
另有一个调用 CHECK 的包装函数（0xfffffff0062319a0，没有带命令字，内核里也找不到对它的引用），只吃到第 1 条：
entitlement 或 root。

== 扫描 ==
Wi-Fi 扫描按 macOS 的约定工作（iOS IO80211ScanManager 和 macOS airportd 的三处差异）。

1. startScan 调 isScanDisallowedByAwdl：AWDL 活动且请求 flags（scan_data+0x648）不带 0x20（SCAN_LOW_LATENCY）
   时把 scan_type 改成 FAST_SCAN（只读缓存）。macOS airportd 开机就拉起 awdl0，请求从不带 0x20，
   缓存为空 → 0 个网络。改成恒返回 0（不降级）。
2. getScanResult 结果取完时返回 0xe0820446（Family Last Scan Result）。iOS 的 Apple80211Scan 认它和 EIO，
   macOS airportd 内置的 Apple80211Scan 只认 EIO(5)，其它值当失败并丢掉已取到的结果。改成返回 5
   （错误表里这个码对应的 errno 本来就是 5）。
   改的这条 orr 前面紧挨着 mov w8, #0x444; movk w8, #0xe082, lsl #16，三条连着只产出 0xe0820446 这一个值，
   而且是 w19（返回值）在这条路径上唯一的赋值：只有"取完"这条出口受影响，其它返回值原样。三条一起核对，
   前两条原样写回，常量的来源变了就拒绝打补丁。
3. 只读缓存的请求（FAST_SCAN）完成时不发 SCAN_CACHE_UPDATED(15)。iOS 的 scanDone 把驱动里的旧结果重读一遍就发 15；
   macOS airportd 收到 15 会在 5 秒后用 FAST_SCAN 读缓存（__update80211dCountryCodes），于是每 5 秒自己触发一圈。
   locationd 每次都当成刚扫过，把 60 秒重扫的计时重置，热点过期后一直没有位置。真正的扫描照常发 15。
"""
import struct

from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep
from patches.lib.epitaxy import isa
from patches.system.macos12.kc import _sites

CHECK = 0xfffffff00620b084
CHECK_HEAD = (0xD100C3FF, 0xA9014FF4)               # sub sp, sp, #0x30; stp x20, x19, [sp, #0x10]
ENT_TEXT = b"com.apple.wlan.authentication\0"
# 字符串在 IO80211Family 的 __cstring（__PRELINK_TEXT 内）；kc.kextport 扩容会把 __PRELINK_TEXT 整段下移，
# 所以不能按固定地址读，改为从 CHECK 里的 adrp+add 解码出实际引用的地址再核对内容。
ENT_SCAN_WORDS = 32                                 # 在 CHECK 开头这么多条指令里找 adrp+add
FALLBACK = 0xfffffff00620b0dc                       # bl proc_pid 桩；后两条 cmp w0, #0; cset w8, eq
FALLBACK_TAIL = (0x7100001F, 0x1A9F17E8)
PROC_PID_GOT = 0xfffffff006e8b778                   # 那个桩取的 GOT 项，应当是 _proc_pid
# (调用点, 命令字寄存器, 是否按 64 位看, (相对调用点的偏移, 原指令) 用来核对命令字确实在那个寄存器)
SITES = (
    (0xfffffff006203310, 20, True, ((-0x2c, 0xF9400054),      # ldr x20, [x2]
                                    (4, 0x370000E0),          # tbnz w0, #0, 放行
                                    (0x34, 0xEB08029F))),     # cmp x20, x8（x8 = 0xc02869c9）
    (0xfffffff0062315ac, 20, False, ((-0x28, 0xAA0103F4),     # mov x20, x1
                                     (4, 0x370000E0),         # tbnz w0, #0, 放行
                                     (0x34, 0x6B08029F))),    # cmp w20, w8（w8 = 0xc02869c9）
    (0xfffffff00626c658, 21, True, ((-0x20, 0x926CFAA8),      # and x8, x21, #~0x80000
                                    (4, 0x37000160))),        # tbnz w0, #0, 放行
)
SCAN_SITES = (
    (0xfffffff0062649e8, (0xD10343FF, 0xA9076FFC), (0x52800000, 0xD65F03C0)),   # isScanDisallowedByAwdl → mov w0,#0; ret
    (0xfffffff006266948, (0x52808888, 0x72BC1048, 0x321F0113),                 # mov w8,#0x444; movk w8,#0xe082,lsl#16;
     (0x52808888, 0x72BC1048, 0x528000B3)),                                    # orr w19,w8,#2 → mov w19,#5
)
# scanDone 里发 SCAN_DONE(10) 之前（x20 = 完成的请求，非空；w22 = 有结果，后面 cbz w22 跳过发 15）。
# 请求 +0x10 是单个扫描的参数、+0x898 是多 SSID 扫描的参数，没用到的那份是 0；scan_type 各在 +0x34、+0x200。
SCAN_DONE_SITE = 0xfffffff006266d68
SCAN_DONE_WORDS = (0x52821908, 0x38286A9F, 0xF9400A68, 0xF9401D00, 0x52800141, 0x52800002)   # mov w8, #0x10c8; strb wzr, [x20, x8]; …; mov w1, #10
SCAN_DONE_CACHED = (
    0x340000D6,                                     # cbz w22, 1f
    0xB9404688,                                     # ldr w8, [x20, #0x44]
    0xB94A9A89,                                     # ldr w9, [x20, #0xa98]
    0x71000D1F,                                     # cmp w8, #3（FAST_SCAN）
    0x7A431924,                                     # ccmp w9, #3, #4, ne
    0x1A9603F6,                                     # csel w22, wzr, w22, eq
    SCAN_DONE_WORDS[0],                             # 1: 被换掉的那条
)
STUB_WORDS = 10                                     # 64 位版的长度；32 位版少两条，按 10 条分配


def _adrp_add_targets(word, pc0, count):
    """CHECK 开头 count 条指令里所有 adrp xN + add xN, xN, #imm 组合指向的地址。"""
    words = [word(pc0 + 4 * i) for i in range(count)]
    found = []
    for i, w in enumerate(words):
        if w & 0x9F000000 != 0x90000000:                                # adrp
            continue
        rd = w & 31
        page = isa.adr_target(w, pc0 + 4 * i)
        for j in range(i + 1, min(i + 4, count)):
            v = words[j]
            if v & 0xFF800000 == 0x91000000 and (v >> 5) & 31 == rd and v & 31 == rd:   # add xN, xN, #imm12（sh=0）
                found.append((page + ((v >> 10) & 0xFFF)) & 0xFFFFFFFFFFFFFFFF)
                break
    return found


def _stub(pc, reg, wide, check):
    """返回 cave 指令：GET 一族返回 1，其余 b CHECK。"""
    body = []
    if wide:
        body += [0xD360FC10 | reg << 5, ("cbnz x16", None)]            # lsr x16, xR, #32; cbnz x16, 1f
    body += [0x12003C10 | reg << 5,                                    # and w16, wR, #0xffff
             0x528D3931,                                               # mov w17, #0x69c9（'i' 201）
             0x6B11021F,                                               # cmp w16, w17
             ("b.ne", None),                                           # b.ne 1f
             ("tbz", reg),                                             # tbz wR, #30, 1f（不带 IOC_OUT）
             0x52800020,                                               # mov w0, #1
             0xD65F03C0]                                               # ret
    tail = 4 * len(body)                                               # 1: b CHECK
    words = []
    for i, w in enumerate(body):
        if isinstance(w, tuple):
            kind, arg = w
            w = {"cbnz x16": isa.cbz(4 * i, tail, 16, nonzero=True), "b.ne": isa.b_cond(4 * i, tail, 1),
                 "tbz": isa.encode_pc(0x36F00000 | (arg or 0), 4 * i, tail, 14, 5)}[kind]
        words.append(w)
    words.append(isa.b(pc + tail, check))
    return words


class Wlan(KernelStep):
    id = "kc.wlan"
    feature = "macos"
    # 别的内核版本填自己的（macos11）；最后一项是 None 时不改缓存更新通知
    layout = (CHECK, FALLBACK, PROC_PID_GOT, SITES, SCAN_SITES, SCAN_DONE_SITE)
    note = "macOS 的 Wi-Fi 程序：读状态不要授权（写要 root 或授权），扫描不降级成只读缓存、结束码和缓存更新通知按 macOS 的约定"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        check, fallback, proc_pid_got, sites, scan_sites, scan_done = _sites.at(ctx, self.layout)
        word = lambda va: struct.unpack_from("<I", data, kernel.offset(va, 4))[0]
        if tuple(word(check + 4 * i) for i in range(2)) != CHECK_HEAD:
            raise ValueError("IO80211 ioctl 权限检查函数变化")
        ents = []
        for va in _adrp_add_targets(word, check, ENT_SCAN_WORDS):
            try:
                if kernel.read(va, len(ENT_TEXT)) == ENT_TEXT:
                    ents.append(va)
            except ValueError:
                pass
        if len(ents) != 1:
            raise ValueError(f"IO80211 ioctl 权限检查查的 entitlement 变化（CHECK 里指向 {ENT_TEXT[:-1].decode()} 的引用有 {len(ents)} 处）")
        if word(fallback) >> 26 != 0x25 or tuple(word(fallback + 4 + 4 * i) for i in range(2)) != FALLBACK_TAIL:      # 0x25：bl
            raise ValueError("IO80211 ioctl 权限检查的兜底判断变化")
        symbols = kernel.symbols()
        if "_proc_pid" not in symbols or "_proc_suser" not in symbols:
            raise ValueError("内核缺符号 _proc_pid / _proc_suser")
        if struct.unpack_from("<Q", data, kernel.offset(proc_pid_got, 8))[0] != symbols["_proc_pid"]:
            raise ValueError("IO80211 权限检查兜底调的不是 proc_pid")
        for site, reg, wide, context in sites:
            if word(site) != isa.bl(site, check):
                raise ValueError(f"IO80211 ioctl 调用点 {site:#x} 不是 bl 权限检查")
            for delta, old in context:
                if word(site + delta) != old:
                    raise ValueError(f"IO80211 ioctl 调用点 {site:#x}{delta:+#x} 指令变化（命令字寄存器对不上）")

        struct.pack_into("<I", data, kernel.offset(fallback, 4), isa.bl(fallback, symbols["_proc_suser"]))
        cave = allocate_prelink(kernel, 4 * STUB_WORDS * len(sites), near=check, reach=1 << 27)
        for n, (site, reg, wide, _) in enumerate(sites):
            pc = cave + 4 * STUB_WORDS * n
            stub = _stub(pc, reg, wide, check)
            off = kernel.offset(pc, 4 * len(stub))
            data[off:off + 4 * len(stub)] = struct.pack(f"<{len(stub)}I", *stub)
            struct.pack_into("<I", data, kernel.offset(site, 4), isa.bl(site, pc))
        for site, old, new in scan_sites:
            off = kernel.offset(site, 4 * len(old))
            if struct.unpack_from(f"<{len(old)}I", data, off) != old:
                raise ValueError(f"IO80211 扫描补丁位置 {site:#x} 变化")
            struct.pack_into(f"<{len(new)}I", data, off, *new)

        if scan_done is None:
            return
        if tuple(word(scan_done + 4 * i) for i in range(len(SCAN_DONE_WORDS))) != SCAN_DONE_WORDS:
            raise ValueError(f"IO80211 scanDone {scan_done:#x} 变化")
        cave = allocate_prelink(kernel, 4 * (len(SCAN_DONE_CACHED) + 1), near=scan_done, reach=1 << 27)
        stub = (*SCAN_DONE_CACHED, isa.b(cave + 4 * len(SCAN_DONE_CACHED), scan_done + 4))
        struct.pack_into(f"<{len(stub)}I", data, kernel.offset(cave, 4 * len(stub)), *stub)
        struct.pack_into("<I", data, kernel.offset(scan_done, 4), isa.b(scan_done, cave))
