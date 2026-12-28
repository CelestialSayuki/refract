/* EUR4（Mav7，radio 1）在 13.7 libBBUpdaterDynamic 里缺的三个函数，按 12.5.8 的 1467 版重写。
 * 放在 13 给 radio 2–8 填进度权重的函数（HOST）里，J72 走不到它；栈帧按该函数的 unwind 编码保存 x19–x24。
 * 地址都是库内偏移：HOST 由 baseband_product.py 传入，ETLDLOAD 的四个函数没有桩，取导出地址后远调用。 */

#define AT(target) start + ((target) - HOST)

#define OPERATOR_NEW            0xbb3a4
#define STACK_CHK_FAIL          (-0x6f85c08)
#define STACK_GUARD_SLOT        0x242d0988
#define CF_ALLOCATOR_SLOT       0x242d09b0
#define CF_DATA_CREATE          (-0x6b78990)
#define FRAME_FREE              0xba63c
#define CREATE_SERIAL           0xba2b8
#define PARSE_SERIAL            0xba2f4
#define RECEIVE                 0xba30c
#define SEND                    0xba318
#define NEW_SERIAL              0x909bc         /* (字节, 位数) */
#define NEW_CHIP_ID             0x90d94         /* (chip id) */
#define PK_HASH_VTABLE          0x242d75e8
#define SET_WEIGHT              0x44034         /* (进度表, 阶段, 毫秒) */
#define CHECK_FUSING            0x64ba0
#define SEND_RESET              0xa8624
#define WAIT_RESET              0xa8714

#define BOOTUP                  0xdc7c          /* (控制器, 固件来源, 是否重试)：推完固件就返回 */
#define PREPARE_STAGE           0x1576c         /* (控制器, 复位, 阶段)：等到该阶段的通道能建立 */
#define PING_BOOTED             0xdfbc          /* (控制器)：同上再 ping，失败时报错 */

#define UPLINK                  0x38
#define RESPONSE                0x08
#define BUFFER                  0x68

.macro far reg, target
    adr     \reg, start
    movz    w17, #((\target - HOST) & 0xffff)
    movk    w17, #((\target - HOST) >> 16), lsl #16
    add     \reg, \reg, x17
.endm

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

.text
.align 2
/* 12:0x7bc30：各阶段的进度权重 */
start:
weights:
    stp     x24, x23, [sp, #-0x40]!
    stp     x22, x21, [sp, #0x10]
    stp     x20, x19, [sp, #0x20]
    stp     x29, x30, [sp, #0x30]
    add     x29, sp, #0x30
    mov     x19, x0
    adr     x20, table
1:  ldp     w1, w8, [x20], #8
    cbz     w1, 2f
    ucvtf   d0, w8
    mov     x0, x19
    bl      AT(SET_WEIGHT)
    b       1b
2:  ldp     x29, x30, [sp, #0x30]
    ldp     x20, x19, [sp, #0x20]
    ldp     x22, x21, [sp, #0x10]
    ldp     x24, x23, [sp], #0x40
    ret
table:
    .word   1, 1000, 3, 1000, 4, 2000, 9, 15000, 6, 1000, 7, 240000, 8, 240000, 0, 0

/* 12:0x71318：BBUEUR4Initializer 的复位。Mav7 的 EFS 在自己的闪存里，不做 Mav10 的 EFS 同步 */
reset:
    stp     x24, x23, [sp, #-0x40]!
    stp     x22, x21, [sp, #0x10]
    stp     x20, x19, [sp, #0x20]
    stp     x29, x30, [sp, #0x30]
    add     x29, sp, #0x30
    mov     x20, x4
    mov     x22, x3
    mov     x19, x1
    mov     x21, x0
    orr     w8, w3, #2
    cmp     w8, #3
    b.ne    1f
    bl      AT(CHECK_FUSING)
    cbnz    w0, 2f
1:  mov     x0, x21
    mov     x1, x19
    mov     x2, x22
    bl      AT(SEND_RESET)
    cbnz    w0, 2f
    ldr     x8, [x21]
    ldr     x8, [x8, #0x190]
    mov     x0, x21
    blr     x8
    mov     x3, x0
    mov     x0, x21
    mov     x1, x19
    mov     x2, x20
    ldp     x29, x30, [sp, #0x30]
    ldp     x20, x19, [sp, #0x20]
    ldp     x22, x21, [sp, #0x10]
    ldp     x24, x23, [sp], #0x40
    b       AT(WAIT_RESET)
2:  ldp     x29, x30, [sp, #0x30]
    ldp     x20, x19, [sp, #0x20]
    ldp     x22, x21, [sp, #0x10]
    ldp     x24, x23, [sp], #0x40
    ret

/* 12:0x64984：普通开机推完固件后等模块起来再返回（每次 23.5 秒，最多 6 次），CommCenter 随后才接管。
 * 13 的普通开机推完就返回。最后一次交给 13 自己的函数，由它报错 */
boot:
    stp     x24, x23, [sp, #-0x40]!
    stp     x22, x21, [sp, #0x10]
    stp     x20, x19, [sp, #0x20]
    stp     x29, x30, [sp, #0x30]
    add     x29, sp, #0x30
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
    bl      AT(PING_BOOTED)
    cbnz    w0, 3f
2:  ldr     x0, [x19, #0x40]                    /* 放开通道，12 是析构时放 */
    ldr     x8, [x0]
    ldr     x8, [x8, #0x28]
    add     x1, x19, #0x88
    blr     x8
    mov     w0, #0
3:  ldp     x29, x30, [sp, #0x30]
    ldp     x20, x19, [sp, #0x20]
    ldp     x22, x21, [sp, #0x10]
    ldp     x24, x23, [sp], #0x40
    ret

/* 12:0x769b8：BBUEUR4Loader 向 DLOAD 取序列号、芯片 ID、公钥哈希，填进个性化参数。
 * 12 建请求失败时抛异常，这里同收发失败一样返回 3 */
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
    bl      AT(CF_DATA_CREATE)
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
2:  bl      AT(STACK_CHK_FAIL)
