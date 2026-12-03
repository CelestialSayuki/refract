// A8 (ARMv8.0) 用户态 LSE/LDAPR 模拟。从 handle_uncategorized 的 EL0 分支进入：
// x19 = arm_saved_state64*，[sp,#0x24] = 已 copyin 的指令，x8/w9/w21 是原路径要用的值。
// 内存访问用 LDAXR/STLXR 直接作用于用户地址；缺页由 copyio 恢复表里登记的区间交给 vm_fault，
// 解决不了就跳 _lse_recover，回到原来的 SIGILL 路径。
.text
.p2align 2
.globl _lse_entry
_lse_entry:
    stp x8, x9, [sp, #-0x20]!
    ldr w10, [x19]
    cmp w10, #0x15                  // 只处理 64 位线程
    b.ne .Lfail
    ldr w0, [sp, #0x44]             // 指令
    ubfx x1, x0, #30, #2            // size
    ubfx x2, x0, #16, #5            // Rs
    ubfx x3, x0, #5, #5             // Rn
    and x4, x0, #31                 // Rt
    add x10, x19, #8                // x[0]
    cmp x3, #31
    b.ne 1f
    ldr x5, [x19, #0x100]           // Rn==31 -> SP
    b 2f
1:  ldr x5, [x10, x3, lsl #3]
2:  mov x6, #0                      // Xs
    cmp x2, #31
    b.eq 3f
    ldr x6, [x10, x2, lsl #3]
3:  mov x7, #0                      // Xt
    cmp x4, #31
    b.eq 4f
    ldr x7, [x10, x4, lsl #3]
4:  // mask / sign shift
    mov x11, #8
    lsl x11, x11, x1                // bits
    mov x15, #64
    sub x15, x15, x11               // 64-bits
    mov x17, #-1
    lsr x17, x17, x15               // mask
    // 分类
    mov w12, #0x0c00
    movk w12, #0x3f20, lsl #16
    and w12, w0, w12
    movz w13, #0x3820, lsl #16
    cmp w12, w13
    b.eq .Lamo
    mov w12, #0x7c00
    movk w12, #0x3fa0, lsl #16
    and w12, w0, w12
    mov w13, #0x7c00
    movk w13, #0x08a0, lsl #16
    cmp w12, w13
    b.ne .Lfail
    mov x14, #16                    // 16 = CAS
    b .Lgo
.Lamo:
    ubfx x14, x0, #12, #4           // o3:opc, 0..7 ld<op>, 8 swp, 12 ldapr
    cmp x14, #8
    b.ls .Lgo
    cmp x14, #12
    b.ne .Lfail
    cmp x2, #31                     // ldapr 要求 Rs==31
    b.ne .Lfail

_lse_go:
.Lgo:
.globl _lse_ll_start
_lse_ll_start:
.Lll:
    cmp x1, #0
    b.eq 10f
    cmp x1, #1
    b.eq 11f
    cmp x1, #2
    b.eq 12f
    ldaxr x12, [x5]
    b 20f
10: ldaxrb w12, [x5]
    b 20f
11: ldaxrh w12, [x5]
    b 20f
12: ldaxr w12, [x5]
20: // x12 = old（零扩展），算 x13 = new
    cmp x14, #16
    b.eq 30f
    cmp x14, #12
    b.eq 40f                        // ldapr：不写
    cmp x14, #8
    b.eq 28f
    cmp x14, #0
    b.eq 21f
    cmp x14, #1
    b.eq 22f
    cmp x14, #2
    b.eq 23f
    cmp x14, #3
    b.eq 24f
    cmp x14, #5
    b.ls 25f                        // 4 smax / 5 smin
    and x10, x12, x17               // 6 umax / 7 umin
    and x11, x6, x17
    cmp x10, x11
    cmp x14, #6
    b.ne 27f
    and x10, x12, x17
    cmp x10, x11
    csel x13, x12, x6, hi
    b 50f
27: and x10, x12, x17
    cmp x10, x11
    csel x13, x12, x6, lo
    b 50f
25: lslv x10, x12, x15
    asrv x10, x10, x15
    lslv x11, x6, x15
    asrv x11, x11, x15
    cmp x10, x11
    cmp x14, #4
    b.ne 26f
    lslv x10, x12, x15
    asrv x10, x10, x15
    cmp x10, x11
    csel x13, x12, x6, gt
    b 50f
26: lslv x10, x12, x15
    asrv x10, x10, x15
    cmp x10, x11
    csel x13, x12, x6, lt
    b 50f
21: add x13, x12, x6
    b 50f
22: bic x13, x12, x6
    b 50f
23: eor x13, x12, x6
    b 50f
24: orr x13, x12, x6
    b 50f
28: mov x13, x6                     // swp
    b 50f
30: and x10, x6, x17                // cas：old == Xs ?
    cmp x12, x10
    b.ne 40f
    mov x13, x7
50: cmp x1, #0
    b.eq 51f
    cmp x1, #1
    b.eq 52f
    cmp x1, #2
    b.eq 53f
    stlxr w16, x13, [x5]
    b 54f
51: stlxrb w16, w13, [x5]
    b 54f
52: stlxrh w16, w13, [x5]
    b 54f
53: stlxr w16, w13, [x5]
54: cbnz w16, .Lll
    b 60f
40: clrex
.globl _lse_ll_end
_lse_ll_end:
60: // 写回结果
    add x10, x19, #8
    cmp x14, #16
    b.ne 61f
    cmp x2, #31                     // cas：Rs <- old
    b.eq 62f
    str x12, [x10, x2, lsl #3]
    b 62f
61: cmp x4, #31                     // 其余：Rt <- old
    b.eq 62f
    str x12, [x10, x4, lsl #3]
62: ldr x10, [x19, #0x108]
    add x10, x10, #4
    str x10, [x19, #0x108]
    add sp, sp, #0x20
.globl _lse_done
_lse_done:
    nop                             // b handle_uncategorized 尾声（栈保护检查 + ret）

.globl _lse_recover
_lse_recover:
.Lfail:
    ldp x8, x9, [sp], #0x20
    cmp w9, w21
.globl _lse_back
_lse_back:
    nop                             // b 原 0x...c3ec

.p2align 3
.globl _lse_table
_lse_table:
    .space 0x18 * 11
