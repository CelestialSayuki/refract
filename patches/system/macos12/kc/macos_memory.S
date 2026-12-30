// kc.macos_memory 的跳板：k_ 开头的是内核里的地址，由 macos_memory.py 给出。

// compressor_needs_to_swap 判定该换出：检查交换空间后返回 1
.globl hk_swap_room
hk_swap_room:
    bl refract_swap_room
    b k_return_swap

// c_seg_allocate 开头，x0 = 参数
.globl hk_segment_room
hk_segment_room:
    str x0, [sp, #-16]!
    bl refract_segment_room
    ldr x0, [sp], #16
    ldr x20, [x0]
    b k_segment_room + 4

// memorystatus_update_vm_pressure 开头，x14 后面还要用
.globl hk_idle_exit
hk_idle_exit:
    str x14, [sp, #-16]!
    bl refract_idle_exit
    ldr x14, [sp], #16
    ldr w8, [x19, #0xe48]
    b k_idle_exit + 4

// task_policy_update_internal 写完新策略：x9 = 新，x10 = 旧，第 19 位是 App Nap；x19 = task，其余寄存器都不能动
.globl hk_app_nap
hk_app_nap:
    stp x16, x30, [sp, #-160]!
    eor x16, x9, x10
    tbz x16, #19, 1f
    stp x0, x1, [sp, #16]
    stp x2, x3, [sp, #32]
    stp x4, x5, [sp, #48]
    stp x6, x7, [sp, #64]
    stp x8, x9, [sp, #80]
    stp x10, x11, [sp, #96]
    stp x12, x13, [sp, #112]
    stp x14, x15, [sp, #128]
    str x17, [sp, #144]
    mov x0, x19
    ubfx x1, x9, #19, #1
    bl refract_app_nap
    ldp x0, x1, [sp, #16]
    ldp x2, x3, [sp, #32]
    ldp x4, x5, [sp, #48]
    ldp x6, x7, [sp, #64]
    ldp x8, x9, [sp, #80]
    ldp x10, x11, [sp, #96]
    ldp x12, x13, [sp, #112]
    ldp x14, x15, [sp, #128]
    ldr x17, [sp, #144]
1:  ldp x16, x30, [sp], #160
    b k_app_nap + 4

// 下面四处合起来是 vm_pageout_scan 的 force_anonymous：写文件的队列堵住时，下一页改挑匿名内存。
// 堵住了：记下来，继续扫（原来扫完一轮就杀进程）
.globl hk_force_set
hk_force_set:
    adrp x9, force_anonymous
    mov w8, #1
    str w8, [x9, :lo12:force_anonymous]
    mov w8, #0
    str wzr, [sp, #0x44]
    b k_scan_next

// 后台队列里的文件页：这次跳过
.globl hk_force_background
hk_force_background:
    adrp x9, force_anonymous
    ldr w9, [x9, :lo12:force_anonymous]
    cbnz w9, 1f
    str wzr, [sp, #0x30]
    b k_force_background + 4
1:  b k_force_pick - 0x10

// 比较文件缓存下限之前：直接选匿名内存
.globl hk_force_pick
hk_force_pick:
    adrp x12, force_anonymous
    ldr w12, [x12, :lo12:force_anonymous]
    cbnz w12, 1f
    cmp w9, w10
    b k_force_pick + 4
1:  b k_want_anonymous

// 选到一页：清掉
.globl hk_force_clear
hk_force_clear:
    adrp x8, force_anonymous
    str wzr, [x8, :lo12:force_anonymous]
    mov x0, x25
    b k_force_clear + 4

// refract_print(格式, 三个参数)：Apple 的可变参数放在栈上，每个 8 字节
.globl refract_print
refract_print:
    sub sp, sp, #48
    stp x1, x2, [sp]
    str x3, [sp, #16]
    stp x29, x30, [sp, #32]
    add x29, sp, #32
    bl printf
    ldp x29, x30, [sp, #32]
    add sp, sp, #48
    ret
