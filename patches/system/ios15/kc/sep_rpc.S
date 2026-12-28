// 15.8.8（XNU21）：参数怎么改见 shared/kc/sks_requests.S；这里是只有它有的 file_wrap、file_unwrap v1。
#include "../../../shared/kc/sks_requests.S"
.text
.p2align 2
sks_media_create_v1

sks_media_unwrap_v1

sks_file_op_v1

.global file_wrap_v1
file_wrap_v1:
    empty_blob x3, w4                 // volume/persona attributes
    sub sp, sp, #0x40
    stp x29, x30, [sp, #0x30]
    add x29, sp, #0x30
    mov w3, w5
    mov w4, w6
    mov w5, w7
    ldr w6, [sp, #0x40]
    ldr x7, [sp, #0x48]
    ldp x8, x9, [sp, #0x50] // packed w at s16/s20, pointer at s24
    ldr w10, [sp, #0x60]
    ldp x11, x12, [sp, #0x68]
    ldr x13, [sp, #0x78]
    stp x8, x9, [sp]
    str w10, [sp, #0x10]
    stp x11, x12, [sp, #0x18]
    str x13, [sp, #0x28]
.global call_file_wrap_v1
call_file_wrap_v1:
    nop
    ldp x29, x30, [sp, #0x30]
    add sp, sp, #0x40
    ret

.global file_unwrap_v1
file_unwrap_v1:
    empty_blob x4, w5                 // volume/persona attributes
    sub sp, sp, #0x50
    stp x29, x30, [sp, #0x40]
    add x29, sp, #0x40
    mov w4, w6
    mov w5, w7
    ldr x6, [sp, #0x50]
    ldr w7, [sp, #0x58]
    ldp x8, x9, [sp, #0x60]
    ldp x10, x11, [sp, #0x70]
    ldp x12, x13, [sp, #0x80]
    ldp x14, x15, [sp, #0x90]
    stp x8, x9, [sp]
    stp x10, x11, [sp, #0x10]
    stp x12, x13, [sp, #0x20]
    stp x14, x15, [sp, #0x30]
.global call_file_unwrap_v1
call_file_unwrap_v1:
    nop
    ldp x29, x30, [sp, #0x40]
    add sp, sp, #0x50
    ret

sks_file_op_v2

.global file_wrap_v2
file_wrap_v2:
    empty_blob x3, w4                 // volume/persona attributes
    ldr x8, [sp, #8]                  // extra input blob1 s8 / u32 s16
    ldr w9, [sp, #16]
    empty_blob x8, w9
    ldr x8, [sp, #24]                 // extra input blob2 s24 / u32 s32
    ldr w9, [sp, #32]
    empty_blob x8, w9
    sub sp, sp, #0x40
    stp x29, x30, [sp, #0x30]
    add x29, sp, #0x30
    mov w3, w5
    mov w4, w6
    mov w5, w7
    ldr w6, [sp, #0x40]
    ldr x7, [sp, #0x68]
    ldr w8, [sp, #0x70]
    ldr w9, [sp, #0x74]
    ldr x10, [sp, #0x78]
    ldr w11, [sp, #0x80]
    // SKS15 rewrap: match 13/14 flags (0x1c -> 0xc, 0 stays 0).
    and w11, w11, #0xffffffef
    ldp x12, x13, [sp, #0x88]
    ldr x14, [sp, #0x98]
    stp w8, w9, [sp]
    str x10, [sp, #8]
    str w11, [sp, #0x10]
    stp x12, x13, [sp, #0x18]
    str x14, [sp, #0x28]
.global call_file_wrap_v2
call_file_wrap_v2:
    nop
    ldp x29, x30, [sp, #0x30]
    add sp, sp, #0x40
    ret

sks_file_unwrap_v2

sks_reject
