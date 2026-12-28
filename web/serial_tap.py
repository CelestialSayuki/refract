"""串口：界面开着就一直读，逐行混进控制台（行首是 SOH 包住的时间，页面据此显示时间戳）。

插着 USB 串口线就自动接上，没有就什么也不说。原始字节存 state/serial/：连上开一个文件，每次开机再换一个，
开机前的输出留在上一个文件里。
"""
import os
import select
import threading
import time

from core.serial_console import log_path, open_port, ports
from web.paths import REPO
from web.runner import RUNNER


def boots_device(args):
    """boot / all / slots boot：会让设备开机。"""
    stage = args[2:]
    return stage[:1] in (["boot"], ["all"]) or (stage[:1] == ["slots"] and "boot" in stage)


class SerialTap:
    def __init__(self):
        self.new_file = False

    def start(self):
        RUNNER.before_start = self.before_start
        threading.Thread(target=self._loop, daemon=True).start()

    def before_start(self, args):
        if boots_device(args):
            self.new_file = True

    def _loop(self):
        """每 2 秒看一次有没有能打开的串口。"""
        while True:
            for port in ports():
                fd = open_port(port)
                if fd is not None:
                    self._follow(port, fd)
                    break
            time.sleep(2)

    def _follow(self, port, fd):
        RUNNER.put(f"[*] 串口：{port}\n")
        try:
            self._read(port, fd)
        except OSError as exc:
            RUNNER.put(f"[!] 串口断开：{exc}\n")
        finally:
            os.close(fd)

    @staticmethod
    def _raw_file(kind):
        try:
            path = log_path(kind)
            raw = open(path, "wb", buffering=0)
        except OSError as exc:
            RUNNER.put(f"[!] 串口原始记录写不了：{exc}\n")
            return open(os.devnull, "wb")
        RUNNER.put(f"[*] 串口记录（{kind}）：{os.path.relpath(path, REPO)}\n")
        return raw

    def _read(self, port, fd):
        self.new_file = False
        raw = self._raw_file("connect")
        buf, last = b"", time.time()
        try:
            while True:
                if self.new_file:
                    self.new_file = False
                    raw.close()
                    raw = self._raw_file("boot")
                ready, _, _ = select.select([fd], [], [], 0.2)
                now = time.time()
                if ready:
                    try:
                        chunk = os.read(fd, 4096)
                    except BlockingIOError:
                        chunk = b""
                    if chunk:
                        raw.write(chunk)
                        buf += chunk
                        last = now
                    elif not os.path.exists(port):      # 有的驱动拔线后只回空数据，不报错
                        raise OSError("设备已拔出")
                *lines, buf = buf.split(b"\n")
                if buf and now - last > 1:      # 1 秒没下文的半行（常见于卡死前最后一行）也送出
                    lines.append(buf)
                    buf = b""
                for line in lines:
                    text = line.replace(b"\x00", b"").replace(b"\r", b"").decode("utf-8", "replace")
                    if text.strip():
                        RUNNER.put(f"\x01{now:.3f}\x01{text}\n")
        finally:
            raw.close()
