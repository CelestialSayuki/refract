// compressor_needs_to_swap 判定“该换出”之后的入口（iOS 14.8），逻辑同 macos12/kc/swap_first.S，说明见 swap_first.py。
// 此处 x21 = 压缩器计数器的页基址（被调用者保存，函数后面还要用）；x8-x11 随后都会被重写。
.globl hk_swap_first
.p2align 2
hk_swap_first:
    ldr  w9, [x21, #IN_CORE_PAGES]      // 内存里的已压缩页数
    ldr  w10, [x21, #PAGES_LIMIT]       // 告警线
    cmp  w9, w10
    b.hi 1f
    ldr  w9, [x21, #SEGMENTS]           // 段总数
    ldr  w10, [x21, #SWAPPED]           // 已换出
    ldr  w11, [x21, #SWAPPED_SPARSE]    // 已换出（稀疏）
    sub  w9, w9, w10
    sub  w9, w9, w11
    ldr  w10, [x21, #SEGMENTS_LIMIT]    // 告警线
    cmp  w9, w10
    b.hi 1f
    adrp x8, kernel_swap_page
    ldr  w9, [x8, #FILES]               // 现有交换文件数
    ldr  w10, [x8, #FILES_MAX]          // 上限
    cmp  w9, w10
    b.lo 2f                             // 还能再建：换出
    ldr  w9, [x8, #SLOTS]               // 交换文件里的段槽总数
    ldr  w10, [x8, #SLOTS_USED]         // 已用
    sub  w9, w9, w10
    cmp  w9, #64                        // 剩 16 MB 以上：换出
    b.gt 2f
1:  adrp x8, kernel_flag_page           // 顶替的原指令；交换用尽或压缩器满：原路径，叫醒 jetsam
    b    kernel_kill
2:  b    kernel_should_swap
