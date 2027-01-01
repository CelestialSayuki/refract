"""17 的 SKS 请求地址，做法见 device/t7001/kc/sks_rpc.py。"""
from patches.device.t7001.kc import sks_rpc
from patches.device.t7001.kc.sks_rpc import BACKUP_REWRAP, FILE_WRAP
from patches.system.ios17.kc.sks_rpc import MODERN, OP_TABLE, V0


class SksRpc(sks_rpc.SksRpc):
    id = "kc.sks_rpc"
    tables = dict(modern={name: MODERN[name] for name in ("file_wrap_v3", "backup_rewrap_v2", "device_state_v1")},
                  stock_v0={"device_state": V0["device_state"]},
                  moved=dict(file_wrap=FILE_WRAP, backup_rewrap=BACKUP_REWRAP),
                  # 19H422 的函数与 21M80 的同操作函数
                  align=((FILE_WRAP, (0xfffffff00660971c, 0xfffffff006609994)), (BACKUP_REWRAP, (0xfffffff00660b4fc, 0xfffffff00660b6ec))),
                  defines={"SKS17": None}, op_table=OP_TABLE)
