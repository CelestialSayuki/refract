"""从 DFU 发启动链：开系统、进 ramdisk 共用这一份，步骤、重试和日志都一样。"""
import os
import re
import subprocess
import time

from . import generation, log
from .tools import run, wait_mode

# (images 里的名字, 日志里的名字, 传完后让 iBEC 执行的命令)
PARTS = (("ramdisk", "Ramdisk", "ramdisk"), ("DT", "DeviceTree", "devicetree"), ("TC", "TrustCache", "firmware"), ("KC", "KernelCache", None))


def in_dfu(irecovery):
    """不在 DFU 时 irecovery -q 会一直等设备，超时即视为不在。"""
    try:
        return b"MODE: DFU" in (run([irecovery, "-q"], check=False, timeout=5).stdout or b"")
    except subprocess.TimeoutExpired:
        return False


def _upload(irecovery, path, label, check=True):
    """irecovery 的输出收进管道再转成进度条：直通终端/日志管道时 KC 偶发只传到 2.4% 就断。"""
    size, tail = os.path.getsize(path), b""
    process = subprocess.Popen([irecovery, "-f", path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    while chunk := os.read(process.stdout.fileno(), 65536):
        tail = (tail + chunk)[-2000:]
        if shown := re.findall(rb"([\d.]+)%", tail):
            log.progress(label, int(size * min(float(shown[-1]), 100) / 100), size)
    if process.wait() and check:
        log.die(f"{label}失败({process.returncode})\n{tail.decode(errors='replace')}")


def _send(ctx, images, goal, picture, same_device):
    irecovery, gaster = ctx.tool("irecovery"), ctx.tool("gaster")
    parts = [p for p in PARTS if p[0] in images]
    total = len(parts) + 4
    log.step(1, total, "准备 DFU（gaster pwn/reset）")
    if b"PWND" not in (run([irecovery, "-q"], check=False, timeout=10).stdout or b""):
        run([gaster, "pwn"], capture=False)
    run([gaster, "reset"], capture=False, check=False)
    wait_mode(irecovery, "DFU", 10)
    log.step(2, total, "发送 iBSS")
    _upload(irecovery, images["iBSS"], "发送 iBSS")
    time.sleep(1)
    wait_mode(irecovery, "DFU", 10)
    log.step(3, total, "发送 iBEC")
    _upload(irecovery, images["iBEC"], "发送 iBEC")
    # iBEC 初始化完 USB 前就往里传偶尔会让它复位回 DFU：等到它以 Recovery 模式应答再发
    wait_mode(irecovery, "Recovery", 20)
    changed = generation.ensure(ctx, irecovery)
    if same_device and changed:
        log.die("这台设备刷过机（NVRAM 里的标记已换新），启动包是按旧 ticket 签的：先进 ramdisk 重新 extract-im4m、安装")
    if same_device and getattr(ctx, "generation_switched", False):
        log.die("设备代次已切换（连的是另一台同型号设备？），启动包与系统记录属于原来那一代：确认设备后重新运行")
    if images.get("logo") and os.path.exists(images["logo"]):
        # setpicture 的地址、大小缺省即刚上传的这张。0x1 刷新屏幕，0x4 按 restore 图处理：
        # 只有带 0x4 时 iBoot 才按设备颜色策略反色（白色机器白底黑苹果），bgcolor 管不到不透明的 logo 图。
        log.log("显示开机 logo")
        _upload(irecovery, images["logo"], "发送 logo", check=False)
        run([irecovery, "-c", f"setpicture {picture}"], check=False)
    for n, (key, label, command) in enumerate(parts, 4):
        log.step(n, total, f"发送 {label}")
        _upload(irecovery, images[key], f"发送 {label}")
        if command:
            run([irecovery, "-c", command])
            wait_mode(irecovery, "Recovery", 10)
    log.step(total, total, f"启动 {goal}（bootx）")
    run([irecovery, "-c", "bootx"])


def launch(ctx, images, goal, came_up, picture="0x1", same_device=False):
    """images：各组件的文件，没有的不发。came_up(last)：等设备起来，回到 DFU 返回 False（重发，最多三次）。
    same_device：启动包是按本机 ticket 签的，认出设备刷过机或换了一台就停下。"""
    irecovery = ctx.tool("irecovery")
    for last in (False, False, True):
        try:
            _send(ctx, images, goal, picture, same_device)
        except generation.IBootLost as e:           # iBoot panic：设备自己回 DFU，从 pwn 开始重发
            if last or not wait_mode(irecovery, "DFU", 30):
                log.die(f"{e}，设备没回到 DFU")
            log.log(f"{e}（多为 iBoot panic），设备已回 DFU，从头重发启动链…")
            continue
        log.log("启动链已发完，等设备起来（掉回 DFU 会自动重发）…")
        if came_up(last):
            return
        log.log("设备回到 DFU（iBoot panic 或启动链未生效）" + ("" if last else "，重发启动链…"))
    log.die("启动链连发 3 次设备都回到 DFU，启动失败")
