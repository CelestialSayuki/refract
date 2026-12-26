#!/usr/bin/env python3
"""J72 手动上机面板：只有三个按钮（gaster / 读 DFU 状态 / 发送启动链），串口一直开着。
用法：python3 tools/dfu_panel.py   然后浏览器开 http://127.0.0.1:8765
每个按钮只做一件事；动手前先看一眼设备状态，不满足条件就拒绝并说明原因，不会替你猜。"""
import glob, json, os, subprocess, sys, threading, time, termios, select
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parents[1]
GASTER = ROOT / "tools/SSHRD_Script/Darwin/gaster"
IRECOVERY = ROOT / "tools/SSHRD_Script/Darwin/irecovery"
SERIAL_DIR = ROOT / "state/serial"
PORT = 8765
GASTER_TIMEOUT = 90
BOOT_TIMEOUT = 300
DEFAULT_BOOTARGS = "rd=disk0s1s1 serial=3"
DEVICE = "j72"


def find_port():
    """REFRACT_SERIAL，或插着的第一根 USB 串口线。"""
    found = [p for pat in ("/dev/cu.usbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/cu.wchusbserial*", "/dev/ttyUSB*")
             for p in sorted(glob.glob(pat))]
    return os.environ.get("REFRACT_SERIAL") or (found[0] if found else "")


# ---------------- 串口：一直开着，掉线自动重连，边收边写文件 ----------------
class Serial:
    def __init__(self):
        self.lock = threading.Lock()
        self.buf = bytearray()
        self.base = 0                       # buf[0] 对应的全局偏移
        self.path = None
        self.fh = None
        self.connected = False
        self.reopen = False                 # 发送 iBSS 时置位：重新打开串口（设备 panic 重启后串口会静默，重开才恢复）
        self.new_file("启动")
        threading.Thread(target=self.run, daemon=True).start()

    def new_file(self, why):
        SERIAL_DIR.mkdir(parents=True, exist_ok=True)
        with self.lock:
            if self.fh:
                self.fh.close()
            self.path = SERIAL_DIR / time.strftime("panel-%Y%m%d-%H%M%S.log")
            self.fh = open(self.path, "ab")
            self.reopen = "iBSS" in why
            mark = f"\n===== 新文件（{why}）{self.path.name} =====\n".encode()
            self.buf += mark
            self.fh.write(mark); self.fh.flush()

    def feed(self, chunk):
        with self.lock:
            self.buf += chunk
            if len(self.buf) > 6 << 20:                 # 内存里只留最近 6MB，文件里是完整的
                cut = len(self.buf) - (4 << 20)
                del self.buf[:cut]; self.base += cut
            self.fh.write(chunk); self.fh.flush()

    def read(self, since):
        with self.lock:
            if since < self.base:
                since = self.base
            data = bytes(self.buf[since - self.base:])
            return since + len(data), data

    def run(self):
        fd = None
        while True:
            if self.reopen and fd is not None:
                self.reopen = False
                try: os.close(fd)
                except OSError: pass
                fd = None
                self.connected = False
            if fd is None:
                try:
                    fd = os.open(find_port(), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                    a = termios.tcgetattr(fd)
                    a[4] = a[5] = termios.B115200
                    a[0] = 0; a[1] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL; a[3] = 0
                    termios.tcsetattr(fd, termios.TCSANOW, a)
                    self.connected = True
                except OSError:
                    self.connected = False
                    fd = None
                    time.sleep(0.5)
                    continue
            try:
                r, _, _ = select.select([fd], [], [], 0.3)
                if r:
                    chunk = os.read(fd, 4096)
                    if chunk:
                        self.feed(chunk)
            except BlockingIOError:
                continue
            except (OSError, ValueError):
                try: os.close(fd)
                except OSError: pass
                fd = None
                self.connected = False


# ---------------- 设备状态：ioreg 瞬时读取，不会卡 ----------------
def usb_mode():
    try:
        out = subprocess.run(["ioreg", "-p", "IOUSB", "-w0"], capture_output=True, timeout=5).stdout.decode(errors="replace")
    except Exception as e:
        return f"读取失败：{e}"
    if "DFU Mode" in out:
        return "DFU"
    if "Recovery Mode" in out:
        return "Recovery"
    return "无 DFU/Recovery 设备"


def irec_query():
    """irecovery -q：没有设备时会一直等，所以限时。返回 (字典, 原文)。"""
    try:
        r = subprocess.run([str(IRECOVERY), "-q"], capture_output=True, timeout=6)
        txt = (r.stdout + r.stderr).decode(errors="replace")
    except subprocess.TimeoutExpired:
        return {}, "irecovery -q 6 秒没有应答（没有设备，或设备不在 DFU/Recovery）"
    info = {}
    for line in txt.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip()] = v.strip()
    return info, txt


# ---------------- 任务：同一时间只跑一个，输出实时可读，超时自动终止 ----------------
class Task:
    def __init__(self):
        self.lock = threading.Lock()
        self.name = ""
        self.running = False
        self.out = ""
        self.partial = ""       # 还没换行的进度条，实时显示最后一段
        self.proc = None
        self.cancel = False
        self.rc = None

    def append(self, s):
        with self.lock:
            self.out += s

    def snapshot(self):
        with self.lock:
            return dict(name=self.name, running=self.running, out=self.out + self.partial, rc=self.rc)

    def start(self, name, fn):
        with self.lock:
            if self.running:
                return False
            self.name, self.running, self.out, self.partial, self.rc = name, True, "", "", None
            self.cancel = False
        def body():
            try:
                fn()
            except Exception as e:
                self.append(f"\n[面板内部错误] {e}\n")
            finally:
                with self.lock:
                    self.running = False
        threading.Thread(target=body, daemon=True).start()
        return True

    def kill_tree(self, p):
        """杀整个进程组（refract 会再起 gaster/irecovery 子进程）"""
        try:
            os.killpg(os.getpgid(p.pid), 9)
        except (ProcessLookupError, PermissionError):
            try: p.kill()
            except Exception: pass

    def stop(self):
        """强行停止：取消当前任务，杀掉它的整棵进程树，再清掉残留的 gaster/irecovery。"""
        with self.lock:
            running, p = self.running, self.proc
            self.cancel = True
        if p is not None and p.poll() is None:
            self.kill_tree(p)
        for pat in (str(GASTER), str(IRECOVERY)):
            subprocess.run(["pkill", "-9", "-f", pat], capture_output=True)
        self.append("\n[已强行停止：当前任务及其子进程（gaster / irecovery / refract）已全部杀掉。设备可能停在半截状态，先点“读 DFU 状态”看一眼]\n"
                    if running else "\n[当前没有任务在运行；已清掉残留的 gaster / irecovery 进程]\n")
        return running

    def run_cmd(self, argv, timeout, force=False):
        if self.cancel and not force:
            self.append("[已被强行停止，跳过：" + " ".join(argv) + "]\n")
            return 130, False
        self.append("$ " + " ".join(argv) + "\n")
        p = subprocess.Popen(argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                             start_new_session=True)
        with self.lock:
            self.proc = p
        end = time.time() + timeout
        timed_out = False
        def pump():
            buf = b""
            while True:
                c = p.stdout.read(1024)
                if not c:
                    break
                buf += c
                # 进度条用 \r 刷新：只保留每段最后一次，避免刷屏
                text = buf.decode(errors="replace").replace("\r\n", "\n")
                if "\n" in text:
                    head, _, tail = text.rpartition("\n")
                    lines = [seg.split("\r")[-1] for seg in head.split("\n")]
                    self.append("\n".join(lines) + "\n")
                    buf = tail.encode()
                with self.lock:
                    self.partial = buf.decode(errors="replace").split("\r")[-1]
            with self.lock:
                self.partial = ""
            if buf:
                self.append(buf.decode(errors="replace").split("\r")[-1] + "\n")
        t = threading.Thread(target=pump, daemon=True); t.start()
        while p.poll() is None:
            if time.time() > end:
                timed_out = True
                self.kill_tree(p)
                break
            time.sleep(0.2)
        t.join(2)
        rc = p.wait()
        with self.lock:
            self.rc = rc
        if timed_out:
            self.append(f"\n[超时 {timeout}s，已终止。设备可能停在半截状态，先点“读 DFU 状态”看一眼]\n")
        return rc, timed_out


serial_port = Serial()
task = Task()


SYS_IMG = dict(iBSS="boot_iBSS.img4", iBEC="boot_iBEC.img4", logo="boot_logo.img4",
               DT="boot_DT.img4", TC="boot_TC.img4", KC="boot_KC.img4")
SSH_IMG = dict(iBSS="iBSS.img4", iBEC="iBEC.img4", logo="logo.img4", ramdisk="ramdisk.img4",
               DT="devicetree.img4", TC="trustcache.img4", KC="kernelcache.img4")
# 名字 → (目录, 文件表, logo 图号)；每次发送时现取，所以中途换包立即生效
PACKAGES = {"SSH ramdisk": (ROOT / "state" / DEVICE / "sshramdisk", SSH_IMG, "0x1"),
            "原机 iOS 12": (ROOT / "build/ios12", SYS_IMG, "0x5"),
            "原机 iOS 12 + SSH": (ROOT / "build/ios12-ssh", SYS_IMG, "0x5"),
            **{n: (ROOT / "build/systems" / n, SYS_IMG, "0x1") for n in sorted(p.name for p in (ROOT / "build/systems").glob("13-*"))}}
package = "SSH ramdisk"


def choose_package(name):
    global package
    if name not in PACKAGES or task.snapshot()["running"]:
        return False
    package = name
    return True


def wait_mode(want, seconds):
    """轮询 irecovery -q 直到设备以 want 应答（重枚举期间超时/断连都算还没好）。返回 (是否到达, 最后一次的信息)"""
    end = time.time() + seconds
    info = {}
    while True:
        info, _ = irec_query()
        if info.get("MODE") == want:
            return True, info
        if time.time() > end or task.cancel:
            return False, info
        time.sleep(0.3)


def need(mode, pwned=None):
    """动手前先看一眼：模式/pwn 不对就拒绝并说明，返回 False。"""
    info, _ = irec_query()
    cur, pw = info.get("MODE", "无应答"), info.get("PWND", "")
    task.append(f"当前：MODE={cur}  PWND={pw or '无'}\n")
    if cur != mode:
        task.append(f"拒绝：这一步要求设备在 {mode} 模式。\n"); return False
    if pwned and not pw:
        task.append("拒绝：设备还没有 pwn，先点 ① gaster。\n"); return False
    return True


def img(key):
    folder, files, _ = PACKAGES[package]
    if key not in files:
        task.append(f"拒绝：启动包“{package}”没有 {key} 这一步，跳过它点下一个。\n"); return None
    f = folder / files[key]
    task.append(f"启动包：{package}\n")
    if not f.is_file():
        task.append(f"拒绝：{f} 不存在。\n"); return None
    st = f.stat()
    task.append(f"文件：{f.relative_to(ROOT)}  {st.st_size} 字节  生成于 {time.strftime('%H:%M:%S', time.localtime(st.st_mtime))}\n")
    return str(f)


def irec(*args, timeout=120):
    return task.run_cmd([str(IRECOVERY), *args], timeout)


def do_gaster():
    mode = usb_mode()
    task.append(f"设备：{mode}\n")
    if mode != "DFU":
        task.append("拒绝：设备不在 DFU。请先把设备放进 DFU 再点。\n")
        return
    info, _ = irec_query()
    if info.get("PWND"):
        task.append(f"设备已经是 PWND: {info['PWND']}，跳过 gaster pwn\n")
    else:
        rc, to = task.run_cmd([str(GASTER), "pwn"], GASTER_TIMEOUT)
        if to or rc != 0:
            return
    task.run_cmd([str(GASTER), "reset"], 30)
    ok, info = wait_mode("DFU", 10)
    task.append(f"\n结果：MODE={info.get('MODE', '?')}  PWND={info.get('PWND', '无')}\n")


def do_gaster_noreset():
    """只 pwn，不 reset。reset 之后 EXEC 通道不通，要从这个状态读内存只能用这个按钮。"""
    mode = usb_mode()
    task.append(f"设备：{mode}\n")
    if mode != "DFU":
        task.append("拒绝：设备不在 DFU。请先把设备放进 DFU 再点。\n")
        return
    info, _ = irec_query()
    if info.get("PWND"):
        task.append(f"设备已经是 PWND: {info['PWND']}，跳过 gaster pwn（不 reset）。要重新 pwn 请先手动重新进 DFU。\n")
        return
    rc, to = task.run_cmd([str(GASTER), "pwn"], GASTER_TIMEOUT)
    if to or rc != 0:
        return
    ok, info = wait_mode("DFU", 10)
    task.append(f"\n结果（不 reset）：MODE={info.get('MODE', '?')}  PWND={info.get('PWND', '无')}\n")


def do_status():
    task.append(f"USB 枚举：{usb_mode()}\n")
    info, txt = irec_query()
    task.append(txt.rstrip() + "\n")
    if info:
        task.append(f"\n==> MODE={info.get('MODE', '?')}  PWND={info.get('PWND', '无')}  "
                    f"设备={info.get('PRODUCT', '?')}/{info.get('MODEL', '?')}  ECID={info.get('ECID', '?')}\n")
    try:
        if not (PACKAGES[package][0] / "boot.json").is_file() or package == "SSH ramdisk":
            task.append(f"启动包：{package}（iOS 12.5.8）\n")
        else:
            boot = json.loads((PACKAGES[package][0] / "boot.json").read_text())
            task.append(f"启动包：{package}  boot-args（已烤进 iBEC）= {boot.get('bootargs')!r}\n")
    except Exception as e:
        task.append(f"启动包 boot.json 读不到：{e}\n")


def is_bootrom(info):
    """BootROM 的 DFU：SRTG 是 iBoot-1704.x，IBFL=0x1c。iBSS 跑起来后 SRTG 变 N/A，IBFL=0x1d。"""
    return str(info.get("SRTG", "")).startswith("iBoot-1704") or str(info.get("IBFL", "")).lower() == "0x1c"


def rom_or_ibss(info):
    if is_bootrom(info):
        return f"BootROM（SRTG={info.get('SRTG')}，IBFL={info.get('IBFL', '?')}）— iBSS 没有真正跑起来"
    return f"iBSS 已在运行（SRTG={info.get('SRTG', '无')}，IBFL={info.get('IBFL', '?')}）"


def do_ibss():
    if not need("DFU", pwned=True): return
    f = img("iBSS")
    if not f: return
    serial_port.new_file("发送 iBSS")
    task.append(f"串口已切到新文件：{serial_port.path.name}\n")
    rc, to = irec("-f", f)
    ok, info = wait_mode("DFU", 10)
    task.append(f"\n结果：MODE={info.get('MODE', '?')}  {rom_or_ibss(info)}\n")
    if is_bootrom(info):
        task.append("→ 下一步 ③ iBEC 会被拒绝：iBEC 比 BootROM 的 SRAM（512KiB）大，传到 70.2% 必卡。\n"
                    "  先重新进 DFU 再点 ① gaster，不要硬发 iBEC。\n")


def do_ibec():
    if not need("DFU"): return
    info, _ = irec_query()
    task.append(f"设备端：{rom_or_ibss(info)}\n")
    if is_bootrom(info):
        task.append("拒绝：设备还在 BootROM 的 DFU。iBEC（约 730KB）超过 SRAM 的 512KiB，上传会卡在 70.2%（=0x80000 字节）。\n"
                    "原因是 iBSS 没有真正执行（iBSS 跑起来后 DRAM 才可用，缓冲区才够大）。重新进 DFU → ① → ② 再来。\n")
        return
    f = img("iBEC")
    if not f: return
    rc, to = irec("-f", f)
    ok, info = wait_mode("Recovery", 20)
    task.append(f"\n结果：{'iBEC 已起来，设备以 Recovery 应答' if ok else '20 秒内设备没有以 Recovery 应答（MODE=' + str(info.get('MODE', '无应答')) + '）'}\n")


def do_logo():
    if not need("Recovery"): return
    f = img("logo")
    if not f: return
    irec("-f", f)
    irec("-c", "setpicture " + PACKAGES[package][2])


def do_ramdisk():
    if not need("Recovery"): return
    f = img("ramdisk")
    if not f: return
    rc, to = irec("-f", f, timeout=300)
    if to or rc != 0: return
    irec("-c", "ramdisk")
    ok, info = wait_mode("Recovery", 10)
    task.append(f"\n结果：MODE={info.get('MODE', '无应答')}\n")


def do_dt():
    if not need("Recovery"): return
    f = img("DT")
    if not f: return
    rc, to = irec("-f", f)
    if to or rc != 0: return
    irec("-c", "devicetree")
    ok, info = wait_mode("Recovery", 10)
    task.append(f"\n结果：MODE={info.get('MODE', '无应答')}\n")


def do_tc():
    if not need("Recovery"): return
    f = img("TC")
    if not f: return
    rc, to = irec("-f", f)
    if to or rc != 0: return
    irec("-c", "firmware")
    ok, info = wait_mode("Recovery", 10)
    task.append(f"\n结果：MODE={info.get('MODE', '无应答')}\n")


def do_kc():
    if not need("Recovery"): return
    f = img("KC")
    if not f: return
    irec("-f", f)


def do_bootx():
    if not need("Recovery"): return
    task.append("发送 bootx 后设备会开始跑内核，串口见右侧。\n")
    irec("-c", "bootx")


STEPS = [("gaster", "① gaster", do_gaster), ("gaster_noreset", "① gaster（不 reset）", do_gaster_noreset),
         ("status", "读 DFU 状态", do_status),
         ("ibss", "② iBSS", do_ibss), ("ibec", "③ iBEC", do_ibec), ("logo", "④ logo", do_logo),
         ("ramdisk", "⑤ ramdisk（仅 SSH）", do_ramdisk), ("dt", "⑥ DeviceTree", do_dt), ("tc", "⑦ TrustCache", do_tc),
         ("kc", "⑧ KernelCache", do_kc), ("bootx", "⑨ bootx", do_bootx)]


PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>J72 上机面板</title>
<style>
body{margin:0;background:#111;color:#ddd;font:13px/1.45 ui-monospace,Menlo,monospace;display:flex;flex-direction:column;height:100vh}
header{padding:10px 14px;background:#1b1b1b;display:flex;gap:10px;align-items:center;flex-wrap:wrap;border-bottom:1px solid #333}
button{font:inherit;padding:8px 16px;border:1px solid #555;background:#2a2a2a;color:#eee;border-radius:5px;cursor:pointer}
button:hover:not(:disabled){background:#3a3a3a}button:disabled{opacity:.4;cursor:not-allowed}
input{font:inherit;background:#222;color:#eee;border:1px solid #444;padding:6px 8px;border-radius:4px;width:260px}
#mode{padding:4px 10px;border-radius:12px;background:#444;font-weight:bold}
#mode.dfu{background:#1d6b2f}#mode.rec{background:#8a6b00}#mode.none{background:#7a2020}
main{flex:1;display:flex;min-height:0}
section{flex:1;display:flex;flex-direction:column;min-width:0;border-right:1px solid #333}
section h3{margin:0;padding:6px 12px;background:#1b1b1b;font-size:12px;color:#aaa;font-weight:normal}
pre{flex:1;margin:0;padding:8px 12px;overflow:auto;white-space:pre-wrap;word-break:break-all}
#serial{background:#0b0b0b}
</style></head><body>
<header>
<span id="mode" class="none">…</span>
<label>启动包 <select id="pkg" style="font:inherit;background:#222;color:#eee;border:1px solid #444;padding:6px 8px;border-radius:4px"></select></label>
<span id="btns"></span>
<button id="b_stop" style="border-color:#a33;color:#f88">强行停止</button>
<span id="info" style="color:#888"></span>
</header>
<main>
<section><h3 id="th">任务输出</h3><pre id="task"></pre></section>
<section><h3 id="sh">串口（一直开着）</h3><pre id="serial"></pre></section>
</main>
<script>
const $=id=>document.getElementById(id);
let pos=0, serialTxt="";
async function post(u,body){const r=await fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})});return r.json();}
const STEPS=__STEPS__;
STEPS.forEach(([k,label])=>{const b=document.createElement("button");b.textContent=label;b.dataset.step=k;b.onclick=()=>post("/api/step/"+k);$("btns").appendChild(b);});
function setBusy(b){document.querySelectorAll("#btns button").forEach(x=>x.disabled=b);}
const PK=__PACKAGES__;PK.forEach(n=>{const o=document.createElement("option");o.value=o.textContent=n;$("pkg").appendChild(o);});
$("pkg").onchange=()=>post("/api/package",{name:$("pkg").value});
$("b_stop").onclick=()=>post("/api/stop");
async function tick(){
  try{
    const m=await (await fetch("/api/mode")).json();
    if(document.activeElement!==$("pkg"))$("pkg").value=m.package;
    $("mode").textContent=m.mode; $("mode").className=m.mode=="DFU"?"dfu":(m.mode=="Recovery"?"rec":"none");
    $("sh").textContent="串口（一直开着）— "+(m.serial_connected?"已连接":"未连接，自动重连中")+" — "+m.serial_file;
    const t=await (await fetch("/api/task")).json();
    setBusy(t.running); $("pkg").disabled=t.running;
    $("th").textContent="任务输出"+(t.name?"："+t.name:"")+(t.running?"（运行中）":(t.rc!==null?"（退出码 "+t.rc+"）":""));
    const tp=$("task"); const atEnd=tp.scrollTop+tp.clientHeight>=tp.scrollHeight-30;
    if(tp.textContent!==t.out){tp.textContent=t.out; if(atEnd)tp.scrollTop=tp.scrollHeight;}
    const s=await (await fetch("/api/serial?since="+pos)).json();
    if(s.text){serialTxt+=s.text; if(serialTxt.length>400000)serialTxt=serialTxt.slice(-300000);
      const sp=$("serial"); const e=sp.scrollTop+sp.clientHeight>=sp.scrollHeight-30;
      sp.textContent=serialTxt; if(e)sp.scrollTop=sp.scrollHeight;}
    pos=s.next;
  }catch(e){$("info").textContent="面板服务无响应："+e}
}
setInterval(tick,700); tick();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, obj, code=200, ctype="application/json"):
        body = obj if isinstance(obj, bytes) else (json.dumps(obj, ensure_ascii=False).encode() if ctype == "application/json" else obj.encode())
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            self.send(PAGE.replace("__STEPS__", json.dumps([[k, l] for k, l, _ in STEPS], ensure_ascii=False)).replace("__PACKAGES__", json.dumps(list(PACKAGES), ensure_ascii=False)), ctype="text/html")
        elif u.path == "/api/mode":
            self.send(dict(mode=usb_mode(), package=package, serial_connected=serial_port.connected,
                           serial_file=str(serial_port.path.relative_to(ROOT))))
        elif u.path == "/api/task":
            self.send(task.snapshot())
        elif u.path == "/api/serial":
            since = int(parse_qs(u.query).get("since", ["0"])[0])
            nxt, data = serial_port.read(since)
            text = data.decode("utf-8", errors="replace").replace("\r", "").replace("\x00", "")
            self.send(dict(next=nxt, text=text))
        else:
            self.send({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        u = urlparse(self.path).path
        if u == "/api/stop":
            return self.send({"stopped": task.stop()})
        if u == "/api/package":
            return self.send({"ok": choose_package(body.get("name")), "package": package})
        jobs = {f"/api/step/{k}": (label, fn) for k, label, fn in STEPS}
        if u not in jobs:
            return self.send({"error": "not found"}, 404)
        name, fn = jobs[u]
        ok = task.start(name, fn)
        self.send({"started": ok} if ok else {"started": False, "error": "已有任务在运行"}, 200 if ok else 409)


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"面板：http://127.0.0.1:{PORT}   串口文件：{serial_port.path}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
