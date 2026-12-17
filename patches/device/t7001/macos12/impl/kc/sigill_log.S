// handle_uncategorized 里 EL0 未定义指令（LSE 模拟也没接住）→ 直接 panic，把 pc/lr/指令字写进 panic 串。
// 调试用：printf 在紧接着的 panic 前刷不出来，panic 串一定上串口。x19 = arm_saved_state64*，x1 = codes。
.text
.p2align 2
.globl _sigill_log
_sigill_log:
    ldr x9, [x19, #0x108]           // pc
    ldr x10, [x19, #0xf8]           // lr
    ldr x11, [x1, #8]               // 指令字
    sub sp, sp, #0x20
    stp x9, x10, [sp]               // Darwin 可变参数走栈
    str x11, [sp, #0x10]
    adr x0, .Lfmt
.globl _sigill_panic
_sigill_panic:
    nop                             // bl panic
.Lfmt:
    .asciz "refract: EL0 SIGILL pc=0x%llx lr=0x%llx insn=0x%08llx"
