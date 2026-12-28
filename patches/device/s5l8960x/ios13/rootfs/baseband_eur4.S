/* EUR4（Mav7，radio 1）在 13.7 libBBUpdaterDynamic 里缺的函数，按 12.5.8 的 1467 版重写；和 14、15 相同的在 mav7.S。
 * 放在 13 给 radio 2–8 填进度权重的函数（HOST）里，J72 走不到它；栈帧按该函数的 unwind 编码保存 x19–x24。
 * 地址都是库内偏移：HOST 由 __init__.py 传入，ETLDLOAD 的四个函数没有桩，取导出地址后远调用。 */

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

.macro far reg, target
    adr     \reg, start
    movz    w17, #((\target - HOST) & 0xffff)
    movk    w17, #((\target - HOST) >> 16), lsl #16
    add     \reg, \reg, x17
.endm

.macro far_or_near target
    bl      AT(\target)
.endm

.macro ping_booted
    bl      AT(PING_BOOTED)
.endm

#include "../../rootfs/baseband_mav7.S"

.text
.align 2
start:
eur4_weights

/* 12:0x71318：BBUEUR4Initializer 的复位。Mav7 的 EFS 在自己的闪存里，不做 Mav10 的 EFS 同步 */
reset:
    enter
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
2:  leave

eur4_boot

eur4_query
