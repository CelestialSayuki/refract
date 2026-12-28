/* 14 的 IOAccelNewResourceArgs 在 +0x38 插了 8 字节（公共部分 0x60 → 0x68），后面的字段都往后挪，A7 驱动填的是旧布局。
 * 驱动里每个建资源的调用改跳到这里：在新栈帧里换成新布局、长度 0x78，再调原目标。
 * 入口按“参数指针在哪、长度在哪”分：Rn = 寄存器，Sn = 栈上第 n 字节。x9–x16 是调用方不保留的寄存器。
 * SUPER / SEND / CREATE 是原来那几个桩相对本段开头的偏移。 */

.p2align 2
start:
.macro args14 from
    stp     x29, x30, [sp, #-0x10]!
    mov     x29, sp
    sub     sp, sp, #0xb0
    ldp     x9, x10, [x29, #0x10]       /* 栈上的其余参数 */
    ldp     x11, x12, [x29, #0x20]
    ldp     x13, x14, [x29, #0x30]
    stp     x9, x10, [sp]
    stp     x11, x12, [sp, #0x10]
    stp     x13, x14, [sp, #0x20]
    mov     x16, \from
    ldp     x9, x10, [x16]
    ldp     x11, x12, [x16, #0x10]
    ldp     x13, x14, [x16, #0x20]
    ldr     x15, [x16, #0x30]
    stp     x9, x10, [sp, #0x30]
    stp     x11, x12, [sp, #0x40]
    stp     x13, x14, [sp, #0x50]
    stp     x15, xzr, [sp, #0x60]
    ldp     x9, x10, [x16, #0x38]
    ldp     x11, x12, [x16, #0x48]
    ldp     x13, x14, [x16, #0x58]
    ldr     x15, [x16, #0x68]
    stp     x9, x10, [sp, #0x70]
    stp     x11, x12, [sp, #0x80]
    stp     x13, x14, [sp, #0x90]
    str     x15, [sp, #0xa0]
    mov     w9, #0x78
.endm
.macro call target
    bl      start + (\target)
    mov     sp, x29
    ldp     x29, x30, [sp], #0x10
    ret
.endm

super_R7_S0:
    args14  x7
    add     x7, sp, #0x30
    str     w9, [sp]
    call    SUPER
super_R4_R5:
    args14  x4
    add     x4, sp, #0x30
    mov     w5, w9
    call    SUPER
super_R5_R6:
    args14  x5
    add     x5, sp, #0x30
    mov     w6, w9
    call    SUPER
send_R4_R5:
    args14  x4
    add     x4, sp, #0x30
    mov     w5, w9
    call    SEND
create_R1_R2:
    args14  x1
    add     x1, sp, #0x30
    mov     w2, w9
    call    CREATE
super_S0_S8:
    ldr     x17, [sp]
    args14  x17
    add     x10, sp, #0x30
    str     x10, [sp]
    str     w9, [sp, #8]
    call    SUPER
super_S18_S20:
    ldr     x17, [sp, #0x18]
    args14  x17
    add     x10, sp, #0x30
    str     x10, [sp, #0x18]
    str     w9, [sp, #0x20]
    call    SUPER
