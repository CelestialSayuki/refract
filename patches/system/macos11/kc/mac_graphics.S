// 回到宿主原函数：重放入口被替换的那条指令（WORD_x，都不是 PC 相对），再跳到第二条（back_x 由构建脚本给地址）。
.text
.p2align 2
.macro ORIG name, word
.globl orig_\name
orig_\name:
    .inst \word
    b back_\name
.endm
ORIG surf_create, WORD_surf_create
ORIG surf_method, WORD_surf_method
ORIG swap, WORD_swap
ORIG set_mode, WORD_set_mode
ORIG newuc, WORD_newuc
ORIG dev, WORD_dev
ORIG shared, WORD_shared
