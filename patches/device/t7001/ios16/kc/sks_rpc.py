"""16 的 SKS 请求地址，做法见 device/t7001/kc/sks_rpc.py。"""
from patches.device.t7001.kc import sks_rpc
from patches.system.ios16.kc.sks_rpc import MODERN


class SksRpc(sks_rpc.SksRpc):
    id = "kc.sks_rpc"
    tables = dict(modern={"file_wrap_v3": MODERN["file_wrap_v3"]}, stock_v0={}, moved=dict(file_wrap=sks_rpc.FILE_WRAP))
