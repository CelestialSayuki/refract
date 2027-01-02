#!/usr/bin/env python3
"""Refract 本地网页界面的入口；服务端与页面都在 web/。

    python3 gui.py                           # http://127.0.0.1:8756
    python3 gui.py --port 9000               # 换端口。Linux 上写盘的阶段会在页面上要管理员密码
    python3 gui.py --device n56              # 固定操作这台设备，不随连接的设备切换
    python3 gui.py --demo --port 9000        # 演示数据：不碰设备、串口和本机记录，改界面时用
"""
import os
import sys

sys.dont_write_bytecode = True                  # 仓库里不留 __pycache__（子进程同样）
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

import refract_deps

refract_deps.prepend_sys_path()

from core.host import default_sdkroot
default_sdkroot()

from web.server import main

if __name__ == "__main__":
    main()
