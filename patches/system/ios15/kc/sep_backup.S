.text
.p2align 2
// SKS31 backup rewrap (sel 113 aks_backup_rewrap_key) -> v0 (sel 24 path, what 14 sent; the N56 SEP
// answers v1 with -13 -> e007c00d, backupd "files with missing encryption keys"). Same encoder pair and
// ABI as 16 (20M73): v1 = v0 plus a volume-backup blob x4/w5, the remaining fields shifted by 0x10:
// x2/w3 same, w6 -> w4, x7 -> x5, flags s0 -> w6, blob s8/s16 -> x7/s0, out s24/s32 -> s8/s16.
// The extra blob has no v0 field and is dropped. Flags 0x1c -> 0xc as 14 sends (bit 0x10 is modern-only).
.global backup_rewrap_v1
backup_rewrap_v1:
    sub sp, sp, #0x30
    stp x29, x30, [sp, #0x20]
    add x29, sp, #0x20
    mov w4, w6
    mov x5, x7
    ldr w6, [sp, #0x30]
    and w6, w6, #0xffffffef
    ldr x7, [sp, #0x38]
    ldr w8, [sp, #0x40]
    ldp x9, x10, [sp, #0x48]
    str x8, [sp]
    stp x9, x10, [sp, #8]
.global call_backup_rewrap_v1
call_backup_rewrap_v1:
    nop
    ldp x29, x30, [sp, #0x20]
    add sp, sp, #0x30
    ret
