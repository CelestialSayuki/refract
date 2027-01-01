.text
.p2align 2
// 16、17 新出的 SKS 请求版本 → 15.8.8 的 SEP 认识的版本。调用方栈偏移写作 sN（十进制）。
// 旧版本里没有的输入必须为空，否则报错，不悄悄丢掉。
.macro empty_blob pointer, length
    cbz \length, 1f
    cbz \pointer, rpc_bad_argument
    b rpc_unsupported
1:
.endm

// 写文件密钥（0xf）版本 3 → 2：版本 3 多了输入串 x3/w4 和 s64/s72，其余参数顺移。
.global file_wrap_v3
file_wrap_v3:
    empty_blob x3, w4
    ldr x8, [sp, #64]
    cbnz x8, rpc_unsupported
    sub sp, sp, #0x70
    stp x29, x30, [sp, #0x60]
    add x29, sp, #0x60
    mov x3, x5
    mov w4, w6
    mov w5, w7
    ldp w6, w7, [sp, #0x70]
    ldr w8, [sp, #0x78]
    str w8, [sp]
    ldp x8, x9, [sp, #0x80]
    ldp x10, x11, [sp, #0x90]
    ldp x12, x13, [sp, #0xa0]
    stp x8, x9, [sp, #8]
    stp x10, x11, [sp, #0x18]
    stp x12, x13, [sp, #0x28]
    ldp x8, x9, [sp, #0xc0]
    ldp x10, x11, [sp, #0xd0]
    ldr x12, [sp, #0xe0]
    stp x8, x9, [sp, #0x38]
    stp x10, x11, [sp, #0x48]
    str x12, [sp, #0x58]
.global call_file_wrap_v3
call_file_wrap_v3:
    nop
    ldp x29, x30, [sp, #0x60]
    add sp, sp, #0x70
    ret

#ifdef SKS17
// 备份重封装（0x1f）版本 2 → 1：多了输入串 s24/s32，两个输出从 s40/s48 挪回 s24/s32。
.global backup_rewrap_v2
backup_rewrap_v2:
    ldr x8, [sp, #24]
    ldr w9, [sp, #32]
    empty_blob x8, w9
    sub sp, sp, #0x40
    stp x29, x30, [sp, #0x30]
    add x29, sp, #0x30
    ldp x8, x9, [sp, #0x40]
    ldr x10, [sp, #0x50]
    ldp x11, x12, [sp, #0x68]
    stp x8, x9, [sp]
    stp x10, x11, [sp, #0x10]
    str x12, [sp, #0x20]
.global call_backup_rewrap_v2
call_backup_rewrap_v2:
    nop
    ldp x29, x30, [sp, #0x30]
    add sp, sp, #0x40
    ret

// 取设备状态（0x19）版本 1 → 0：多了卷属性串 x4/w5。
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

rpc_bad_argument:
    mov w0, #0x2c2
    movk w0, #0xe000, lsl #16
    ret
rpc_unsupported:
    mov w0, #0x2c7
    movk w0, #0xe000, lsl #16
    ret
