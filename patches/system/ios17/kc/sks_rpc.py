"""21M80 的新式 SKS 请求 → 12 v0。请求结构与打包函数同 20M73（只有请求 7、0x19、0x1f 多了新版本），
所以沿用 16 的汇编和做法（system/ios16/kc/sks_rpc.py），这里只给 17 的地址；备份重封装变成版本 2。
没转的只有请求 7 的版本 2：改密码时带附加标志才用，17.7.12 用户态的直接调用都填 0。
"""
from patches.system.ios16.kc import sks_rpc

MODERN = dict(
    media_create_v1=(0xfffffff00660cffc, "ff8304d1fc6f0ca9fa670da9f85f0ea9"),
    media_unwrap_v1=(0xfffffff00660d488, "ff8304d1fc6f0ca9fa670da9f85f0ea9"),
    file_op_v1=(0xfffffff006608c50, "ff0306d1fc6f12a9fa6713a9f85f14a9"),
    file_op_v2=(0xfffffff006608e98, "ff4306d1fc6f13a9fa6714a9f85f15a9"),
    file_unwrap_v2=(0xfffffff006609994, "ff0307d1fc6f16a9fa6717a9f85f18a9"),
    file_wrap_v3=(0xfffffff00660971c, "ff4307d1fc6f17a9fa6718a9f85f19a9"),
    sks61_v1=(0xfffffff00660da1c, "ff8303d1fa6709a9f85f0aa9f6570ba9"),
    backup_rewrap_v2=(0xfffffff00660b4fc, "ff4305d1fc6f0fa9fa6710a9f85f11a9"),
    device_state_v1=(0xfffffff00660aa9c, "ff8303d1fa6709a9f85f0aa9f6570ba9"))
V0 = dict(media_create=0xfffffff00660cd8c, media_unwrap=0xfffffff00660d284, backup_rewrap=0xfffffff00660b340,
          device_state=0xfffffff00660a910)
# 19H422 的函数与 21M80 的同操作函数
ALIGN = tuple((old, new) for (old, _), new in zip(sks_rpc.ALIGN, (
    (0xfffffff006608c50, 0xfffffff006608e98), (0xfffffff006608e98, 0xfffffff00660919c),
    (0xfffffff006609994, 0xfffffff006609dac), (0xfffffff00660971c, 0xfffffff006609994),
    (0xfffffff00660da1c, 0xfffffff00660dbb8))))
OP_TABLE = 0xfffffff006ec2488       # 每项 0x50：操作号、请求大小、最高版本、打包函数


class SksRpc(sks_rpc.SksRpc):
    id = "kc.sks_rpc"

    def build(self, ctx, source, work):
        return sks_rpc.build(source, work, MODERN, V0, ALIGN, {"SKS17": None}, op_table=OP_TABLE)
