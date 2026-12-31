// vfs_fsadd 入口：nullfs.py 把首条指令换成 b hk_fsadd。NOP 占位由 nullfs.py 填。
.text
.globl hk_fsadd, hk_fsadd_orig, hk_fsadd_back, refract_vfs_fsadd_orig
hk_fsadd:
	b	refract_vfs_fsadd
refract_vfs_fsadd_orig:
hk_fsadd_orig:
	nop
hk_fsadd_back:
	nop
