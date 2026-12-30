/* EUR4（Mav7，radio 1）各系统的 baseband_eur4.S 共用的部分：收发 DLOAD 命令的宏，和 weights / boot / query 三个函数。
 * 引入前先定义 AT 和三个随系统不同的宏：far（取库内地址）、far_or_near（调系统库函数）、ping_booted（最后一次等模块）。 */

#define UPLINK                  0x38
#define RESPONSE                0x08
#define BUFFER                  0x68
#ifndef CHANNEL
#define CHANNEL                 0x88            /* BBUpdaterController 里放开通道用的字段 */
#endif

.macro farcall target
    far     x16, \target
    blr     x16
.endm

/* 发一条 DLOAD 请求并收应答；失败跳 fail */
.macro receive_response
    cbz     w0, fail
    add     x0, sp, #UPLINK
    mov     x1, x21
    ldr     w2, [x22, #0x24]
    bl      AT(SEND)
    str     w0, [sp]
    add     x0, sp, #UPLINK
    bl      AT(FRAME_FREE)
    ldr     w0, [sp]
    cbz     w0, fail
    add     x0, sp, #RESPONSE
    mov     x1, x21
    mov     w2, #1
    ldr     w3, [x22, #0x24]
    bl      AT(RECEIVE)
    cbz     w0, fail
    add     x0, sp, #RESPONSE
    add     x1, sp, #BUFFER
.endm

.macro clear_frames
    movi    v0.16b, #0
    stur    q0, [sp, #0x08]
    stur    q0, [sp, #0x18]
    stur    q0, [sp, #0x28]
    stur    q0, [sp, #0x38]
    stur    q0, [sp, #0x48]
    stur    q0, [sp, #0x58]
    add     x0, sp, #UPLINK
.endm

.macro free_response
    str     w0, [sp]
    add     x0, sp, #RESPONSE
    bl      AT(FRAME_FREE)
    ldr     w0, [sp]
    cbz     w0, fail
.endm

.macro delete reg
    cbz     \reg, 9f
    ldr     x8, [\reg]
    ldr     x8, [x8, #8]
    mov     x0, \reg
    blr     x8
9:
.endm

.macro enter
    stp     x24, x23, [sp, #-0x40]!
    stp     x22, x21, [sp, #0x10]
    stp     x20, x19, [sp, #0x20]
    stp     x29, x30, [sp, #0x30]
    add     x29, sp, #0x30
.endm

.macro leave
    ldp     x29, x30, [sp, #0x30]
    ldp     x20, x19, [sp, #0x20]
    ldp     x22, x21, [sp, #0x10]
    ldp     x24, x23, [sp], #0x40
    ret
.endm

/* 12:0x7bc30：各阶段的进度权重 */
.macro eur4_weights
weights:
    enter
    mov     x19, x0
    adr     x20, table
1:  ldp     w1, w8, [x20], #8
    cbz     w1, 2f
    ucvtf   d0, w8
    mov     x0, x19
    bl      AT(SET_WEIGHT)
    b       1b
2:  leave
table:
    .word   1, 1000, 3, 1000, 4, 2000, 9, 15000, 6, 1000, 7, 240000, 8, 240000, 0, 0
.endm

/* 12:0x64984：普通开机推完固件后等模块起来再返回（每次 23.5 秒，最多 6 次），CommCenter 随后才接管。
 * 新系统的普通开机推完就返回。最后一次交给系统自己的函数，由它报错 */
.macro eur4_boot
boot:
    enter
    mov     x19, x0
    bl      AT(BOOTUP)
    cbnz    w0, 3f
    mov     w20, #5
1:  mov     x0, x19
    mov     w1, #0
    mov     w2, #8
    bl      AT(PREPARE_STAGE)
    cbz     w0, 2f
    subs    w20, w20, #1
    b.ne    1b
    mov     x0, x19
    ping_booted
    cbnz    w0, 3f
2:  ldr     x0, [x19, #0x40]                    /* 放开通道，12 是析构时放 */
    ldr     x8, [x0]
    ldr     x8, [x8, #0x28]
    add     x1, x19, #CHANNEL
    blr     x8
    mov     w0, #0
3:  leave
.endm

/* 12:0x769b8：BBUEUR4Loader 向 DLOAD 取序列号、芯片 ID、公钥哈希，填进个性化参数。
 * 12 建请求失败时抛异常，这里同收发失败一样返回 3 */
.macro eur4_query
query:
    sub     sp, sp, #0x1c0
    stp     x24, x23, [sp, #0x180]
    stp     x22, x21, [sp, #0x190]
    stp     x20, x19, [sp, #0x1a0]
    stp     x29, x30, [sp, #0x1b0]
    add     x29, sp, #0x1b0
    mov     x19, x2
    mov     x21, x1
    mov     x22, x0
    far     x8, STACK_GUARD_SLOT
    ldr     x8, [x8]
    ldr     x8, [x8]
    str     x8, [sp, #0x170]
    mov     x20, #0                             /* 序列号 */
    mov     x23, #0                             /* 芯片 ID */
    mov     x24, #0                             /* 公钥哈希 */

    clear_frames
    bl      AT(CREATE_SERIAL)
    receive_response
    mov     w2, #0x100
    add     x3, sp, #4
    bl      AT(PARSE_SERIAL)
    free_response
    add     x0, sp, #BUFFER
    ldr     w1, [sp, #4]
    bl      AT(NEW_SERIAL)
    mov     x20, x0

    clear_frames
    farcall CREATE_CHIP_ID
    receive_response
    add     x2, sp, #4
    farcall PARSE_CHIP_ID
    free_response
    ldr     w0, [sp, #4]
    bl      AT(NEW_CHIP_ID)
    mov     x23, x0

    clear_frames
    farcall CREATE_PK_HASH
    receive_response
    mov     w2, #0x100
    add     x3, sp, #4
    farcall PARSE_PK_HASH
    free_response
    mov     w0, #0x10
    bl      AT(OPERATOR_NEW)
    mov     x24, x0
    far     x8, PK_HASH_VTABLE
    str     x8, [x24]
    far     x8, CF_ALLOCATOR_SLOT
    ldr     x8, [x8]
    ldr     x0, [x8]
    add     x1, sp, #BUFFER
    ldr     w2, [sp, #4]
    lsr     w2, w2, #3
    far_or_near CF_DATA_CREATE
    str     x0, [x24, #8]

    cbz     x20, fail
    ldr     x8, [x19]
    ldr     x8, [x8, #0x10]
    mov     x0, x19
    mov     x1, x20
    blr     x8
    ldr     x0, [x19, #0x10]
    cbz     x0, 1f
    ldr     x8, [x0]
    ldr     x8, [x8, #8]
    blr     x8
1:  str     x23, [x19, #0x10]
    ldr     x8, [x19]
    ldr     x8, [x8, #0x18]
    mov     x0, x19
    mov     x1, x24
    blr     x8
    mov     w20, #0
    b       done
fail:
    delete  x20
    delete  x23
    delete  x24
    mov     w20, #3
done:
    far     x8, STACK_GUARD_SLOT
    ldr     x8, [x8]
    ldr     x8, [x8]
    ldr     x9, [sp, #0x170]
    cmp     x8, x9
    b.ne    2f
    mov     w0, w20
    ldp     x29, x30, [sp, #0x1b0]
    ldp     x20, x19, [sp, #0x1a0]
    ldp     x22, x21, [sp, #0x190]
    ldp     x24, x23, [sp, #0x180]
    add     sp, sp, #0x1c0
    ret
2:  far_or_near STACK_CHK_FAIL
.endm
