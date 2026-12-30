"""20M73 APFS / SKS inline controls for N56's 12 SEP media keys (15 sep_data 的 16 版)。

APFS 在新建/分发媒体密钥记录前调 0xfffffff006bbeef4(0, 0) 决定走新式（class-M tag 7/8/0xc）还是旧式（tag 1/2，
回调 +0x28）；12 SEP 只认旧式。15 的六处改法照搬，地址按 20M73 重新定位：
  - 三处调用改成 mov w0,#1（建记录 tag 1、分发走 +0x28、包装记录 tag 2）；
  - 20M73 新增：x5 置位时再调一次把包装记录 tag 改成 0xc/0xd，cbz w20 改成无条件跳过；
  - class-M 迁移函数入口直接返回 0。20M73 把 15 调用方的查卷/加锁/解锁/释放并进了该函数，入口返回时尚未拿锁；
  - SKS 取 volume cookie（SKS61）跳过，保留 +0x1b0 锁、+0x1a8 列表查找与错误处理。
15 的 locker 能力查询（SCRD selector 7）在 20M73 的 AppleSEPCredentialManager 里没有对应实现，不改。
在 tvOS 地址上运行（kc_expand 之前）。build(input_path, output_dir) -> report["output_kernel"]。
"""
from patches.lib.epitaxy import isa
from patches.lib.kernel.step import KernelStep


MOV_W0_1 = 0x52800020
CONTROLS = (
    (0xfffffff006b3ba60, "250d0294", MOV_W0_1),                 # 新建媒体密钥记录：tag 1
    (0xfffffff006b3bb40, "ed0c0294", MOV_W0_1),                 # 分发走旧回调
    (0xfffffff006b3d1b4, "50070294", MOV_W0_1),                 # 包装记录：tag 2
    (0xfffffff006b3d1c8, "f4000034", isa.b(0xfffffff006b3d1c8, 0xfffffff006b3d1e4)),
    (0xfffffff006b5121c, "ff8302d1", 0x52800000),               # class M 迁移：直接返回 0
    (0xfffffff006b51220, "fc6f04a9", isa.RET),
    (0xfffffff0066887e4, "a0080054", isa.b(0xfffffff0066887e4, 0xfffffff0066888f8)),    # 不取 volume cookie
    (0xfffffff0066972c0, "28008052", 0x52800008),                  # 加载临时解锁凭据：版本 1 → 0，升级时靠它保持解锁
)


class SksData(KernelStep):
    id = "kc.sks_data"
    requires = ("kc.base", "kc.legacy_sep")
    controls = CONTROLS
    note = "APFS 媒体密钥走旧式记录"

    def edit(self, ctx, ed):
        for address, before, after in self.controls:
            ed.write(address, bytes.fromhex(before), after)
