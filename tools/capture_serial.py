"""只读采集 115200 8N1 串口。用 - 直接显示，不生成日志文件。"""
import argparse
from contextlib import nullcontext
import os
from pathlib import Path
import re
import select
import sys
import termios


def detect_port():
    patterns = ("cu.usbserial*", "cu.wchusbserial*", "cu.SLAB_USBtoUART*", "ttyUSB*")
    ports = sorted({str(p) for pattern in patterns for p in Path("/dev").glob(pattern)})
    if not ports:
        raise ValueError("没有找到 USB 串口，请连接串口适配器或用 --port 指定端口")
    if len(ports) != 1:
        raise ValueError("发现多个串口，请用 --port 指定其中一个 " + ", ".join(ports))
    return ports[0]


class EarlyBoot:
    """按一次内核启动关联 BSD 根卷和 launchd 输出，避免回到原系统后误报。"""

    # D21 20H392 的 launchd 和 keybagd 也可主动重启到 Recovery，不一定有 panic。
    FAILURES = (b"panic(cpu ", b"Boot task failed:", b"boot task failure:",
                b"FATAL KEYBAG ERROR:", b"REBOOTING INTO RECOVERY MODE.",
                b"MKB_INIT: Can't load the keybag.")

    def __init__(self, expected):
        self.expected = expected.encode("ascii")
        self.pending = b""
        self.root = None
        self.requested = None
        self.failed = False
        self.status = 2  # 尚未看到足够的输出

    def feed(self, data):
        lines = re.split(rb"[\r\n]", self.pending + data)
        self.pending = lines.pop()[-4096:]
        for line in lines:
            if b"Darwin Kernel Version " in line:
                self.root = None
                self.requested = None
                self.failed = False
            # panic 摘要中的启动参数可能晚于 panic 行。rd 只能关联失败，不能证明已挂载。
            if b"Boot args:" in line:
                args = line.split(b"Boot args:", 1)[1].split()
                roots = [arg[3:] for arg in args if arg.startswith(b"rd=")]
                self.requested = roots[0] if len(roots) == 1 else None
            if b"Still waiting for root device" in line:
                print("[early boot] 内核仍在等待根设备", file=sys.stderr)
            match = re.search(rb"BSD root: (?:/dev/)?([^,\s]+)", line)
            if match and not self.failed:
                self.root = match[1]
                print(f"[early boot] BSD root = {self.root.decode(errors='replace')}", file=sys.stderr)
            if any(marker in line for marker in self.FAILURES):
                self.failed = True
                print("[early boot] " + line.decode(errors="replace"), file=sys.stderr)
            if self.failed:
                if (self.root or self.requested) == self.expected and self.status == 2:
                    self.status = 1
                    stage = "已看到 BSD root" if self.root else "尚未看到 BSD root"
                    print(f"[early boot] {self.expected.decode()} 启动失败，{stage}", file=sys.stderr)
            elif b"Early boot complete. Continuing system boot." in line:
                if self.root == self.expected:
                    self.status = 0
                    print(f"[early boot] {self.expected.decode()} 已通过", file=sys.stderr)
                else:
                    print("[early boot] 未确认目标根卷，忽略本次完成消息", file=sys.stderr)


def capture(port, log, monitor=None):
    fd = os.open(port, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        original = termios.tcgetattr(fd)
        attrs = original[:]
        attrs[:6] = [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0,
                     termios.B115200, termios.B115200]
        attrs[6] = original[6][:]
        attrs[6][termios.VMIN], attrs[6][termios.VTIME] = 1, 0
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        try:
            # 打开端口后才创建文件。已有日志追加写入，保留之前的启动记录。
            output = nullcontext(sys.stdout.buffer) if log == "-" else open(log, "ab")
            with output as out:
                print(f"正在读取 {port} (115200 8N1)，按 Ctrl+C 停止", file=sys.stderr, flush=True)
                while True:
                    select.select([fd], [], [])
                    try:
                        chunk = os.read(fd, 4096)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        raise OSError("串口已断开")
                    if monitor:
                        monitor.feed(chunk)
                    out.write(chunk)
                    out.flush()
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, original)
            except termios.error:
                pass  # 拔线后端口不可用
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="串口设备路径，默认选择唯一的 USB 串口")
    parser.add_argument("log", nargs="?", help="追加日志路径，- 表示标准输出，检查 early boot 默认不写文件")
    parser.add_argument("--early-boot", metavar="ROOT", help="核对 BSD 根卷和 launchd 完成消息，例如 disk1s8")
    args = parser.parse_args()
    if args.early_boot is not None and not re.fullmatch(r"disk[0-9]+(?:s[0-9]+)*", args.early_boot):
        parser.error("--early-boot 需要 BSD 卷名")
    monitor = EarlyBoot(args.early_boot) if args.early_boot else None
    try:
        capture(args.port or detect_port(), args.log or ("-" if monitor else "vibration-serial.log"), monitor)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, termios.error) as exc:
        if not monitor:
            parser.exit(1, f"串口采集失败，{exc}\n")
        print(f"串口采集结束，{exc}", file=sys.stderr)
    if monitor:
        monitor.feed(b"\n")
        if monitor.status == 2:
            print("[early boot] 没有足够的日志确认目标完成启动", file=sys.stderr)
        return monitor.status
    return 0


if __name__ == "__main__":
    sys.exit(main())
