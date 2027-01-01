"""16、17 的 SKS 请求 → J81 原机 15.8.8 的 SEP 认识的版本（sks_rpc.S，做法同 system/ios16/kc/sks_rpc.py）。

写文件密钥（操作 0xf）16 起只发版本 3，15.8.8 的内核最高到版本 2，不转的话新建文件时 SEP 不认识请求。
17 又多了备份重封装（0x1f）版本 2 和取设备状态（0x19）版本 1。改密码（7）的版本 2 不转：带附加标志才用，17.7.12 用户态的
直接调用都填 0。新系统已删的旧编码器从 19H422 搬来。在 tvOS 地址上运行，要排在扩容之前。
"""
from pathlib import Path

from patches.lib.kernel.step import KernelStep
from patches.system.ios16.kc import sks_rpc

FILE_WRAP, BACKUP_REWRAP = (0xfffffff0065fa6a8, 0xfffffff0065fa8d8), (0xfffffff0065fca68, 0xfffffff0065fcc18)      # 19H422


class SksRpc(KernelStep):
    tables = {}                 # 各系统填：sks_rpc.build 的地址表
    after = ("kc.boot_volumes", "kc.art_wait")
    note = "SKS 请求转成 15.8.8 SEP 认识的版本"

    def build(self, ctx, source, work):
        return sks_rpc.build(source, work, source=Path(__file__).with_suffix(".S"), **self.tables)
