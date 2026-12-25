"""操作设备期间不让 Mac 睡眠：睡眠会断开 USB，ramdisk 会话、写盘和启动链都会中断。

用系统自带的 caffeinate，-w 跟着本进程：正常退出、出错、Ctrl-C、kill -9 之后它都会自己结束。
没有 caffeinate 的宿主（Linux）直接跳过。合上盖子仍会睡眠，caffeinate 管不了。
"""
import os
import shutil
import subprocess
import sys

from . import log

_proc = None


def start():
    """重复调用只起一个。起不来只警告，不影响操作。"""
    global _proc
    if sys.platform != "darwin" or (_proc and _proc.poll() is None):
        return
    tool = shutil.which("caffeinate") or "/usr/bin/caffeinate"
    try:
        # -i 不因空闲睡眠，-m 磁盘不休眠，-s 接电源时系统不睡眠；屏幕照常可以熄。
        # 放到自己的会话里：Ctrl-C 之后还要卸载、收尾，那时仍不能睡
        _proc = subprocess.Popen([tool, "-ims", "-w", str(os.getpid())], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        log.warn(f"没能阻止 Mac 睡眠（{exc}），操作设备期间请不要让它睡眠")
