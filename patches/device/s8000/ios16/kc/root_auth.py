"""跳过根卷认证：系统是逐文件装的，卷没有封签。iPad 的内核会查，tvOS 的（A8 用的那份）不查。"""
from patches.lib.kernel.step import KernelStep


class RootAuth(KernelStep):
    id = "kc.root_auth"
    note = "跳过根卷认证（系统卷不封签）"

    def edit(self, ctx, ed):
        ed.write(0xfffffff00757431c, 0x97f73c26, 0xd2800000)        # bl 认证 → mov x0, #0
