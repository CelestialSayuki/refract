// firmlink 在 build_path_with_parent / cache_lookup_path 里的跳板（C 部分见 firmlinks.c，地址见 firmlinks.py）。
// 约定同 xnu/hooks.S：_hk_<名>_back 等占位 NOP 构建时写成跳回宿主的 b。
// 四处都在函数体中间：x30 已在宿主栈上，x19-x28 由 C 保存；下面注明了各处仍活着的临时寄存器。
// 快速路径只看 v_flag 一位（VFMLINKTARGET bit29 / VFMLINK bit30），普通 vnode 不进 C。

#define V_FLAG 0x54

.text
.p2align 2

// build_path_with_parent：NAME_CACHE_LOCK_SHARED 之后 vp = first_vp（原指令 mov x27, x24）。
// xnu：起点是 firmlink 目标（且没要 BUILDPATH_NO_FIRMLINK）就从源开始拼路径。w19 = flags，x8/x9 此处已死。
.globl _hk_bp_first
_hk_bp_first:
    mov x27, x24
    ldr w8, [x27, #V_FLAG]
    tbz w8, #29, 1f
    tbnz w19, #4, 1f                 // BUILDPATH_NO_FIRMLINK
    mov x0, x27
    bl refract_fmlink_source_dir
    cbz x0, 1f
    mov x27, x0
1:
.globl _hk_bp_first_back
_hk_bp_first_back:
    nop

// build_path_with_parent 往上走一层后的"跨挂载点"循环头（原指令 ldrb w8, [x27, #0x54]，x27 = tvp）。
// xnu：tvp 是 firmlink 目标就换成源并跳出循环（vp = tvp，接着拼源的名字）。x9 = mntpt_end 候选，要保住。
.globl _hk_bp_walk
_hk_bp_walk:
    ldr w8, [x27, #V_FLAG]
    tbz w8, #29, 1f
    tbnz w19, #4, 1f
    str x9, [sp, #-16]!
    mov x0, x27
    bl refract_fmlink_source_dir
    ldr x9, [sp], #16
    cbz x0, 1f
    mov x27, x0
.globl _hk_bp_walk_break
_hk_bp_walk_break:
    nop                              // 跳出：w8 = 0、x20 = x9、回外层循环
1:
    ldrb w8, [x27, #V_FLAG]
.globl _hk_bp_walk_back
_hk_bp_walk_back:
    nop

// cache_lookup_path：分量是 ".."（原指令 orr w9, w9, #ISDOTDOT，x22 = dp）。
// xnu：dp 是 firmlink 目标就先换成源，".." 走到源的父目录。x8 = ni_next、x9 = cn_flags 仍要用。
.globl _hk_clp_dotdot
_hk_clp_dotdot:
    orr w9, w9, #0x2000
    ldr w10, [x22, #V_FLAG]
    tbz w10, #29, 1f
    stp x8, x9, [sp, #-16]!
    mov x0, x22
    bl refract_fmlink_source_dir
    ldp x8, x9, [sp], #16
    cbz x0, 1f
    mov x22, x0
1:
.globl _hk_clp_dotdot_back
_hk_clp_dotdot_back:
    nop

// cache_lookup_path：名字缓存命中 vp（x25），原指令 tbz w8, #4（VISHARDLINK 置位就交给文件系统）。
// xnu：vp 带 v_fmlink 且不是目标（是源）→ 换成目标；NOFOLLOW/非目录 → 交给文件系统。w28 = cn_flags，临时寄存器都已死。
.globl _hk_clp_hit
_hk_clp_hit:
    tbnz w8, #4, 2f
    ldr w9, [x25, #V_FLAG]
    tbz w9, #30, 1f
    tbnz w9, #29, 1f
    mov x0, x25
    mov w1, w28
    bl refract_fmlink_follow
    cbz x0, 2f
    mov x25, x0
1:
.globl _hk_clp_hit_back
_hk_clp_hit_back:
    nop                              // 命中继续（ISLASTCN 判断处）
2:
.globl _hk_clp_hit_miss
_hk_clp_hit_miss:
    nop                              // vp = NULL; break
