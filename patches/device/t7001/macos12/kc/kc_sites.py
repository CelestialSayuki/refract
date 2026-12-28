"""J81 / T7001（iPadOS 15.8.8 19H422）内核补丁未滑动 VA 与指令指纹表，供 patches/system/macos12/kc/ 共用补丁消费。"""

AKS_SESSION = (
    (0xfffffff0065f61a4, 0xb9402508, 0xb9400108),
    (0xfffffff0065f65d8, 0x97ffba8a, 0xb940f2a0),
    (0xfffffff0065f65f0, 0x54000168, 0x5a9687e8),
    (0xfffffff0065f65f8, 0x4b1603e8, 0xd503201f),
)

AMFI_MAP_JIT = 0xfffffff005ba90d8

AMFI_TRUSTCACHE_QUERY = {
    'site': 0xfffffff005ba8b38,
    'entitlement_va': 0xfffffff0054b0157,
}

APFS_UNENC = {
    'site': 0xfffffff006760cb4,
    'target': 0xfffffff0067608e8,
}

APFS_VM_ROLE = 0xfffffff0067a5aa8

APFS_VOLUME_GROUP_DATA = {
    'call_update': 0xfffffff006766294,
    'site': 0xfffffff00676629c,
    'return_va': 0xfffffff0067662c8,
    'nx_volume_group_update': 0xfffffff00675d4e8,
    'fingerprints': {
        0xfffffff006766294: 0x97ffdc95,
        0xfffffff00676629c: 0x34000160,
        0xfffffff0067662c8: 0xf85a83a8,
        0xfffffff006765c4c: 0xf9012295,
        0xfffffff006765d38: 0xf9409e88,
        0xfffffff00676600c: 0x52833c08,
        0xfffffff00676601c: 0xf9409288,
        0xfffffff006766024: 0xb27a0108,
        0xfffffff0067a44c8: 0x52838388,
        0xfffffff00672fb5c: 0x39448c08,
        0xfffffff00672fb60: 0x361008e8,
        0xfffffff0067674f4: 0x39448ea8,
        0xfffffff0067674f8: 0x36100448,
    },
}

FIRMLINKS = {
    'setas': 0xfffffff0072f2b34,
    'getfl': 0xfffffff0072f2b3c,
    'vclean': 0xfffffff00730477c,
    'bp_first': 0xfffffff0072f21a0,
    'bp_walk': 0xfffffff0072f24bc,
    'bp_break': 0xfffffff0072f24f0,
    'clp_dotdot': 0xfffffff0072f3040,
    'clp_hit': 0xfffffff0072f32ec,
    'clp_go': 0xfffffff0072f3308,
    'clp_miss': 0xfffffff0072f3450,
    'vnode_ref_ext': 0xfffffff007307a74,
    'namecache_lock': 0xfffffff00785fef0,
    'lock_shared_pc': 0xfffffff0072f2198,
    'namecache_pcs': (0xfffffff0072f2188, 0xfffffff0072f2ee8),
    'fingerprints': {
        0xfffffff0072f2b34: 0x528005a0,
        0xfffffff0072f2b38: 0xd65f03c0,
        0xfffffff0072f2b3c: 0x528005a0,
        0xfffffff0072f2b40: 0xd65f03c0,
        0xfffffff007304778: 0x52800365,
        0xfffffff00730477c: 0x97ffb334,
        0xfffffff0073047b0: 0x7940b289,
        0xfffffff0073047b4: 0x321c0128,
        0xfffffff0072f2120: 0xaa0603f3,
        0xfffffff0072f2188: 0xb0002b60,
        0xfffffff0072f218c: 0x913bc000,
        0xfffffff0072f2198: 0x97fa50eb,
        0xfffffff0072f21a0: 0xaa1803fb,
        0xfffffff0072f21a4: 0x39415368,
        0xfffffff0072f24bc: 0x39415368,
        0xfffffff0072f24c0: 0x36000188,
        0xfffffff0072f24e8: 0x54fffea1,
        0xfffffff0072f24f0: 0x52800008,
        0xfffffff0072f24f4: 0xaa0903f4,
        0xfffffff0072f2ec4: 0xaa0203f6,
        0xfffffff0072f2ee8: 0xb0002b60,
        0xfffffff0072f2eec: 0x913bc000,
        0xfffffff0072f3040: 0x32130129,
        0xfffffff0072f3044: 0xb90006e9,
        0xfffffff0072f31f0: 0xb94006fc,
        0xfffffff0072f32e0: 0xf9402719,
        0xfffffff0072f32e8: 0x39415b28,
        0xfffffff0072f32ec: 0x362000e8,
        0xfffffff0072f32f0: 0x14000058,
        0xfffffff0072f3308: 0x37780a3c,
        0xfffffff0072f330c: 0x7940e328,
        0xfffffff0072f3450: 0xb94076d8,
    },
}

GETHOSTUUID_OPEN = 0xfffffff0075b6ac4

HW_MODEL_IDENTIFIER = 0xfffffff0070e9548

IOPOLICY_DARWIN_BG = 0xfffffff00758d5cc

KEXT_COLLECTION_TYPE = {
    'names': 0xfffffff0070f6ed0,
    'old': 0xfffffff00708b6d0,
    'new': 0xfffffff00708a769,
}

MOUNT_POLICY = (
    (0xfffffff00779ffb4, bytes.fromhex('fc6fbaa9fa6701a9')),
    (0xfffffff0077a0250, bytes.fromhex('f85fbca9f65701a9')),
)

ROOT_AUTH = 0xfffffff007547d24

ROOT_RW = (
    (0xfffffff00731103c, 0x3941c508, 0xaa1f03e8),
    (0xfffffff00675f690, 0x37700ee0, 0xd503201f),
    (0xfffffff00675f438, 0xeb08001f, 0xeb00001f),
)

SANDBOX_MACOS = {
    'amfi_site': 0xfffffff005ba7e5c,
    'amfi_none': 0xfffffff005ba7ee4,
    'dispatch': 0xfffffff0068ec46c,
    'exit': 0xfffffff0068ed808,
    'table': 0xfffffff0068edfd0,
    'table_base': 0xfffffff0068ec47c,
    'upcall': 0xfffffff006903b9c,
    'resolved': 0xfffffff006904410,
}

SECURETOKEN = {
    'aks_site': 0xfffffff0065fb798,
    'aks_word': 0xd10643ff,
    'apfs_table': 0xfffffff006f48978,
    'apfs_max': 62,
}

SWAP_FILES = (
    (
        0xfffffff0071f4190,
        (0x528000a9, 0xb9016909),
        9,
    ),
    (
        0xfffffff0077b6d5c,
        (0x528000ac, 0x1a890189),
        12,
    ),
)

SWAP_FIRST = {
    'site': 0xfffffff0071ee588,
    'should_swap': 0xfffffff0071ee7e0,
    'flag_page': 0xfffffff00785c000,
    'room': 0xfffffff0071ee5a4,
    'room_end': 0xfffffff0071ee604,
    'skip': 0xfffffff0071ee5a0,
    'skip_to': 0xfffffff0071ee660,
    'fingerprints': {
        0xfffffff0071ee340: 0xb0003095,
        0xfffffff0071ee588: 0xd0003368,
        0xfffffff0071ee58c: 0x395f7109,
        0xfffffff0071ee5a0: 0x34000608,
        0xfffffff0071ee5a4: 0xd00033c8,
        0xfffffff0071ee600: 0x14000063,
        0xfffffff0071ee610: 0xb944c2a9,
        0xfffffff0071ee7e0: 0xf0003248,
        0xfffffff0071ee7f0: 0x52800020,
    },
}

TASK_ROLE = (
    (0xfffffff0071a7788, 0x540007a0, 0xd503201f),
    (0xfffffff0071a77a4, 0x528010c9, 0x528013c9),
)

USB_UNRESTRICTED = 0xfffffff005d8f350

VM_MAX_ADDRESS = {
    'sites': (
        0xfffffff00720e66c,
        0xfffffff00721444c,
        0xfffffff00722347c,
        0xfffffff007223568,
        0xfffffff0072246ac,
        0xfffffff00722485c,
        0xfffffff007225dd8,
    ),
    'limit_site': 0xfffffff0075f9cd0,
    'limit_old': (0xf0001228, 0xf940f108),
    'limit_join': 0xfffffff0075f9d0c,
    'carveout': 0xfffffff0070ce388,
}
