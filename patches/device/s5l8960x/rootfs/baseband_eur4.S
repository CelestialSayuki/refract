/* EUR4（Mav7，radio 1）在 14.8 / 15.8.8 libBBUpdaterDynamic 里缺的函数。两个版本共用这一份，地址由
 * <系统>/rootfs/baseband_product.py 传入（都是库内偏移），代码放在 radio 2,3,4,6,8 的编程器进度权重函数（HOST）里，J72 走不到它。
 * 栈帧按该函数的 unwind 编码保存 x19–x24。weights / boot / query 和 13 相同，在 mav7.S；
 * populate / complete / items / hashes 是按 13 的 BBUEUR4UpdateSource 重写的固件清单，借 Mav10 清单类的对象存放。 */

#define AT(target) start + ((target) - HOST)

/* 固件清单对象里借用的字段（Mav10 类的镜像指针，析构时系统会逐个释放）。前两个的位置和原来含义相同，
 * 取装载程序的 v20 / v58 不用改 */
#define RESTORE_SBL1            0xd8
#define SBL1                    0xe0
#define RPM                     0xe8
#define APPS                    0xf0
#define DSP3                    0xf8
#define SBL2                    0x100
#define DSP1                    0x108
#define DSP2                    0x110

#define KIND_SBL                1               /* MBN：sbl1 / sbl2 / rpm */
#define KIND_ELF                2               /* apps */
#define KIND_DSP                3

.macro far reg, target
    adr     \reg, start
    movz    w17, #((\target - HOST) & 0xffff)
    movk    w17, #(((\target - HOST) >> 16) & 0xffff), lsl #16
    add     \reg, \reg, w17, sxtw
.endm

.macro far_or_near target
    farcall \target
.endm

.macro ping_booted
    mov     x1, #0                              /* 不带延时 */
    mov     w2, #0
    bl      AT(PING_BOOTED)
.endm

#include "baseband_mav7.S"

.text
.align 2
start:
eur4_weights

/* 固件清单的读入：文件名、加载地址与 13 相同；缺的文件跳过，齐不齐由 complete 判断 */
.macro file name, load, field, kind, number, tag
100:
    .ascii  "\name"
101:
    .zero   16 - (101b - 100b)
    .word   \load
    .hword  \field
    .byte   101b - 100b, \kind
102:
    .ascii  "\tag"
103:
    .zero   4 - (103b - 102b)
    .byte   103b - 102b, \number, 0, 0
.endm
files:
    file    "restoresbl1.mbn", 0x2a000000, RESTORE_SBL1, KIND_SBL, 0, "SBL"
    file    "sbl1.mbn", 0x2a000000, SBL1, KIND_SBL, 0, "SBL"
    file    "sbl2.mbn", 0x40000000, SBL2, KIND_SBL, 0, "SBL"
    file    "rpm.mbn", 0x2e000, RPM, KIND_SBL, 0, "RPM"
    file    "apps.mbn", 0, APPS, KIND_ELF, 0, ""
    file    "dsp1.mbn", 0, DSP1, KIND_DSP, 1, ""
    file    "dsp2.mbn", 0, DSP2, KIND_DSP, 2, ""
    file    "dsp3.mbn", 0, DSP3, KIND_DSP, 3, ""
files_end:

populate:
    enter
    sub     sp, sp, #0x20
    mov     x19, x0
    adr     x20, files
1:  ldr     q0, [x20]                           /* std::string：短串直接放在对象里，长度在末字节 */
    str     q0, [sp]
    str     xzr, [sp, #0x10]
    ldrb    w8, [x20, #0x16]
    strb    w8, [sp, #0x17]
    mov     x0, x19
    mov     x1, sp
    bl      AT(FILE_EXISTS)
    tbz     w0, #0, 5f
    mov     x0, x19
    mov     x1, sp
    ldr     w2, [x20, #0x10]
    bl      AT(FILE_READ)
    cbz     x0, 5f
    mov     x21, x0
    ldrb    w23, [x20, #0x17]
    mov     w8, #0x20
    mov     w0, #0x58
    cmp     w23, #KIND_ELF
    csel    w0, w8, w0, eq
    bl      AT(OPERATOR_NEW)
    mov     x22, x0
    mov     x1, x21
    cmp     w23, #KIND_ELF
    b.eq    2f
    b.hi    3f
    mov     w2, #0
    bl      AT(MBN_IMAGE)
    far     x8, SBL_VTABLE
    str     x8, [x22]
    ldr     w8, [x20, #0x18]
    stp     x8, xzr, [x22, #0x40]               /* 镜像的名字 */
    str     xzr, [x22, #0x50]
    ldrb    w8, [x20, #0x1c]
    strb    w8, [x22, #0x57]
    b       4f
2:  far     x8, APPS_VTABLE
    stp     x8, x21, [x22]
    stp     xzr, xzr, [x22, #0x10]
    mov     w0, #0x48
    bl      AT(OPERATOR_NEW)
    mov     x24, x0
    mov     x1, x21
    mov     w2, #0
    bl      AT(ELF_PARSER)
    str     x24, [x22, #0x10]
    b       4f
3:  ldrb    w2, [x20, #0x1d]
    mov     w3, #0
    bl      AT(DSP_IMAGE)
4:  ldrh    w8, [x20, #0x14]
    str     x22, [x19, x8]
5:  add     x20, x20, #0x20
    adr     x8, files_end
    cmp     x20, x8
    b.ne    1b
    add     sp, sp, #0x20
    leave

/* 镜像齐全返回 0，否则 0x23（与 13 相同，restoresbl1 可以没有） */
complete:
    enter
    mov     x19, x0
    adr     x20, order
1:  ldrh    w8, [x20, #2]
    cbz     w8, 2f
    ldr     x0, [x19, x8]
    cbz     x0, 3f
    add     x20, x20, #4
    b       1b
2:  ldr     x0, [x19, #SBL1]
    cbz     x0, 3f
    ldr     x8, [x0]
    ldr     x8, [x8, #0x40]
    blr     x8
    cbz     x0, 3f
    ldr     x0, [x19, #SBL2]
    ldr     x8, [x0]
    ldr     x8, [x8, #0x40]
    blr     x8
    cbz     x0, 3f
    mov     w0, #0
    leave
3:  mov     w0, #0x23
    leave
order:                                          /* 推送次序：条目类型、镜像字段 */
    .hword  0x4002, RPM, 0x4001, SBL2, 0x4005, DSP2, 0x4006, DSP3, 0x4004, DSP1, 0x4003, APPS, 0, 0

/* 待推送的条目：std::list<BBUProgrammerItem *> * */
items:
    enter
    mov     x19, x0
    mov     w0, #0x18
    bl      AT(OPERATOR_NEW)
    mov     x20, x0
    stp     x0, x0, [x0]
    str     xzr, [x0, #0x10]
    adr     x21, order
1:  ldrh    w23, [x21]
    ldrh    w8, [x21, #2]
    cbz     w23, 3f
    add     x21, x21, #4
    ldr     x24, [x19, x8]
    cbz     x24, 1b
    mov     w0, #0x18
    bl      AT(OPERATOR_NEW)
    mov     x22, x0
    mov     w1, w23
    mov     x2, x24
    bl      AT(EUR4_ITEM)
    mov     w0, #0x18
    bl      AT(OPERATOR_NEW)
    ldr     x8, [x20]                           /* 接到表尾 */
    stp     x8, x20, [x0]
    str     x22, [x0, #0x10]
    str     x0, [x8, #8]
    str     x0, [x20]
    ldr     x8, [x20, #0x10]
    add     x8, x8, #1
    str     x8, [x20, #0x10]
    b       1b
3:  mov     x0, x20
    leave

/* 各镜像的摘要（个性化请求用）；w1 为 0 时全零。镜像算出 32 字节，取用时按 ManifestStatusGetHashSize 截取 */
hashes:
    enter
    mov     x19, x0
    mov     w23, w1
    mov     w0, #0xe8
    bl      AT(OPERATOR_NEW)
    mov     x20, x0
    far     x8, HASH_VTABLE
    str     x8, [x0], #8
    mov     x22, x0
    movi    v0.16b, #0
    mov     w8, #7
1:  stp     q0, q0, [x0], #0x20
    subs    w8, w8, #1
    b.ne    1b
    cbz     w23, 4f
    adr     x21, hashed
2:  ldrh    w8, [x21], #2
    cbz     w8, 4f
    ldr     x0, [x19, x8]
    cbz     x0, 3f
    ldr     x8, [x0]
    ldr     x8, [x8, #0x38]
    mov     x1, x22
    mov     w2, #0
    blr     x8
3:  add     x22, x22, #0x20
    b       2b
4:  mov     x0, x20
    leave
hashed:
    .hword  SBL1, SBL2, RPM, APPS, DSP1, DSP2, DSP3, 0

eur4_boot

eur4_query
