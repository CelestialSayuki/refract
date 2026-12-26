import glob, os, sys, termios, select, time
LOG_FILE = sys.argv[1] if len(sys.argv) > 1 else 'vibration-serial.log'

out_f = open(LOG_FILE, "ab")   # 追加：重启采集不覆盖已有日志


def find_port():
    """REFRACT_SERIAL，或插着的第一根 USB 串口线。"""
    found = [p for pat in ("/dev/cu.usbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/cu.wchusbserial*", "/dev/ttyUSB*")
             for p in sorted(glob.glob(pat))]
    return os.environ.get("REFRACT_SERIAL") or (found[0] if found else "")


def open_port():
    fd = os.open(find_port(), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[4] = termios.B115200; attrs[5] = termios.B115200
    attrs[0] = 0; attrs[1] = 0; attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL; attrs[3] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return fd


fd = None
try:
    while True:
        if fd is None:          # 适配器掉线（USB 重新枚举）后自动重连，续写同一个文件
            try:
                fd = open_port()
            except OSError:
                time.sleep(0.2)
                continue
        try:
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                chunk = os.read(fd, 4096)
                if chunk:
                    out_f.write(chunk); out_f.flush()
        except BlockingIOError:
            continue  # select 报可读但内核尚无数据（串口刚枚举时常见）
        except (OSError, ValueError):
            try: os.close(fd)
            except OSError: pass
            fd = None
except KeyboardInterrupt: pass
finally:
    if fd is not None: os.close(fd)
    out_f.close()
