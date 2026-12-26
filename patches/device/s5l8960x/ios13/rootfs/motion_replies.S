/* M7（iOS 12 协处理器固件）的旧格式和 13 的布局互转。地址都是 __TEXT 内偏移。
 * 回包：从 CMMotionCoprocessorReply 分派里的长度比较跳进来，x0 = 访问者，x1 = 包，w2 = 长度。
 * 配置：从 CLOscar::configureMotionCoprocessor 发送前跳进来，x0 = this，x1 = 包，x8 = 发送函数。
 * 14 的两种回包与 13 相同，配置包又多了 3 字节（IOS14）。
 * 15 的运动回包尾部又多 2 字节，配置包在 14 的 0x1b 处插了 1 字节、尾部再多几项（IOS15）。 */

#define AT(target) start + ((target) - HOST)
#ifdef IOS15
#define ACCEPTED    0xca7fb8        /* 返回 1 */
#define REJECTED    0xca7fc0        /* 返回 0 */
#define MOTION      0xca7b88        /* 长度比较之后 */
#define PEDOMETER   0xca7b9c
#define CONFIGURED  0xc9e4b4
#define MOTION_LEN  0x69
#define SHIFT       1
#else
#define MOTION_LEN  0x67
#define SHIFT       0
#ifdef IOS14
#define ACCEPTED    0xb8ce0c        /* 返回 1 */
#define REJECTED    0xb8ce14        /* 返回 0 */
#define MOTION      0xb8ca54        /* 长度比较之后 */
#define PEDOMETER   0xb8ca68
#define CONFIGURED  0xb833cc
#else
#define ACCEPTED    0x9fa72c        /* 返回 1 */
#define REJECTED    0x9fa734        /* 返回 0 */
#define MOTION      0x9fa3d8        /* 长度比较之后 */
#define PEDOMETER   0x9fa3ec
#define CONFIGURED  0x9f1580
#endif
#endif

.p2align 2
start:
motion_state:                       /* 类型 3：0x5d → 0x67，0x58 处多一个时间，尾部多两个标志 */
    cmp     w2, #0x5d
    b.eq    1f
    cmp     w2, #MOTION_LEN
    b.ne    rejected
    b       AT(MOTION)
1:
    sub     sp, sp, #0x70
    ldp     q0, q1, [x1]
    stp     q0, q1, [sp]
    ldp     q0, q1, [x1, #0x20]
    stp     q0, q1, [sp, #0x20]
    ldp     x8, x9, [x1, #0x40]
    stp     x8, x9, [sp, #0x40]
    ldr     x8, [x1, #0x50]
    stp     x8, xzr, [sp, #0x50]
    ldr     w8, [x1, #0x58]
    ldrb    w9, [x1, #0x5c]
    stp     w8, w9, [sp, #0x60]
#ifdef IOS15
    strb    wzr, [sp, #0x68]
#endif
    mov     x1, sp
    ldr     x8, [x0]
    ldr     x8, [x8, #0x20]
    blr     x8
    add     sp, sp, #0x70
    b       AT(ACCEPTED)

pedometer_state:                    /* 类型 4：0x3d → 0x41，尾部多 4 字节 */
    cmp     w2, #0x3d
    b.eq    1f
    cmp     w2, #0x41
    b.ne    rejected
    b       AT(PEDOMETER)
1:
    sub     sp, sp, #0x50
    ldp     q0, q1, [x1]
    stp     q0, q1, [sp]
    ldr     q0, [x1, #0x20]
    ldur    q1, [x1, #0x2d]
    str     q0, [sp, #0x20]
    stur    q1, [sp, #0x2d]
    stur    wzr, [sp, #0x3d]
    mov     x1, sp
    ldr     x8, [x0]
    ldr     x8, [x8, #0x28]
    blr     x8
    add     sp, sp, #0x50
    b       AT(ACCEPTED)

rejected:
    b       AT(REJECTED)

configure:                          /* 命令 6：0x2e → 0x2f，0x1d 处多一个 captureMode，12 的初值是 4 */
#if defined(IOS14) || defined(IOS15)
    /* 14：0x31。15：0x36，0x1b 起比 14 靠后 SHIFT 字节。0x1a 插了 ignoreDynamicBias，后移的几项又没有 captureMode，从 0x1e 起重新对齐，尾部多 2 字节（全 0） */
    sub     sp, sp, #0x30
    ldr     q0, [x1]
    ldrh    w9, [x1, #0x18]
    ldr     x10, [x1, #0x10]
    ldur    w11, [x1, #0x1b + SHIFT]
    ldur    q1, [x1, #0x1e + SHIFT]
    ldrb    w12, [x1, #0x2e + SHIFT]
    mov     w13, #4
    bfi     w11, w13, #24, #8           /* 0x1d：captureMode */
    str     q0, [sp]
    str     x10, [sp, #0x10]
    strh    w9, [sp, #0x18]
    stur    w11, [sp, #0x1a]
    stur    q1, [sp, #0x1e]
    strb    w12, [sp, #0x2e]
#else
    sub     sp, sp, #0x30
    ldr     q0, [x1]
    ldur    q1, [x1, #0xd]
    ldur    q2, [x1, #0x1d]
    ldrb    w9, [x1, #0x2d]
    mov     w10, #4
    str     q0, [sp]
    stur    q1, [sp, #0xd]
    strb    w10, [sp, #0x1d]
    stur    q2, [sp, #0x1e]
    strb    w9, [sp, #0x2e]
#endif
    mov     x1, sp
    mov     w2, #0x2f
    blr     x8
    add     sp, sp, #0x30
    b       AT(CONFIGURED)
