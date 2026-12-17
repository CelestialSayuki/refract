// commpage 文本页（PFZ）：macOS libplatform 的 OSAtomicFifoEnqueue/Dequeue 通过 apple 字符串 pfz=0x…
// 拿到这页的用户地址，跳 +0（入队）/ +4（出队）。iOS 内核建了这页、也传了地址，但没编 PFZ 代码，页是空的。
//
// _pfz_start.._pfz_end 照搬 macOS 12.6 内核拷进这页的内容（xnu osfmk/arm64/commpage/commpage_asm.s，
// 布局、锁协议、x15 推迟抢占协议都不变），只为 ARMv8.0 改三处：去掉 pacibsp（本就是 HINT）、
// retab → ret、casa 取锁 → ldaxr/stxr。iOS 内核不认识 PFZ，不会置 x15，pfz_exit 那条 trap 不会走到；
// 正确性只靠锁字（队列头 +0x10），与是否被抢占无关。
//
// _pfz_hook 在 commpage 初始化保存文本页内核地址（x8）处进入：先执行被替换的原指令，
// 再把 PFZ 代码拷进文本页并做 D/I cache 同步，然后回原处。

.text
.p2align 2

.globl _pfz_hook
_pfz_hook:
    nop                             // 原指令：str x8, [xN, #commpage_text_kernel_addr]
    adr x10, .Lstart
    adr x11, .Lend
    mov x13, x8
1:  ldr w12, [x10], #4
    str w12, [x13], #4
    cmp x10, x11
    b.lo 1b
    mov x10, x8
2:  dc cvau, x10
    add x10, x10, #64
    cmp x10, x13
    b.lo 2b
    dsb ish
    ic iallu
    dsb ish
    isb
.globl _pfz_back
_pfz_back:
    nop                             // b 原指令下一条

.p2align 2
.globl _pfz_start
_pfz_start:
.Lstart:
    b pfz_enqueue                   // +0
    b pfz_dequeue                   // +4
    .rept 30
    brk #0x29a
    .endr

// x0 = list, x1 = new, x2 = offset, x3 = &lock；x0 = 0 成功，-1 锁忙
pfz_trylock_enqueue:
    stp x29, x30, [sp, #-0x10]!
    mov x29, sp
    mov w11, #1
1:  ldaxr w10, [x3]
    cbnz w10, 2f
    stxr w12, w11, [x3]
    cbnz w12, 1b
    ldr x10, [x0, #0x8]             // tail
    cbnz x10, 3f
    str x1, [x0]                    // head = new
    b 4f
3:  str x1, [x10, x2]               // tail->next = new
4:  str x1, [x0, #0x8]              // tail = new
    stlr wzr, [x3]
    mov x0, xzr
    b 5f
2:  clrex
    mov x0, #-1
5:  mov sp, x29
    ldp x29, x30, [sp], #0x10
    ret

// x0 = list, x1 = offset, x2 = &lock；x0 = 取出的元素 / 0 空 / -1 锁忙
pfz_trylock_dequeue:
    stp x29, x30, [sp, #-0x10]!
    mov x29, sp
    mov w11, #1
1:  ldaxr w10, [x2]
    cbnz w10, 2f
    stxr w12, w11, [x2]
    cbnz w12, 1b
    ldr x10, [x0]                   // head
    cbz x10, 3f
    ldr x11, [x10, x1]              // head->next
    cbnz x11, 4f
    str xzr, [x0, #0x8]             // tail = NULL
4:  str xzr, [x10, x1]
    str x11, [x0]
3:  mov x0, x10
    stlr wzr, [x2]
    b 5f
2:  clrex
    mov x0, #-1
5:  mov sp, x29
    ldp x29, x30, [sp], #0x10
    ret

pfz_enqueue:                        // OSAtomicFifoEnqueue(list, new, offset)
    stp x29, x30, [sp, #-0x10]!
    mov x29, sp
    str xzr, [x1, x2]
    mov x15, xzr
    add x3, x0, #0x10
1:  stp x0, xzr, [sp, #-0x10]!
    bl pfz_trylock_enqueue
    mov x9, x0
    ldp x0, xzr, [sp], #0x10
    cbz x15, 2f
    mov x15, xzr
    bl pfz_exit
2:  cbz x9, 9f
    ldxr w9, [x3]
    cbz w9, 6f
    wfe
    stp x0, xzr, [sp, #-0x10]!
    bl pfz_trylock_enqueue
    mov x9, x0
    ldp x0, xzr, [sp], #0x10
    cbz x9, 7f
    stp x0, x1, [sp, #-0x10]!
    stp x2, x9, [sp, #-0x10]!
    mov x0, x3
    bl pfz_wait_lock
    ldp x2, x9, [sp], #0x10
    ldp x0, x1, [sp], #0x10
    b 1b
6:  clrex
    cbz x15, 1b
    mov x15, xzr
    bl pfz_exit
    b 1b
7:  cbz x15, 9f
    mov x15, xzr
    bl pfz_exit
9:  mov sp, x29
    ldp x29, x30, [sp], #0x10
    ret

pfz_dequeue:                        // OSAtomicFifoDequeue(list, offset)
    stp x29, x30, [sp, #-0x10]!
    mov x29, sp
    mov x15, xzr
    add x2, x0, #0x10
1:  stp x0, xzr, [sp, #-0x10]!
    bl pfz_trylock_dequeue
    mov x9, x0
    ldp x0, xzr, [sp], #0x10
    cbz x15, 2f
    mov x15, xzr
    bl pfz_exit
2:  cmn x9, #1
    b.ne 9f
    ldxr w9, [x2]
    cbz w9, 6f
    wfe
    stp x0, xzr, [sp, #-0x10]!
    bl pfz_trylock_dequeue
    mov x9, x0
    ldp x0, xzr, [sp], #0x10
    cmn x9, #1
    b.ne 7f
    stp x0, x1, [sp, #-0x10]!
    stp x2, x9, [sp, #-0x10]!
    mov x0, x2
    bl pfz_wait_lock
    ldp x2, x9, [sp], #0x10
    ldp x0, x1, [sp], #0x10
    b 1b
7:  cbz x15, 9f
    mov x15, xzr
    bl pfz_exit
    b 9f
6:  clrex
    cbz x15, 1b
    mov x15, xzr
    bl pfz_exit
    b 1b
9:  mov x0, x9
    mov sp, x29
    ldp x29, x30, [sp], #0x10
    ret

pfz_exit:                           // mach trap 58（PFZ 推迟的抢占在这里兑现）
    stp x29, x30, [sp, #-0x10]!
    mov x29, sp
    stp x0, x1, [sp, #-0x10]!
    mov x16, #-58
    svc #0x80
    ldp x0, x1, [sp], #0x10
    mov sp, x29
    ldp x29, x30, [sp], #0x10
    ret

pfz_wait_lock:                      // x0 = &lock，等到锁空
    stp x29, x30, [sp, #-0x10]!
    mov x29, sp
    cbz x15, 1f
    mov x15, xzr
    bl pfz_exit
1:  ldxr w9, [x0]
    cbz w9, 2f
    wfe
    b 1b
2:  clrex
    mov sp, x29
    ldp x29, x30, [sp], #0x10
    ret
.globl _pfz_end
_pfz_end:
.Lend:
