// apfs handle_mount 在 nx_volume_group_update 成功后的跳板（C 部分见 apfs_volume_group_data.c）。
// 原指令 cbz w0, <返回> 改成 cbz w0, _hk_vg_data：只有成功才进来，失败仍走原来的报错分支。
// 此处 x20 = fs，x23 = 0（返回值），x30 已在栈上；返回段只用 x23、x29 和栈，C 不动 x19-x28。
.globl _hk_vg_data
_hk_vg_data:
    mov x0, x20
    bl refract_vg_data
.globl _hk_vg_data_back
_hk_vg_data_back:
    nop
