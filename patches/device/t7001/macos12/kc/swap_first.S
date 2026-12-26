// vm_compressor 的 compressor_needs_to_swap 判定“该换出”之后的入口，说明见 kc/swap_first.py。
// 此处 x21 = 0xfffffff0077ff000（函数里用来取压缩器计数器的页基址，被调用者保存）；x8-x11 随后都会被重写。
.globl hk_swap_first
.p2align 2
hk_swap_first:
    ldr  w9, [x21, #0x4b8]          // 内存里的已压缩页数
    ldr  w10, [x21, #0x4bc]         // 告警线
    cmp  w9, w10
    b.hi 1f
    ldr  w9, [x21, #0x4c0]          // 段总数
    ldr  w10, [x21, #0x4c4]         // 已换出
    ldr  w11, [x21, #0x228]         // 已换出（稀疏）
    sub  w9, w9, w10
    sub  w9, w9, w11
    ldr  w10, [x21, #0x4c8]         // 告警线
    cmp  w9, w10
    b.hi 1f
    ldr  w9, [x21, #0x16c]          // 现有交换文件数
    ldr  w10, [x21, #0x168]         // 上限
    cmp  w9, w10
    b.lo 2f                         // 还能再建：换出
    ldr  w9, [x21, #0x194]          // 交换文件里的段槽总数
    ldr  w10, [x21, #0x19c]         // 已用
    sub  w9, w9, w10
    cmp  w9, #64                    // 剩 16 MB 以上：换出
    b.gt 2f
1:  adrp x8, kernel_flag_page       // 顶替的原指令；交换用尽或压缩器满：原路径，叫醒 jetsam
    b    kernel_kill
2:  b    kernel_should_swap
