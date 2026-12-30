// 20M73 (xnu-8796) modern SKS -> 12 v0. Same modern argument layout as 19H422
// (94-98% instruction-equal entries); only the five located entries.
#include "../../../shared/kc/sks_requests.S"
.text
.p2align 2
sks_media_create_v1

sks_media_unwrap_v1

sks_file_op_v1

sks_file_op_v2

// SKS15 (20M73 merged file_wrap, request version 3) -> 19H422 v0 file_wrap. Argument map from the three
// 20M73/19H422 callers (683444/683d00/6848b8 vs 5e8c44/5e948c/5e9fcc): v2 x3/w4 = x5/w6, w5..s0 = w7,s0,s4,s8,
// blobs = s16/s24 + s32/s40, s40/s48/s52 = s48/s56/s60, ptr+flags s56/s64 = s80/s88, outputs = s96/s104/s112.
// New in 20M73 and zero in every caller: blob x3/w4 and ptr+flags s64/s72 -- refused unless empty.
.global file_wrap_v3
file_wrap_v3:
    empty_blob x3, w4                 // new 20M73 blob
    empty_blob x5, w6                 // volume/persona attributes
    ldr x8, [sp, #16]
    ldr w9, [sp, #24]
    empty_blob x8, w9
    ldr x8, [sp, #32]
    ldr w9, [sp, #40]
    empty_blob x8, w9
    ldr x8, [sp, #64]                 // new 20M73 ptr (flags s72 follow it)
    cbnz x8, rpc_unsupported
    sub sp, sp, #0x40
    stp x29, x30, [sp, #0x30]
    add x29, sp, #0x30
    mov w3, w7
    ldr w4, [sp, #0x40]
    ldr w5, [sp, #0x44]
    ldr w6, [sp, #0x48]
    ldr x7, [sp, #0x70]
    ldr w8, [sp, #0x78]
    ldr w9, [sp, #0x7c]
    ldr x10, [sp, #0x90]
    ldr w11, [sp, #0x98]
    // SKS15 rewrap: match 13/14 flags (0x1c -> 0xc, 0 stays 0).
    and w11, w11, #0xffffffef
    ldp x12, x13, [sp, #0xa0]
    ldr x14, [sp, #0xb0]
    stp w8, w9, [sp]
    str x10, [sp, #8]
    str w11, [sp, #0x10]
    stp x12, x13, [sp, #0x18]
    str x14, [sp, #0x28]
.global call_file_wrap_v3
call_file_wrap_v3:
    nop
    ldp x29, x30, [sp, #0x30]
    add sp, sp, #0x40
    ret

sks_file_unwrap_v2

// SKS61: the native12 receiver is version0 only. Empty cookie input -> tail call v0 (B, LR/SP untouched);
// a nonempty v1 cookie body is refused, never silently erased (15 sep_data_keystore).
.global sks61_v1
sks61_v1:
    cbnz x4, rpc_unsupported
    cbnz w5, rpc_unsupported
    mov x4, x6
    mov x5, x7
.global call_sks61_v1
call_sks61_v1:
    nop

sks_backup_rewrap_v1

#ifdef SKS17
// 17 的备份重封装是版本 2：比 16 的版本 1 多一个输入串 s18/s20（非空就拒绝），两个输出挪到 s28/s30。
.global backup_rewrap_v2
backup_rewrap_v2:
    ldr x8, [sp, #0x18]
    ldr w9, [sp, #0x20]
    empty_blob x8, w9
    sub sp, sp, #0x30
    stp x29, x30, [sp, #0x20]
    add x29, sp, #0x20
    mov w4, w6
    mov x5, x7
    ldr w6, [sp, #0x30]
    and w6, w6, #0xffffffef
    ldr x7, [sp, #0x38]
    ldr w8, [sp, #0x40]
    ldp x9, x10, [sp, #0x58]
    str x8, [sp]
    stp x9, x10, [sp, #8]
.global call_backup_rewrap_v2
call_backup_rewrap_v2:
    nop
    ldp x29, x30, [sp, #0x20]
    add sp, sp, #0x30
    ret

// 请求 0x19（取设备状态）版本 1：比版本 0 多了 persona/卷属性串 x4/w5，有属性就拒绝；标志从 w6 挪到 w4，输出 x7/s0 → x5/x6。
.global device_state_v1
device_state_v1:
    empty_blob x4, w5
    mov w4, w6
    mov x5, x7
    ldr x6, [sp]
.global call_device_state_v1
call_device_state_v1:
    nop
#endif

sks_reject
