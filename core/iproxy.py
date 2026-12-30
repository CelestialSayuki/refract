"""把本机 TCP 端口经 usbmuxd 转到设备端口：python3 core/iproxy.py <本机端口>:<设备端口>。

不用 SSHRD 自带的 iproxy：发送缓冲满、一次只发出去一部分时，它把这一块剩下的丢了。J72 上实测每传几百 MB 少几十 KB，
SSH 校验对不上就断开（屏幕上的 socketIsClosed … errno 54）；这里 sendall 发完才读下一块，同样传 5 GB 一个字节不少。
"""
import plistlib
import socket
import struct
import sys
import threading

USBMUXD = "/var/run/usbmuxd"
CHUNK = 1 << 18


def receive(mux, size):
    data = b""
    while len(data) < size:
        part = mux.recv(size - len(data))
        if not part:
            raise ConnectionError("usbmuxd 断开")
        data += part
    return data


def ask(mux, **message):
    body = plistlib.dumps({"ClientVersionString": "refract", "ProgName": "refract", "kLibUSBMuxVersion": 3, **message})
    mux.sendall(struct.pack("<4I", 16 + len(body), 1, 8, 1) + body)
    size, *_ = struct.unpack("<4I", receive(mux, 16))
    return plistlib.loads(receive(mux, size - 16))


def connect(port):
    """连到 USB 上第一台设备的 port。"""
    with socket.socket(socket.AF_UNIX) as mux:
        mux.connect(USBMUXD)
        devices = ask(mux, MessageType="ListDevices")["DeviceList"]
    device = next((d["DeviceID"] for d in devices if d["Properties"].get("ConnectionType", "USB") == "USB"), None)
    if device is None:
        raise ConnectionError("USB 上没有设备")
    mux = socket.socket(socket.AF_UNIX)
    try:
        mux.connect(USBMUXD)
        result = ask(mux, MessageType="Connect", DeviceID=device, PortNumber=socket.htons(port))["Number"]
        if result:
            raise ConnectionError(f"设备端口 {port} 连不上（{result}）")
    except BaseException:
        mux.close()
        raise
    return mux


def pump(source, target):
    try:
        while data := source.recv(CHUNK):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:                         # 一边断了，另一边也断
        for side in (source, target):
            try:
                side.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def serve(client, port):
    with client:
        try:
            device = connect(port)
        except OSError as error:
            print(error, file=sys.stderr)
            return
        with device:
            back = threading.Thread(target=pump, args=(device, client), daemon=True)
            back.start()
            pump(client, device)
            back.join()


def main(spec):
    local, remote = map(int, spec.split(":"))
    with socket.create_server(("127.0.0.1", local)) as server:
        while True:
            threading.Thread(target=serve, args=(server.accept()[0], remote), daemon=True).start()


if __name__ == "__main__":
    main(sys.argv[1])
