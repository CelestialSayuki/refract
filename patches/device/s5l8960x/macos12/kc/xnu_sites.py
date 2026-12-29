"""S5L8960X / J85（J96 15.8.8 19H422 + A7 kexts）内核上 xnu 移植的挂钩点与内部函数。

XNU 本体与 J81 19H422（xnu-8020.241.44~1/RELEASE_ARM64_T7000）逐字节一致；
IOAcceleratorFamily2（+0xe000）与 IOMobileGraphicsFamily（+0x34000）按 kext 偏移平移；
AppleH6ADBE0 与 AGXG3 取自 native_build 15（保留 AppleCS35L19Amp）的实测虚表与入口地址。
"""

KERNEL_VERSION = b"root:xnu-8020.241.44~1/RELEASE_ARM64_T7000"

SITES = {
    "cred_create": dict(site=0xfffffff007553190, words=(0xb0001408, 0x91228108, 0xa9087fe8), replay=False),
    "cred_dup1": dict(site=0xfffffff007554d28, words=(0x90001408, 0x91228108, 0xf90043e8), replay=False),
    "cred_dup2": dict(site=0xfffffff007555aa0, words=(0xf00013e8, 0x91228108, 0xf9008be8), replay=False),
    "cred_free": dict(site=0xfffffff0075538ac, words=(0xd10183ff,), replay=True),
    "procnew": dict(site=0xfffffff00757d188, words=(0x91036280,), replay=True),
    "forkfree": dict(site=0xfffffff00757d5b0, words=(0xa9bc5ff8,), replay=True),
    "reap": dict(site=0xfffffff007579248, words=(0xaa1303e0,), replay=True),
    "semexit": dict(site=0xfffffff00757863c, words=(0xb9400308,), replay=True),
    "shmexec": dict(site=0xfffffff00756f37c, words=(0x79482a68,), replay=True),
    # GPU macOS->iOS 协议翻译（IOAcceleratorFamily2 + AGXG3）
    "iogpu_newuc": dict(site=0xfffffff00666b7d0, words=(0xd10543ff,), replay=True),
    "iogpu_dev": dict(site=0xfffffff00574e5e0, words=(0xa9bd57f6,), replay=True),
    "iogpu_shared": dict(site=0xfffffff005776380, words=(0x7100303f,), replay=True),
    "iogpu_queue": dict(site=0xfffffff006670db4, words=(0x39562008,), replay=True),
    "iogpu_close": dict(site=0xfffffff006662520, words=(0xa9be4ff4, 0xa9017bfd, 0x910043fd, 0xaa0003f3, 0xf9407000),
                        replay=True),
    # IOMFB swap 提交（IOMobileGraphicsFamily）
    "clcd_swap": dict(site=0xfffffff006823a80, words=(0xd10103ff,), replay=True),
    # AppleMobileADBE0（IOMobileFramebufferLegacy::getBlock / AppleH6ADBE0::setDigitalOutMode）
    "adbe_getblock": dict(site=0xfffffff006847400, words=(0xd10103ff,), replay=True),
    "adbe_setmode": dict(site=0xfffffff00560b548, words=(0xa9bd57f6,), replay=True),
    # IONVRAM
    "nvram_perm": dict(site=0xfffffff007733c90, words=(0xb0ffce88, 0x912e0108), replay=False),
    "nvram_reserve": dict(site=0xfffffff007736fd8, words=(0xb9403a69,), replay=False),
    "kobj": dict(site=0xfffffff0077b1c60, words=(0xd100c3ff,), replay=True),
    "sugid_uid": dict(site=0xfffffff0075703c0, words=(0x52800017,), replay=True),
    "sugid_gid": dict(site=0xfffffff007570784, words=(0x52800037,), replay=True),
    "sugid_mac": dict(site=0xfffffff007570390, words=(0x52800037,), replay=True),
}

WORDS = {
    "mount_nosuid": (0xfffffff00730f60c, 0x321d0109, 0x2a0803e9),
    "mount_nosuid_ml": (0xfffffff00730f620, 0x52800109, 0x52800009),
}

AGX_SHARED_VTABLE = 0xfffffff007a39f68

QWORDS = {
    "agx_shared_free": (AGX_SHARED_VTABLE + 8 * 14, 0xfffffff006662520),
    "agx_shared_external_method": (AGX_SHARED_VTABLE + 8 * 168, 0xfffffff005776380),
}

SPAWN = dict(next=0xfffffff007573080, next_word=0x91000718,
             done=0xfffffff007573654, done_word=0x52800014,
             restore=0xfffffff007573258, restore_word=0xf9401ff8,
             precheck_table=0xfffffff007574708, precheck_base=0xfffffff007572c9c)

DIGITAL_COLOR_ID = 1
DIGITAL_TIMING_ID = 1

DEFINES = {
    "ADBE_COLOR_ID": str(DIGITAL_COLOR_ID),
    "ADBE_TIMING_ID": str(DIGITAL_TIMING_ID),
    "CREATE_MODEL": "x22, #0x68",
    "CREATE_NEW": "sp, #0x80",
    "DUP1_MODEL": "x26, #0x68",
    "DUP1_NEW": "sp, #0x80",
    "DUP2_MODEL": "sp, #0x80",
    "DUP2_NEW": "sp, #0x110",
    "FORK_CHILD": "x20",
    "REAP_CHILD": "x19",
    "FORK_PARENT": "x19",
    "SEMEXIT_PROC": "x19",
    "EXEC_PROC": "x19",
    "UTHREAD_UU_FLAG": "0x5f8",
    "SPAWN_TASK": "0x60",
    "SPAWN_PORT": "-0xe0",
    "SPAWN_RESTORE": "ldr x24, [sp, #0x38]",
    "SPAWN_RET": "w26",
    "SUGID_PROC": "x19",
    "SUGID_VATTR": "x20, #0x30",
    "VA_MODE": "0x4c",
    "VA_UID": "0x44",
    "VA_GID": "0x48",
    "IOGPU_A7": "1",
}

SYMBOLS = {
    "nvram_perm_default": 0xfffffff007104b80,
    "nvram_perm_kernel_only": 0xfffffff007104b50,
    "nvram_entry_size": 0xfffffff0077373d0,
    "agx_shared_user_client_vtable": AGX_SHARED_VTABLE,
    "audit_default_se": 0xfffffff0077d48a0,
    "kauth_cred_update": 0xfffffff00755490c,
    "kauth_cred_proc_update": 0xfffffff007584c10,
    "set_security_token": 0xfffffff00758b530,
    "ipc_object_copyin": 0xfffffff00714d154,
    "ipc_object_copyout": 0xfffffff00714de24,
    "ipc_kobject_make_send_lazy_alloc_port": 0xfffffff00716f0ec,
    "ipc_port_lock": 0xfffffff00714cd34,
    "ipc_kobject_dealloc_port_and_unlock": 0xfffffff00716e748,
    "ipc_kobject_register_startup": 0xfffffff0077b1c60,
    "enodev": 0xfffffff0075b39dc,
    "enodev_strat": 0xfffffff0075b39e4,
    "kauth_cred_setresuid": 0xfffffff007554800,
    "kauth_cred_setresgid": 0xfffffff007554eb4,
    "writev_nocancel": 0xfffffff0075b4e64,
    "unix_syscall_return": 0xfffffff007685cb4,
}
