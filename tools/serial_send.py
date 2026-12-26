"""往设备串口控制台发一行命令（配合 capture_serial.py 录的日志看输出）。

用法：python3 tools/serial_send.py '<命令>' [日志文件 [等待秒数]]
给了日志文件就等输出：从发送前的位置读到出现结束标记或超时，打印新增内容。
"""
import glob
import os
import sys
import time
import uuid

def find_port():
    """REFRACT_SERIAL，或插着的第一根 USB 串口线。"""
    found = [p for pat in ("/dev/cu.usbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/cu.wchusbserial*", "/dev/ttyUSB*")
             for p in sorted(glob.glob(pat))]
    return os.environ.get("REFRACT_SERIAL") or (found[0] if found else "")


def main():
    cmd = sys.argv[1]
    log = sys.argv[2] if len(sys.argv) > 2 else None
    wait = float(sys.argv[3]) if len(sys.argv) > 3 else 30
    mark = f"__done_{uuid.uuid4().hex[:8]}__"
    start = os.path.getsize(log) if log else 0
    port = find_port()
    if not port:
        sys.exit("没有找到 USB 串口线（可用 REFRACT_SERIAL 指定）")
    fd = os.open(port, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)   # 读端由 capture_serial 占着，这里只写
    try:
        line = f"{cmd}; echo {mark}\r" if log else f"{cmd}\r"
        for i in range(0, len(line), 32):                            # 慢点发，免得设备端 FIFO 溢出丢字符
            os.write(fd, line[i:i + 32].encode())
            time.sleep(0.02)
    finally:
        os.close(fd)
    if not log:
        return
    deadline = time.time() + wait
    while time.time() < deadline:
        with open(log, "rb") as f:
            f.seek(start)
            out = f.read().decode(errors="replace")
        # 回显里也有标记（在 echo 命令里），等它作为单独一行出现
        if f"\n{mark}" in out.replace("\r", ""):
            break
        time.sleep(0.5)
    sys.stdout.write(out.replace("\r", ""))


if __name__ == "__main__":
    main()
