"""iPad mini 2 用的 iOS 14.8（18H17，J96 底子）内核：macOS 11 首次开机要改的指令，未滑动 VA。

由 T7001 15.8.8 的同名补丁（patches/system/macos12/kc/<名>.py）对照定位，反汇编逐处核对过，已在 J86 上启动过。
不需要的：root_auth（14 的 bsd_init 不验根卷）、root_rw（checkra1n 补丁已经做了同样三处）、apfs_unenc（没有这个 panic）。
"""
NOP = 0xd503201f
RET0 = (0x52800000, 0xd65f03c0)                  # mov w0, #0; ret

WORDS = {
    # 名: (地址, 原指令, 新指令)
    "mount_policy": (0xfffffff0077405fc, (0xa9bb67fa, 0xa9015ff8), RET0),            # mac_mount_check_mount（ops +0x2b8）
    "mount_policy_late": (0xfffffff007740824, (0xa9bc5ff8, 0xa90157f6), RET0),       # mac_mount_check_mount_late（ops +0x438）
    "iopolicy_darwin_bg": (0xfffffff007544a98, (0x528005a0,), (0x52800000,)),
    "gethostuuid_open": (0xfffffff00756a798, (0x34000180,), (NOP,)),
    "task_role_self": (0xfffffff007174b20, (0x54000aa0,), (NOP,)),
    "task_role_graphics": (0xfffffff007174b3c, (0x528010c9,), (0x528013c9,)),
    "usb_unrestricted": (0xfffffff005ef81e8, (0xaa0103e2,), (0x52800002,)),
    "amfi_map_jit": (0xfffffff005d52998, (0x2a090100,), (0x52800000,)),
    "amfi_trustcache_query": (0xfffffff005d52688, (0x36000800,), (NOP,)),
    "swap_files": (0xfffffff0071c14c4, (0x528000a9,), (0x52800409,)),                # 5 → 32
    "swap_files_limit": (0xfffffff0071ba098, (0x528000a9,), (0x52800409,)),
    # SEP 固件要等用户态 seputil 加载，这里只等 15 秒就 REQUIRE 失败 panic（上机：开机 15 秒整重启）；
    # 改成 0x3a98<<16 ms，等价于一直等，同 patches/shared/kc/art_wait.py
    "sep_art_wait": (0xfffffff0064320d0, (0x52875301,), (0x52a75301,)),
    # 1 GB 机型的用户地址空间只有 10.5 GB，macOS 的 nano malloc 区在 24 GB 处：放到 63 GB
    # commpage +0x37 的 KERNEL_PAGE_SHIFT（commpage_populate；+0x24 是 32 位用户页，不是它）：A7 内核页 4 KB、用户页 16 KB，macOS 的 libmalloc 按前者取整后
    # madvise，会清掉同一用户页里还在用的内容（上机：多个进程报 Incorrect checksum for freed object、Corrupt value: 0x0；
    # 同 PR #175 的 malloc_pages）。报 14（16 KB）就不用改共享缓存；代价是按内核页换算的内存统计偏大 4 倍
    "commpage_page_shift": (0xfffffff0072586ac, (0xb94a2908,), (0x528001c8,)),
    "vm_limit": (0xfffffff0075ae08c, (0xd0000fc8, 0xf9436d08), (0xb26217e2, 0x1400000e)),   # mov x2, #0xfc0000000; b
}

# 图形协议翻译（kc.mac_graphics）。地址由类的 vtable 与方法表查出，不是按特征猜的；slots 只核对不改
GRAPHICS = {
    "hooks": {                                   # 函数入口：(地址, 开头几条指令)
        "surf_create": (0xfffffff00608d808, (0xa9bc5ff8, 0xa90157f6)),     # IOSurfaceRootUserClient 方法 0
        "surf_method": (0xfffffff006090ad0, (0x7100ac3f, 0x54000188)),     # IOSurfaceRootUserClient::externalMethod
        "swap": (0xfffffff0068ecd98, (0xd10103ff, 0xa9037bfd)),            # IOMFB 方法 5：只收 0x280
        "set_mode": (0xfffffff005847548, (0xa9bd57f6, 0xa9014ff4)),        # AppleMobileADBE0::setDigitalOutMode
        "newuc": (0xfffffff006769a50, (0xd10543ff, 0xa90f6ffc)),           # IOGraphicsAccelerator2::newUserClient
        "dev": (0xfffffff0059765e0, (0xa9bd57f6, 0xa9014ff4)),             # AGXDevice::getTargetAndMethodForIndex
        "shared": (0xfffffff00599e380, (0x7100303f, 0x9a840004)),          # AGXSharedUserClient::externalMethod
    },
    "slots": {
        "IOSurfaceRootUserClient::externalMethod": (0xfffffff006e56510 + 8 * 168, 0xfffffff006090ad0),
        "AppleMobileADBE0::setDigitalOutMode": (0xfffffff007956ad8 + 0x5c8, 0xfffffff005847548),
        "AGXAcceleratorG3_B0::newUserClient": (0xfffffff0079a2fa8 + 8 * 141, 0xfffffff006769a50),
        "AGXDevice::getTargetAndMethodForIndex": (0xfffffff0079a1240 + 8 * 182, 0xfffffff0059765e0),
        "AGXSharedUserClient::externalMethod": (0xfffffff0079a5418 + 8 * 168, 0xfffffff00599e380),
        "IOAccelSharedUserClient2::externalMethod": (0xfffffff006f4fa78 + 8 * 168, 0xfffffff0067627b0),
        "AGXCommandQueue::externalMethod": (0xfffffff0079a0b20 + 8 * 168, 0xfffffff00676f00c),
    },
    "base_shared": 0xfffffff0067627b0,
    "surf_create_entry": 0xfffffff006e56b78,
    "display_personality": b"<string>com.apple.driver.AppleH6ADBE0</string><key>IOKitPersonalities</key><dict><key>AppleADBE0-8960X</key><dict>",
}

# 审计会话（kc.audit_sessions）。对照 macOS 11.6 自己的内核（同为 xnu-7195、编了 CONFIG_AUDIT）逐处找到
SESSION = {
    "hooks": {                                   # 名: (地址, 原指令)；一条的在跳板里重放，三条的整段换掉
        "cred_create": (0xfffffff00750abfc, (0xb0001348, 0x91260108, 0xf9004008)),   # kauth_cred_create 内联 kauth_cred_alloc：x0/x20=新，x21=模型+0x18
        "cred_dup1": (0xfffffff00750b4c0, (0x90001348, 0x91260108, 0xf9004008)),   # kauth_cred_update 内联 kauth_cred_dup：x0/x19=新，x20=模型
        "cred_dup2": (0xfffffff00750c188, (0xf0001328, 0x91260108, 0xf9004008)),   # kauth_cred_copy_real 内联 kauth_cred_dup：x0/x19=新，模型在 sp+0x10
        "cred_free1": (0xfffffff00750a95c, (0xf9403e80,)),   # kauth_cred_unref 内联 kauth_cred_free：ldr x0, [x20, #0x78]
        "cred_free2": (0xfffffff00750b55c, (0xf9403e60,)),   # kauth_cred_update 丢掉旧凭据：ldr x0, [x19, #0x78]
        "cred_free3": (0xfffffff00750b020, (0xf9403e60,)),   # kauth_cred_add 撞上已有的：ldr x0, [x19, #0x78]
        "startup": (0xfffffff0074fe37c, (0x910083e0,)),   # bsd_init 造第一个凭据之前：add x0, sp, #0x20
        "procnew": (0xfffffff007534d18, (0xf900327f,)),   # forkproc，PROC_UPDATE_CREDS_ONPROC 之后：str xzr, [x19, #0x60]
        "forkfree": (0xfffffff007535458, (0xd10103ff,)),   # forkproc_free 入口：sub sp, sp, #0x40
        "reap": (0xfffffff00752ffdc, (0xaa1303e0,)),   # reap_child_locked，释放 p_ru 之后：mov x0, x19
        "nosenders": (0xfffffff0071411e0, (0xb9400268,)),   # ipc_kobject_notify 的 MACH_NOTIFY_NO_SENDERS：ldr w8, [x19]
        "spawn": (0xfffffff00752ae44, (0xb85f82c8,)),   # posix_spawn 端口动作分发：ldur w8, [x22, #-8]
    },
    "exits": {                                   # 跳板里直接跳回宿主的出口
        "hk_nosenders_done": 0xfffffff007141220,   # return TRUE
        "hk_spawn_next": 0xfffffff00752ade0,       # 下一个端口动作
        "hk_spawn_fail": 0xfffffff00752b128,       # EINVAL
    },
    "code": {                                    # 只核对的内部函数入口和出口
        "kauth_cred_update": (0xfffffff00750b238, (0xd10183ff, 0xa9025ff8, 0xa90357f6, 0xa9044ff4)),
        "set_security_token": (0xfffffff007540ea8, (0xd10283ff, 0xa9046ffc, 0xa90567fa, 0xa9065ff8)),
        "ipc_object_copyin": (0xfffffff00711e2dc, (0xd10303ff, 0xa90767fa, 0xa9085ff8, 0xa90957f6)),
        "ipc_object_copyout": (0xfffffff00711ee78, (0xd10283ff, 0xa9046ffc, 0xa90567fa, 0xa9065ff8)),
        "ipc_kobject_make_send_lazy_alloc_port": (0xfffffff0071416a4, (0xd10143ff, 0xa9015ff8, 0xa90257f6, 0xa9034ff4)),
        "ipc_port_dealloc_special": (0xfffffff007123724, (0xd100c3ff, 0xa9014ff4, 0xa9027bfd, 0x910083fd)),
        "nosenders_done": (0xfffffff007141220, (0x52800028, 0x17ffffce)),
        "spawn_next": (0xfffffff00752ade0, (0x910006b5, 0xb9800568)),
        "spawn_fail": (0xfffffff00752b128, (0x528002db, 0xb9402ff3)),
    },
    "spawn_precheck": (0xfffffff00700a972, (3, 3, 428, 0, 15, 19, 23)),
    "symbols": {
        "audit_default_se": 0xfffffff007773980,
        "kauth_cred_update": 0xfffffff00750b238,
        "set_security_token": 0xfffffff007540ea8,
        "ipc_object_copyin": 0xfffffff00711e2dc,
        "ipc_object_copyout": 0xfffffff00711ee78,
        "ipc_kobject_make_send_lazy_alloc_port": 0xfffffff0071416a4,
        "ipc_port_dealloc_special": 0xfffffff007123724,
    },
    "defines": {
        "TASK_ITK_SPACE": "0x338", "PORT_KOBJECT": "0x68",
        "CREATE_MODEL": "x21, #0x68", "CREATE_NEW": "x20", "DUP1_MODEL": "x20, #0x80", "DUP1_NEW": "x19",
        "DUP2_MODEL": "sp, #0x90", "DUP2_NEW": "x19", "FREE1_CRED": "x20", "FREE2_CRED": "x19", "FREE3_CRED": "x19",
        "FORK_CHILD": "x19", "REAP_CHILD": "x19", "NOTIFY_PORT": "x19",
        "SPAWN_ACTION": "x22, #-8", "SPAWN_TASK": "sp, #0x18", "SPAWN_PORT": "x29, #-0xc0", "SPAWN_ACTIONS": "sp, #0x40",
    },
}

# 先换出再杀进程（kc.swap_first）：compressor_needs_to_swap 判定该换出之后的第一条指令；计数器偏移由
# vm_compressor_low_on_space 的内联和 VM_swapfile_create 线程读的字段对出
SWAP_FIRST = {
    "site": 0xfffffff0071bbdf8,
    "should_swap": 0xfffffff0071bbf88,            # mov w0, #1；返回
    "flag_page": 0xfffffff0077e4000,
    "swap_page": 0xfffffff0077a1000,
    "offsets": {"IN_CORE_PAGES": "0x520", "PAGES_LIMIT": "0x5d8", "SEGMENTS": "0x4c8", "SWAPPED": "0x4f8",
                "SWAPPED_SPARSE": "0x4fc", "SEGMENTS_LIMIT": "0x5dc",
                "FILES": "0xd8c", "FILES_MAX": "0xd88", "SLOTS": "0xdbc", "SLOTS_USED": "0xdc0"},
    "fingerprints": {
        0xfffffff0071bbb84: 0xd0002f15,
        0xfffffff0071bbdac: 0xb944caa9,
        0xfffffff0071bbdb0: 0xb944fa8a,
        0xfffffff0071bbdb8: 0xb944fe6b,
        0xfffffff0071bbde4: 0xb945d94a,
        0xfffffff0071bbde8: 0xb945decb,
        0xfffffff0071bbdf8: 0xb0003148,
        0xfffffff0071bbdfc: 0x39760109,
        0xfffffff0071bbf88: 0x52800020,
        0xfffffff0071bbf8c: 0x14000002,
        0xfffffff0071c20f8: 0xb94d8d4a,
        0xfffffff0071c2100: 0xb94d896b,
        0xfffffff0071c210c: 0xb94dbf4a,
        0xfffffff0071c2110: 0xb94dc2cb,
    },
}
