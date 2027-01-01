"""没有用例。core.slots 等模块导入时就绑定设备，分区类用例按 N56 写；本文件按名字排最先导入，把整套测试固定在 N56。"""
import os

os.environ["REFRACT_DEVICE"] = "n56"
