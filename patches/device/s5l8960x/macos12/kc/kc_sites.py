"""S5L8960X / J85 (J96 15.8.8 19H422 + A7 kexts) 内核补丁未滑动 VA 与指令指纹表。"""

AKS_SESSION = ((0xfffffff0065f21a4, 3107988744, 3107979528), (0xfffffff0065f25d8, 2550119050, 3108041376), (0xfffffff0065f25f0, 1409286504, 1519814632), (0xfffffff0065f25f8, 1259733992, 3573751839))

AMFI_MAP_JIT = 0xfffffff005b950d8

AMFI_TRUSTCACHE_QUERY = {
    'site': 0xfffffff005b94b38,
    'entitlement_va': 0xfffffff004da4157,
}

APFS_UNENC = {
    'site': 0xfffffff006794cb4,
    'target': 0xfffffff0067948e8,
}

APFS_VM_ROLE = 0xfffffff0067d9aa8

APFS_VOLUME_GROUP_DATA = {
    'call_update': 0xfffffff00679a294,
    'site': 0xfffffff00679a29c,
    'return_va': 0xfffffff00679a2c8,
    'nx_volume_group_update': 0xfffffff0067914e8,
    'fingerprints': {
    0xfffffff00679a294: 2550127765,
    0xfffffff00679a29c: 872415584,
    0xfffffff00679a2c8: 4166681512,
    0xfffffff006799c4c: 4177601173,
    0xfffffff006799d38: 4181761672,
    0xfffffff00679a00c: 1384332296,
    0xfffffff00679a01c: 4181758600,
    0xfffffff00679a024: 2994340104,
    0xfffffff0067d84c8: 1384350600,
    0xfffffff006763b5c: 960793608,
    0xfffffff006763b60: 907020520,
    0xfffffff00679b4f4: 960794280,
    0xfffffff00679b4f8: 907019336,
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
    0xfffffff0072f2b34: 1384121760,
    0xfffffff0072f2b38: 3596551104,
    0xfffffff0072f2b3c: 1384121760,
    0xfffffff0072f2b40: 3596551104,
    0xfffffff007304778: 1384121189,
    0xfffffff00730477c: 2550117172,
    0xfffffff0073047b0: 2034283145,
    0xfffffff0073047b4: 840696104,
    0xfffffff0072f2120: 2852520947,
    0xfffffff0072f2188: 2952801120,
    0xfffffff0072f218c: 2436612096,
    0xfffffff0072f2198: 2549764331,
    0xfffffff0072f21a0: 2853700603,
    0xfffffff0072f21a4: 960582504,
    0xfffffff0072f24bc: 960582504,
    0xfffffff0072f24c0: 905970056,
    0xfffffff0072f24e8: 1426063009,
    0xfffffff0072f24f0: 1384120328,
    0xfffffff0072f24f4: 2852717556,
    0xfffffff0072f2ec4: 2852258806,
    0xfffffff0072f2ee8: 2952801120,
    0xfffffff0072f2eec: 2436612096,
    0xfffffff0072f3040: 840106281,
    0xfffffff0072f3044: 3103786729,
    0xfffffff0072f31f0: 3107981052,
    0xfffffff0072f32e0: 4181731097,
    0xfffffff0072f32e8: 960584488,
    0xfffffff0072f32ec: 908067048,
    0xfffffff0072f32f0: 335544408,
    0xfffffff0072f3308: 930613820,
    0xfffffff0072f330c: 2034295592,
    0xfffffff0072f3450: 3108009688,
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

MOUNT_POLICY = ((0xfffffff00779ffb4, bytes.fromhex('fc6fbaa9fa6701a9')), (0xfffffff0077a0250, bytes.fromhex('f85fbca9f65701a9')))

ROOT_AUTH = 0xfffffff007547d24

ROOT_RW = ((0xfffffff00731103c, 960611592, 2854159336), (0xfffffff006793690, 930090720, 3573751839), (0xfffffff006793438, 3943170079, 3942645791))

SANDBOX_MACOS = {
    'amfi_site': 0xfffffff005b93e5c,
    'amfi_none': 0xfffffff005b93ee4,
    'dispatch': 0xfffffff00692146c,
    'exit': 0xfffffff006922808,
    'table': 0xfffffff006922fd0,
    'table_base': 0xfffffff00692147c,
    'upcall': 0xfffffff006938b9c,
    'resolved': 0xfffffff006939410,
}

SECURETOKEN = {
    'aks_site': 0xfffffff0065f7798,
    'aks_word': 3506848767,
    'apfs_table': 0xfffffff006f4f838,
    'apfs_max': 62,
}

SWAP_FILES = ((0xfffffff0071f4190, (1384120489, 3103877385), 9), (0xfffffff0077b6d5c, (1384120492, 445186441), 12))

SWAP_FIRST = {
    'site': 0xfffffff0071ee588,
    'should_swap': 0xfffffff0071ee7e0,
    'flag_page': 0xfffffff00785c000,
    'room': 0xfffffff0071ee5a4,
    'room_end': 0xfffffff0071ee604,
    'skip': 0xfffffff0071ee5a0,
    'skip_to': 0xfffffff0071ee660,
    'fingerprints': {
    0xfffffff0071ee340: 2952802453,
    0xfffffff0071ee588: 3489674088,
    0xfffffff0071ee58c: 962556169,
    0xfffffff0071ee5a0: 872416776,
    0xfffffff0071ee5a4: 3489674184,
    0xfffffff0071ee600: 335544419,
    0xfffffff0071ee610: 3108291241,
    0xfffffff0071ee7e0: 4026544712,
    0xfffffff0071ee7f0: 1384120352,
},
}

TASK_ROLE = ((0xfffffff0071a7788, 1409288096, 3573751839), (0xfffffff0071a77a4, 1384124617, 1384125385))

USB_UNRESTRICTED = 0xfffffff005d7b350

VM_MAX_ADDRESS = {
    'sites': (0xfffffff00720e66c, 0xfffffff00721444c, 0xfffffff00722347c, 0xfffffff007223568, 0xfffffff0072246ac, 0xfffffff00722485c, 0xfffffff007225dd8),
    'limit_site': 0xfffffff0075f9cd0,
    'limit_old': (4026536488, 4181782792),
    'limit_join': 0xfffffff0075f9d0c,
    'carveout': 0xfffffff0070ce388,
}
