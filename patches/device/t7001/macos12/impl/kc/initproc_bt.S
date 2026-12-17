// 调试：launchd（initproc）退出时的 panic 改走这里，带上它的用户态现场。
// 当前线程 upcb（thread+0xf0）：pc +0x108、lr +0xf8、fp +0xf0；沿 fp 链 copyin 8 层返回地址，
// 再取 lr-8 起 16 字节指令（DSC 里按字节找，反推滑动）。地址空间此时还在。不返回。
.text
.p2align 2
.globl _initproc_bt
_initproc_bt:
    sub sp, sp, #0x100
    mov x9, sp
    add x10, sp, #0x100
1:  stp xzr, xzr, [x9], #0x10
    cmp x9, x10
    b.lo 1b
    mrs x19, tpidr_el1
    ldr x19, [x19, #0xf0]
    ldr x20, [x19, #0x108]          // pc
    ldr x21, [x19, #0xf8]           // lr
    ldr x22, [x19, #0xf0]           // fp
    stp x20, x21, [sp]
    mov x24, #0
2:  cmp x24, #8
    b.eq 3f
    cbz x22, 3f
    mov x0, x22
    add x1, sp, #0xc0
    mov x2, #16
.globl _initproc_copyin1
_initproc_copyin1:
    nop                             // bl copyin
    cbnz w0, 3f
    ldp x22, x9, [sp, #0xc0]        // 上一层 fp、返回地址
    add x10, sp, #0x10
    str x9, [x10, x24, lsl #3]
    add x24, x24, #1
    b 2b
3:  sub x0, x21, #8
    add x1, sp, #0x50
    mov x2, #16
.globl _initproc_copyin2
_initproc_copyin2:
    nop                             // bl copyin
    adr x0, .Lfmt
.globl _initproc_panic
_initproc_panic:
    nop                             // bl panic
.Lfmt:
    .asciz "refract: initproc exit pc=0x%llx lr=0x%llx bt=0x%llx 0x%llx 0x%llx 0x%llx 0x%llx 0x%llx 0x%llx 0x%llx lrcode=%016llx %016llx"
