"""refract.py serial：看设备串口，或往串口控制台发命令。

  refract.py serial                      一直显示，同时存到 state/serial/；Ctrl-C 退出
  refract.py serial send 'uname -a'      发一条命令，等它跑完，打印输出

网页界面（或另一个 refract.py serial）已经在读串口时不去抢，改成跟着它的记录看。
自动找插着的 USB 串口线；有多根时用环境变量 REFRACT_SERIAL 指定。
"""
import argparse
import glob
import os
import select
import subprocess
import sys
import termios
import time
import uuid

from . import log

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(REPO, "state", "serial")
# USB 转串口芯片（FTDI、CP210x、CH340）在 macOS 和 Linux 上的设备名
PATTERNS = ("/dev/cu.usbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/cu.wchusbserial*", "/dev/ttyUSB*")


def ports():
    """现在插着的串口；设了 REFRACT_SERIAL 就只认它。"""
    fixed = os.environ.get("REFRACT_SERIAL")
    return [fixed] if fixed else sorted(path for pattern in PATTERNS for path in glob.glob(pattern))


def open_port(port):
    """打开并设成 115200 8N1、原始模式；打不开返回 None。"""
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = attrs[1] = attrs[3] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except (OSError, termios.error):
        os.close(fd)
        return None
    return fd


def log_path(kind):
    os.makedirs(LOG_DIR, exist_ok=True)
    return os.path.join(LOG_DIR, time.strftime("serial-%Y%m%d-%H%M%S") + f"-{kind}.log")


def _recording(port):
    """别的进程正在读这个串口时，返回最新的记录文件。两个进程同时读，每边都只收到一部分。"""
    try:
        busy = subprocess.run(["lsof", "-t", port], capture_output=True, text=True).stdout.split()
    except OSError:
        return None
    if not set(busy) - {str(os.getpid())}:
        return None
    logs = glob.glob(os.path.join(LOG_DIR, "serial-*.log"))
    if not logs:
        log.die(f"{port} 被别的程序占着（进程 {'、'.join(busy)}），它的记录不在 state/serial/ 里")
    return max(logs, key=os.path.getmtime)


def _chunks(fd):
    """串口收到的数据；0.2 秒没有就给空的。"""
    while True:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                yield os.read(fd, 4096)
                continue
            except BlockingIOError:                      # 刚接上时常见：说有数据，其实还没有
                pass
        yield b""


def _tail(path, start):
    """别人正在写的记录里新增的数据；对方换了新文件（每次开机换一个）就跟过去。"""
    while True:
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read()
        start += len(data)
        yield data
        if not data:
            newest = max(glob.glob(os.path.join(LOG_DIR, "serial-*.log")), key=os.path.getmtime)
            if newest != path:
                path, start = newest, 0
            time.sleep(0.2)


def _show(data):
    sys.stdout.buffer.write(data.replace(b"\0", b"").replace(b"\r", b""))
    sys.stdout.buffer.flush()


def follow():
    said = False
    while True:
        port = next(iter(ports()), None)
        shared = port and os.path.exists(port) and _recording(port)
        if shared:
            log.log(f"{port} 已经有程序在读，跟着它的记录看：{os.path.relpath(shared, REPO)}")
            for data in _tail(shared, os.path.getsize(shared)):
                _show(data)
        fd = open_port(port) if port else None
        if fd is None:
            if not said:
                log.log("没有能打开的 USB 串口线，插上后自动开始")
                said = True
            time.sleep(1)
            continue
        path, said = log_path("cli"), False
        log.log(f"串口 {port}，记录：{os.path.relpath(path, REPO)}")
        try:
            with open(path, "wb", buffering=0) as raw:
                for data in _chunks(fd):
                    raw.write(data)
                    _show(data)
                    if not data and not os.path.exists(port):         # 有的驱动拔线后只回空数据，不报错
                        break
        except OSError:
            pass
        finally:
            os.close(fd)
        log.warn("串口断开，等它重新接上…")


def send(command, wait):
    port = next(iter(ports()), None)
    shared = port and os.path.exists(port) and _recording(port)
    fd = open_port(port) if port else None
    if fd is None:
        log.die("没有能打开的 USB 串口线（有多根时用 REFRACT_SERIAL 指定）")
    source = _tail(shared, os.path.getsize(shared)) if shared else _chunks(fd)
    mark = f"__done_{uuid.uuid4().hex[:8]}__"
    line = f"{command}; echo {mark}\r".encode()
    try:
        for i in range(0, len(line), 32):                # 慢点发，免得设备端缓冲溢出丢字符
            os.write(fd, line[i:i + 32])
            time.sleep(0.02)
        out, deadline = b"", time.time() + wait
        while time.time() < deadline:
            out += next(source).replace(b"\r", b"")
            if b"\n" + mark.encode() in out:             # 回显里也有标记，等它单独成行
                _show(out[:out.index(b"\n" + mark.encode()) + 1])
                return 0
    finally:
        os.close(fd)
    _show(out)
    log.warn(f"{wait:g} 秒内没等到命令结束")
    return 1


def main(argv):
    p = argparse.ArgumentParser(prog="refract.py serial", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", nargs="?", choices=("send",))
    p.add_argument("command", nargs="?")
    p.add_argument("--wait", type=float, default=30, metavar="秒", help="send：最多等多久，默认 30")
    args = p.parse_args(argv)
    if args.action:
        if not args.command:
            p.error("send 后面要写命令")
        return send(args.command, args.wait)
    try:
        follow()
    except KeyboardInterrupt:
        return 0
