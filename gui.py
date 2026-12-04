#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Refract 本地网页界面（标准库 http.server，零依赖）。

本机 Python 可能不带 tkinter，故用浏览器界面：选目标、勾 feature、切选项、点阶段，
日志实时回显。每个阶段以 subprocess 跑 refract.py，输出流式送到页面。

运行：python3 gui.py            # 默认 http://127.0.0.1:8756
      python3 gui.py --port 9000
需要 root 的阶段（写 rootfs、安装、端到端、系统与分区的写操作）：本界面不是 root 时，页面会弹窗要管理员
密码，只用来经 sudo 启动那一个阶段，不保存。也可以直接 sudo python3 gui.py 启动，就不再弹窗。
系统与分区是主页面里的弹窗（旧地址 /volumes 会跳转过来）。
仅监听本地回环，不对外。
"""
import sys
sys.dont_write_bytecode = True                  # 仓库里不留 __pycache__（子进程同样）
import os
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
import argparse
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)
import n56_deps
n56_deps.prepend_sys_path()

from core import target as targetmod
targetmod.take_device_arg(sys.argv)          # --device：网页操作的设备，子进程经环境变量继承
from core.context import load_target
from core import patch as patchmod
from core.jailbreak_mode import metadata as jailbreak_metadata

SUDO_STAGES = {"rootfs", "patch-rootfs", "build", "boot", "install", "all"}
# 会起 ramdisk（SSH + iproxy）的阶段：残留的 root iproxy 在时，要先问密码
RAMDISK_STAGES = {"ramdisk", "extract-im4m", "volumes"}
STAGES = ["init", "ramdisk", "extract-im4m", "volumes", "rootfs",
          "patch-rootfs", "build", "boot", "all", "status", "list"]


def list_targets():
    return targetmod.names()


# discover() 会清空并重填全局注册表；服务是多线程的，切换目标时两个请求并发会把两个版本的补丁混在一起
DISCOVER_LOCK = threading.Lock()


def target_features(name):
    try:
        t = load_target(name)
    except SystemExit:
        return [], []
    with DISCOVER_LOCK:
        classes = patchmod.discover(t)
    allf = sorted({c.feature for c in classes})
    return sorted(t.get("features", [])), allf


class Runner:
    """串行跑阶段，日志进内存缓冲，页面按 offset 拉取。"""
    def __init__(self):
        self.lines = []
        self.proc = None
        self.started = 0.0          # 本次阶段开始的 epoch 秒；供前端算用时（刷新也准）
        self.lock = threading.Lock()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def put(self, s):
        with self.lock:
            self.lines.append(s)

    def since(self, off):
        with self.lock:
            return self.lines[off:], len(self.lines)

    def start(self, args, password=None, on_exit=None):
        """password：本界面不是 root 时，用 sudo -S 以管理员身份跑这一个阶段。密码只写进 sudo 的
        stdin 一次，不记录、不保留。sudo 的真实用户仍是本进程用户，stop() 照常能终止它。
        on_exit(returncode)：阶段结束后回调（如分区识别成功后允许给新系统分配分区）。"""
        if self.running():
            self.put("[!] 有阶段正在运行。\n")
            return False
        self.started = time.time()
        self.put("\n$ " + ("sudo " if password else "") + " ".join(args) + "\n")
        threading.Thread(target=self._spawn, args=(args, password, on_exit), daemon=True).start()
        return True

    def _spawn(self, args, password=None, on_exit=None):
        command = ["sudo", "-S", "-p", "", "--", *args] if password else args
        try:
            self.proc = subprocess.Popen(command, cwd=REPO, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, bufsize=1, text=True,
                                         stdin=subprocess.PIPE if password else subprocess.DEVNULL)
            if password:
                self.proc.stdin.write(password + "\n")
                self.proc.stdin.close()
        except Exception as e:
            self.put(f"[ERROR] 启动失败：{e}\n")
            return
        for line in self.proc.stdout:
            self.put(line)
        self.proc.wait()
        if on_exit:
            try:
                on_exit(self.proc.returncode)
            except Exception as e:
                self.put(f"[!] 阶段收尾回调失败：{e}\n")
        self.put(f"[*] 阶段结束，退出码 {self.proc.returncode}\n")

    def stop(self):
        if self.running():
            self.proc.terminate()
            self.put("[!] 已请求停止。\n")


RUNNER = Runner()


def need_root():
    return os.geteuid() != 0


def stale_root_proxies():
    """之前 sudo 跑留下的本项目 iproxy（属于 root）。普通用户结束不了，要先在网页上输入密码。"""
    iproxy = os.path.join(REPO, "tools/SSHRD_Script/Darwin/iproxy")
    out = subprocess.run(["ps", "-axo", "pid=,user=,command="], capture_output=True, text=True).stdout
    found = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1] == "root" and parts[2].startswith(iproxy + " "):
            found.append(int(parts[0]))
    return found


def password_ok(password):
    """先验证管理员密码（-k：不沿用缓存的授权），错了就不启动任何东西。"""
    if not password:
        return False
    try:
        r = subprocess.run(["sudo", "-S", "-k", "-v", "-p", ""], input=password + "\n",
                           capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0


def identification_is_current():
    """只信当前 USB 连接上的分区识别结果。"""
    from core.slots import current_identification, load_state
    from core.slots_cli import STATE_PATH
    return current_identification(load_state(STATE_PATH)) is not None


# 作用于某个系统的阶段：必须带 --system
SYSTEM_STAGES = {"volumes", "rootfs", "patch-rootfs", "install", "all", "build", "boot"}


def start_privileged(args, body, what, on_exit=None):
    """需要 root 的阶段：已是 root 直接跑；否则要密码（need-sudo）、校验（bad-password）后经 sudo 跑。"""
    if not need_root():
        return {"ok": RUNNER.start(args, on_exit=on_exit)}
    password = body.get("password")
    if not password:
        return {"ok": False, "reason": "need-sudo"}
    if not password_ok(password):
        RUNNER.put(f"[!] {what}：管理员密码不正确。\n")
        return {"ok": False, "reason": "bad-password"}
    ok = RUNNER.start(args, password=password, on_exit=on_exit)
    return {"ok": ok, "reason": "" if ok else "busy"}

# raw 字符串：内嵌 JS 的 \n 与正则不能被 Python 提前转义。
PAGE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark">
<link rel="icon" href="data:,">
<title>Refract</title><style>
:root{color-scheme:dark;
 --ink:#0f0e0b;--plate:#191714;--plate2:#221f1a;--plate3:#2c2821;--line:#332e26;--line2:#4d473b;
 --fg:#efe9db;--mut:#a39a88;--amber:#ffb000;--amber2:#ffc94d;--on-amber:#1c1400;
 --ok:#9bd36a;--red:#ff7a5c;--red-solid:#d4371f;--red-hover:#e8472d;
 --amber-a:rgba(255,176,0,.12);--red-a:rgba(255,122,92,.12);
 --sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Hiragino Sans GB","Microsoft YaHei","Segoe UI",sans-serif;
 --mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace}
:root:lang(zh-TW){--sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang TC","Hiragino Sans CNS","Microsoft JhengHei","Segoe UI",sans-serif}
:root:lang(ja){--sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","Hiragino Sans","Hiragino Kaku Gothic ProN","Yu Gothic UI",Meiryo,"Segoe UI",sans-serif}
:root:lang(en){--sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Roboto,sans-serif}
*{box-sizing:border-box}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--ink);color:var(--fg);font:14px/1.5 var(--sans)}
button,input,select{font:inherit;color:inherit}
button{cursor:pointer}
button:disabled{cursor:not-allowed}
:focus-visible{outline:2px solid var(--amber);outline-offset:2px}
h1,h2,h3,p,ol,ul,dl,dd,menu{margin:0;padding:0}
ol,ul{list-style:none}
code{font-family:var(--mono);font-size:.93em}
.ic{display:inline-flex;width:14px;height:14px;flex:none}
.ic svg{width:100%;height:100%;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.lab{font:600 11px/1.3 var(--mono);letter-spacing:.14em;color:var(--mut);text-transform:uppercase}

/* 控件 */
.sel{position:relative;display:block;min-width:0}
.sel::after{content:"";position:absolute;right:10px;top:50%;width:6px;height:6px;margin-top:-5px;
 border:solid var(--mut);border-width:0 1.5px 1.5px 0;transform:rotate(45deg);pointer-events:none}
select,input[type=text],input[type=password]{width:100%;height:32px;padding:0 10px;background:var(--ink);
 border:1px solid var(--line2);border-radius:2px;transition:border-color .12s}
select{appearance:none;-webkit-appearance:none;padding-right:28px;cursor:pointer;font-family:var(--mono);font-size:12.5px}
select:hover,input[type=text]:hover,input[type=password]:hover{border-color:var(--mut)}
input[type=text]{font-family:var(--mono);font-size:12.5px}
input[type=text]::placeholder{color:#857d6d;font-family:var(--sans)}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;height:32px;padding:0 12px;white-space:nowrap;
 background:var(--plate2);border:1px solid var(--line2);border-radius:2px;transition:background .12s,border-color .12s,color .12s}
.btn:hover:not(:disabled){background:var(--plate3);border-color:var(--mut)}
.btn:disabled{opacity:.45}
.btn.sm{height:26px;padding:0 8px;font-size:12px;color:var(--mut)}
.btn.sm:hover:not(:disabled){color:var(--fg)}
.btn.primary{background:var(--amber);border-color:var(--amber);color:var(--on-amber);font-weight:650}
.btn.primary:hover:not(:disabled){background:var(--amber2);border-color:var(--amber2)}
.btn.danger{background:var(--red-solid);border-color:var(--red-solid);color:#fff;font-weight:650}
.btn.danger:hover:not(:disabled){background:var(--red-hover);border-color:var(--red-hover)}
.sw{position:relative;flex:none;display:block;width:32px;height:18px;border:1px solid var(--line2);border-radius:2px;background:var(--ink);transition:background .14s,border-color .14s}
.sw::after{content:"";position:absolute;left:2px;top:2px;width:12px;height:12px;border-radius:1px;background:var(--mut);transition:transform .14s,background .14s}
input:checked+.sw{background:var(--amber-a);border-color:var(--amber)}
input:checked+.sw::after{transform:translateX(14px);background:var(--amber)}
input:focus-visible+.sw{outline:2px solid var(--amber);outline-offset:2px}
.tag{display:inline-flex;align-items:center;height:18px;padding:0 5px;border-radius:2px;font-size:11px;font-weight:600;line-height:1;white-space:nowrap}
.tag.must{background:var(--amber);color:var(--on-amber)}
.tag.edit{border:1px solid rgba(255,176,0,.6);color:var(--amber)}
.tag.danger{background:var(--red-solid);color:#fff}
.tag.opt{border:1px dashed var(--line2);color:var(--mut);font-weight:500}
.tag.dry{background:var(--amber-a);color:var(--amber);font-family:var(--mono)}

/* 顶栏 */
.top{position:sticky;top:0;z-index:6;display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;padding:10px 16px;
 background:var(--plate);border-bottom:1px solid var(--line)}
.plate{display:flex;align-items:center;gap:12px;margin-right:auto;min-width:0}
.model{padding:1px 7px;background:var(--amber);border-radius:2px;color:var(--on-amber);font:800 19px/1.35 var(--mono);letter-spacing:.02em}
.plate h1{font:650 14px/1.25 var(--mono)}
.plate div span{display:block;color:var(--mut);font-size:12px;line-height:1.3;white-space:nowrap}
.tgt{display:flex;align-items:center;gap:8px}
.tgt .sel{width:330px}
.tgt .sel.lang{width:112px}
.readout{display:flex;align-items:center;gap:9px;min-width:0;max-width:400px;height:32px;padding:0 10px;
 background:var(--ink);border:1px solid var(--line);border-radius:2px;font-size:12.5px;color:var(--mut)}
.readout i{flex:none;width:8px;height:8px;border-radius:50%;background:var(--line2)}
.readout b{min-width:0;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.readout time{flex:none;padding-left:9px;border-left:1px solid var(--line);font:13px var(--mono);font-variant-numeric:tabular-nums;color:var(--mut)}
.readout[data-s=run]{color:var(--fg);border-color:rgba(255,176,0,.55)}
.readout[data-s=run] i{background:var(--amber);box-shadow:0 0 8px var(--amber);animation:pulse 1.4s ease-in-out infinite}
.readout[data-s=run] time{color:var(--amber)}
.readout[data-s=ok] i{background:var(--ok);box-shadow:0 0 6px var(--ok)}
.readout[data-s=ok]{color:var(--fg)}
.readout[data-s=fail]{color:#ffc0b1;border-color:rgba(255,122,92,.55)}
.readout[data-s=fail] i{background:var(--red);box-shadow:0 0 8px var(--red)}
.readout[data-s=stop] i{background:var(--fg)}
.readout[data-s=off]{color:var(--amber)}
.readout[data-s=off] i{background:var(--amber)}
@keyframes pulse{50%{opacity:.35}}
.btn.stop:not(:disabled){background:var(--red-solid);border-color:var(--red-solid);color:#fff;font-weight:650}
.btn.stop:hover:not(:disabled){background:var(--red-hover);border-color:var(--red-hover)}

/* 启动链 */
.chainbar{padding:10px 16px 0;background:var(--plate);border-bottom:1px solid var(--line)}
.ph{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px;min-height:26px}
.ph h2{font:650 12.5px/1.3 var(--sans)}
.ph small{color:var(--mut);font-size:12px}
.ph .end{margin-left:auto;display:flex;flex-wrap:wrap;gap:6px}
.chain{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));margin-top:8px;
 background:repeating-linear-gradient(90deg,var(--line) 0 1px,transparent 1px 8px) 0 0/100% 5px no-repeat}
.chain li{position:relative;min-width:0}
.chain li:not(:last-child)::after{content:"";position:absolute;z-index:0;left:calc(10px + 8px);right:calc(-10px - 8px);top:25px;height:2px;background:var(--line2)}
.chain li.done:not(:last-child)::after{background:var(--ok)}
.chain li.running:not(:last-child)::after{background:repeating-linear-gradient(90deg,var(--amber) 0 6px,transparent 6px 12px);background-size:24px 2px;animation:trace .7s linear infinite}
@keyframes trace{to{background-position:24px 0}}
.node{position:relative;display:grid;align-content:start;justify-items:start;gap:1px;width:100%;height:100%;padding:17px 10px 11px;text-align:left;
 background:transparent;border:0;border-top:2px solid transparent;transition:background .12s}
.node:hover:not(.sel-on){background:var(--plate2)}
.node:focus-visible{outline-offset:-2px;z-index:2}
.node.sel-on{background:var(--plate3);border-top-color:var(--amber)}
.node.in-combo{background:var(--red-a)}
.node.in-combo.sel-on{background:var(--plate3)}
.pad{position:relative;z-index:1;display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;margin-bottom:6px;
 background:var(--plate);border:1.5px solid var(--mut);border-radius:2px;color:var(--ink)}
.pad .ic{width:12px;height:12px}
.pad .ic svg{stroke-width:2.6}
.t-opt .pad{border-style:dashed}
.t-must .pad{border-color:var(--amber)}
.t-edit .pad{border-color:var(--amber)}
.t-danger .pad{border-color:var(--red)}
.pad.r-pick{background:var(--amber);border-color:var(--amber);border-style:solid}
.pad.r-ok{background:var(--ok);border-color:var(--ok);border-style:solid}
.pad.r-dry{color:var(--ok);border-color:var(--ok);border-style:dashed}
.pad.r-fail{background:var(--red);border-color:var(--red);border-style:solid}
.pad.r-stop{background:var(--fg);border-color:var(--fg);border-style:solid}
.pad.r-run{background:var(--amber);border-color:var(--amber);border-style:solid;box-shadow:0 0 10px var(--amber);animation:pulse 1.4s ease-in-out infinite}
.node .pad{cursor:pointer}
.node .pad:hover{border-color:var(--amber)}
.diy{display:grid;grid-template-columns:minmax(0,1fr) auto auto;gap:8px;align-items:center;margin-top:6px;padding:7px 9px;
 border:1px solid var(--line);border-left:3px solid var(--amber);border-radius:2px}
.diy b{display:block;font:12.5px var(--mono);overflow-wrap:anywhere}
.diy small{display:block;color:var(--mut);font-size:11.5px;line-height:1.35}
.n-num{font:11px/1.4 var(--mono);color:var(--mut)}
.n-name{font-size:13.5px;font-weight:600;line-height:1.3}
.n-id{font:11px/1.45 var(--mono);color:var(--mut);overflow-wrap:anywhere}
.node .tag{margin-top:6px}

/* 工作区 */
.bench{display:grid;grid-template-columns:minmax(0,1fr)}
.step{padding:14px 16px 16px;background:var(--plate);border-bottom:1px solid var(--line);scroll-margin-top:110px}
.sthead{display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:12px;align-items:start}
.stnum{font:300 42px/1 var(--mono);color:var(--amber);letter-spacing:-.04em}
.sthead h2{font-size:18px;font-weight:650;line-height:1.3}
.stmeta{display:flex;flex-wrap:wrap;align-items:center;gap:4px 7px;margin-top:2px;color:var(--mut);font:12px var(--mono)}
.stnote{margin-top:10px;font-size:13px;color:var(--fg)}
.spec{display:grid;grid-template-columns:auto minmax(0,1fr);gap:0 14px;margin-top:12px;border-top:1px solid var(--line);font-size:12.5px}
.spec dt,.spec dd{padding:6px 0;border-bottom:1px solid var(--line)}
.spec dt{color:var(--mut)}
.spec dd{overflow-wrap:anywhere}
.spec dd.v-ok{color:var(--ok)}.spec dd.v-fail{color:var(--red)}.spec dd.v-run{color:var(--amber)}
.spec dd.v-warn{color:#ffb7a5}
#bootpick,#alloc{margin-top:12px}
#alloc .vform{grid-template-columns:minmax(0,1fr) minmax(0,1fr);margin-top:6px}
#alloc .vform .field:last-child{grid-column:1/-1}
.bootlist{display:grid;grid-template-columns:repeat(auto-fill,minmax(148px,1fr));gap:5px;margin-top:6px}
.bt{position:relative;display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:8px;align-items:center;padding:6px 8px;
 border:1px solid var(--line2);border-radius:2px;cursor:pointer;transition:background .12s,border-color .12s}
.bt input{position:absolute;opacity:0;width:1px;height:1px}
.bt::before{content:"";grid-row:span 2;width:9px;height:9px;border:1.5px solid var(--mut);border-radius:50%}
.bt b{font:600 13px var(--mono)}
.bt small{grid-column:2;color:var(--mut);font:11.5px var(--mono);overflow-wrap:anywhere}
.bt:hover{border-color:var(--mut)}
.bt.on{background:var(--amber-a);border-color:rgba(255,176,0,.6)}
.bt.on::before{background:var(--amber);border-color:var(--amber)}
.bt:has(input:focus-visible){outline:2px solid var(--amber);outline-offset:2px}
.bt.dis{opacity:.5;cursor:default}
#run{width:100%;height:42px;margin-top:14px;font-size:14px;scroll-margin-bottom:96px}
.stage-danger{position:relative}
.stage-danger::before{content:"";display:block;height:4px;margin-bottom:10px;background:repeating-linear-gradient(135deg,var(--red-solid) 0 7px,transparent 7px 14px)}
.notice{display:flex;gap:8px;align-items:flex-start;margin-bottom:12px;padding:8px 10px;border:1px solid rgba(255,176,0,.5);border-radius:2px;background:var(--amber-a);font-size:12.5px}
.notice>.ic{color:var(--amber);margin-top:3px}
.notice div{flex:1;min-width:0;overflow-wrap:anywhere}
.notice button{flex:none;padding:0 4px;background:none;border:0;color:var(--mut);font-size:16px;line-height:1.2}
.combos{margin-top:18px}
.combos ul{display:grid;gap:6px;margin-top:6px}
.combo{display:grid;grid-template-columns:18px minmax(0,1fr) 16px;gap:8px;align-items:center;width:100%;padding:7px 9px;text-align:left;
 background:transparent;border:1px solid var(--line);border-left:3px solid var(--red-solid);border-radius:2px;transition:background .12s,border-color .12s}
.combo:hover{background:var(--plate2)}
.combo.sel-on{background:var(--red-a);border-color:rgba(255,122,92,.6);border-left-color:var(--red)}
.combo b{display:block;font-size:13px;font-weight:600}
.combo small{display:block;color:var(--mut);font-size:11.5px;line-height:1.35}
.combo-id{font:12px var(--mono);color:var(--red)}
.combo .pad{width:14px;height:14px;margin:0}

/* 控制台 */
.console{display:flex;flex-direction:column;min-width:0;padding:10px 16px 12px;scroll-margin-top:110px}
.logwrap{position:relative;flex:1;height:60vh;min-height:300px;margin-top:6px}
#log{height:100%;overflow:auto;padding:10px 12px;background:#080705;border:1px solid var(--line);border-radius:2px;
 font:12.5px/1.6 var(--mono);color:#d8d1c0;white-space:pre-wrap;overflow-wrap:anywhere;overscroll-behavior:contain}
#log:empty::before{content:attr(data-empty);color:var(--mut);font-family:var(--sans)}
#log>div{min-height:1.6em}
.l-ok{color:#b5e08f}.l-warn{color:var(--amber2)}.l-err{color:#ff9a82}.l-step{color:#b5e08f}
.l-cmd{color:#8f8676}
.l-run{margin-top:12px;padding-top:8px;border-top:1px dashed var(--line2)}
.l-run:first-child{margin-top:0;padding-top:0;border-top:0}
.l-end{font-weight:600}
.l-gap{color:var(--mut);font-style:italic}
.ltag{font-weight:700}
#jump{position:absolute;right:14px;bottom:12px;height:28px;background:var(--plate3);box-shadow:0 2px 10px rgba(0,0,0,.6)}
.q{gap:5px}
.q[aria-busy=true],.q[aria-busy=true]:disabled{opacity:1;color:var(--amber);border-color:rgba(255,176,0,.6)}
.q[data-r=ok] .ic{color:var(--ok)}.q[data-r=fail] .ic{color:var(--red)}

/* 底部状态条 */
.bar{position:sticky;bottom:0;z-index:5;display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;padding:8px 16px;
 background:var(--plate);border-top:1px solid var(--line)}
.fsum{display:flex;align-items:center;gap:8px;flex:0 1 auto;min-width:0;height:28px;padding:0 8px 0 0;background:none;border:0;text-align:left}
.fsum:hover b{color:var(--amber)}
.fsum b{flex:none;font:600 12.5px var(--mono);transition:color .12s}
#featlist{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--mut);font:12px var(--mono)}
.flags{display:flex;flex-wrap:wrap;align-items:center;gap:5px;margin-right:auto;min-width:0}
.flag{display:inline-flex;align-items:center;height:20px;padding:0 6px;border-radius:2px;font-size:11.5px;white-space:nowrap}
.flag.risk{background:var(--amber);color:var(--on-amber);font-weight:650}
.flag.info{border:1px solid var(--line2);color:var(--mut);font-family:var(--mono)}
.drysw{display:flex;align-items:center;gap:8px;cursor:pointer;font:12.5px var(--mono);color:var(--mut)}
.drysw input,.optrow input{position:absolute;opacity:0;width:1px;height:1px}
.drysw:has(input:checked){color:var(--amber)}

/* 选项抽屉 */
.drawer{width:min(440px,100vw);max-width:none;height:100dvh;max-height:none;margin:0 0 0 auto;padding:0;color:var(--fg);
 background:var(--plate);border:0;border-left:1px solid var(--line2)}
.drawer[open]{animation:slide .16s ease-out}
@keyframes slide{from{transform:translateX(24px);opacity:0}}
.drawer::backdrop{background:rgba(8,7,5,.6)}
.dw{display:flex;flex-direction:column;height:100%}
.dwh{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid var(--line)}
.dwh h2{font-size:15px;font-weight:650}
.dwb{flex:1;overflow:auto;padding:0 16px 20px}
.dws{padding:14px 0;border-bottom:1px solid var(--line)}
.dws:last-child{border-bottom:0}
.dws .ph{margin-bottom:6px}
.optrow{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:12px;padding:7px 0;cursor:pointer}
.optrow b{display:block;font:500 13px var(--mono)}
.optrow em{display:block;font-style:normal;color:var(--mut);font-size:12px}
.field{display:block;margin-top:10px}
.field>span:first-child{display:block;margin-bottom:4px;color:var(--mut);font-size:12px}
.chips{display:flex;flex-wrap:wrap;gap:5px}
.chip{position:relative;cursor:pointer}
.chip input{position:absolute;opacity:0;width:1px;height:1px}
.chip span{display:inline-flex;align-items:center;gap:6px;height:28px;padding:0 9px;border:1px solid var(--line2);border-radius:2px;
 font:12.5px var(--mono);color:var(--mut);transition:background .12s,border-color .12s,color .12s}
.chip span::before{content:"";width:8px;height:8px;border:1.5px solid var(--mut);border-radius:1px}
.chip:hover span{color:var(--fg);border-color:var(--mut)}
.chip input:checked+span{background:var(--amber-a);border-color:rgba(255,176,0,.6);color:var(--fg)}
.chip input:checked+span::before{background:var(--amber);border-color:var(--amber)}
.chip input:focus-visible+span{outline:2px solid var(--amber);outline-offset:2px}
.chip.dev span::after{content:attr(data-dev);font:10.5px var(--sans);color:var(--amber)}
.hint{margin-top:8px;color:var(--mut);font-size:12px}

/* 确认 */
.confirm{width:min(480px,calc(100vw - 32px));padding:0;color:var(--fg);background:var(--plate);border:1px solid var(--red);border-radius:3px}
.confirm::before{content:"";display:block;height:8px;background:repeating-linear-gradient(135deg,var(--red-solid) 0 9px,transparent 9px 18px)}
.confirm[data-sev=edit]{border-color:var(--amber)}
.confirm[data-sev=edit]::before{background:repeating-linear-gradient(135deg,var(--amber) 0 9px,transparent 9px 18px)}
.confirm[data-sev=edit] .btn.go{background:var(--amber);border-color:var(--amber);color:var(--on-amber)}
.confirm[data-sev=edit] .btn.go:hover:not(:disabled){background:var(--amber2);border-color:var(--amber2)}
.confirm[data-sev=edit] h3 .ic{color:var(--amber)}
.confirm::backdrop{background:rgba(8,7,5,.78)}
.dlg{padding:16px}
.dlg h3{display:flex;align-items:center;gap:8px;margin-bottom:6px;font-size:16px;font-weight:650}
.dlg h3 .ic{width:16px;height:16px;color:var(--red)}
.dlg p{margin-bottom:12px;color:var(--mut);font-size:13px}
.dlg dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:4px 12px;margin-bottom:14px;padding:10px 12px;background:var(--ink);font-size:12.5px}
.dlg dt{color:var(--mut)}
.dlg dd{font-family:var(--mono);overflow-wrap:anywhere}
.dlg menu{display:flex;justify-content:flex-end;gap:8px}

/* 系统与分区弹窗 */
.modal{width:min(1000px,calc(100vw - 32px));max-width:none;max-height:min(88dvh,920px);padding:0;color:var(--fg);
 background:var(--plate);border:1px solid var(--line2);border-radius:3px}
.modal[open]{display:flex;flex-direction:column;animation:pop .14s ease-out}
@keyframes pop{from{transform:translateY(8px);opacity:0}}
.modal::backdrop{background:rgba(8,7,5,.7)}
.modal .dw{flex:1;min-height:0}
.dwh small{display:block;margin-top:2px;color:var(--mut);font-size:12px}
.mono{font-family:var(--mono)}
.tablewrap{overflow-x:auto;margin-top:4px}
.vt{width:100%;border-collapse:collapse;font-size:12.5px}
.vt th{padding:6px 8px;border-bottom:1px solid var(--line2);text-align:left;white-space:nowrap;
 font:600 11px/1.3 var(--mono);letter-spacing:.1em;color:var(--mut);text-transform:uppercase}
.vt td{padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:middle}
.vt .sel{min-width:150px;max-width:240px}
.vt select{height:26px}
.vacts{display:flex;flex-wrap:wrap;align-items:center;gap:4px}
.v-ok{color:var(--ok)}.v-warn{color:var(--amber)}.v-mut{color:var(--mut)}
.vkeep{display:inline-flex;align-items:center;gap:5px;height:26px;padding:0 4px;color:var(--mut);font-size:11.5px;cursor:pointer}
.vkeep input{accent-color:var(--amber)}
.vrow{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:10px}
.vrow input[type=text]{width:72px}
.vrow .sel{width:220px}
.vrow code{font-size:12.5px}
.tag.okt{border:1px solid rgba(155,211,106,.6);color:var(--ok)}
#plan{margin-top:10px;padding:10px 12px;max-height:240px;overflow:auto;background:var(--ink);border:1px solid var(--line);
 border-radius:2px;font:12px/1.55 var(--mono);white-space:pre-wrap}
#pairs{white-space:pre-line}
.vfoot{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:10px 16px;border-top:1px solid var(--line)}
#vmsg{min-width:0;color:var(--amber);font-size:12.5px}
.dlg .field{margin:0 0 12px}
.dlg .pwerr{margin:-4px 0 12px;color:var(--red);font-size:12.5px}

.vform{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:4px}
.vform .field{margin:0}
#vgate .hint{margin-top:4px}
@media(max-width:719px){.vform{grid-template-columns:minmax(0,1fr)}}

/* 响应式 */
@media(max-width:899px){.n-id{display:none}}
@media(min-width:720px){
 .top{flex-wrap:nowrap}
 .plate{flex:none}
 .tgt{flex:none}
 .readout{flex:0 1 400px}
 .btn.stop{flex:none}
}
@media(min-width:1000px){
 .bench{grid-template-columns:360px minmax(0,1fr)}
 .step{border-right:1px solid var(--line);border-bottom:0}
}
@media(min-width:1000px) and (min-height:640px){
 body{display:grid;grid-template-rows:auto auto minmax(0,1fr) auto;height:100vh;height:100dvh;overflow:hidden}
 .bench{min-height:0}
 .step{overflow:auto}
 .console{min-height:0}
 .logwrap{height:auto;min-height:0}
}
@media(max-width:719px){
 .top{padding:8px 16px}
 .plate{width:100%;margin:0}
 .tgt{flex:1 1 100%}.tgt .sel{flex:1;width:auto}
 .readout{flex:1;max-width:none}
 select,input[type=text],input[type=password]{height:40px;font-size:16px}
 .btn{height:40px}.btn.sm{height:32px}
 .drysw{min-height:32px}
 .chip span{height:34px}
 .optrow{padding:9px 0}
 .chain{grid-template-columns:minmax(0,1fr);background:none;margin-top:4px}
 .chain li:not(:last-child)::after{left:17px;right:auto;top:26px;bottom:-26px;width:2px;height:auto}
 .chain li.running:not(:last-child)::after{background:repeating-linear-gradient(0deg,var(--amber) 0 6px,transparent 6px 12px);animation:none}
 .node{grid-template-columns:16px 22px minmax(0,1fr) auto;gap:0 8px;align-items:center;min-height:44px;padding:8px 10px;border-top:0;border-left:2px solid transparent}
 .node.sel-on{border-left-color:var(--amber)}
 .pad{margin:0}
 .n-id{display:none}
 .node .tag{margin:0}
 .fsum{flex:1 1 40%}
 #featlist{display:none}
 .flags:empty{display:none}
 .flags{flex:1 1 100%;order:-1}
}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation-duration:0s!important;transition:none!important}}
</style></head><body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true">
 <symbol id="i-check" viewBox="0 0 16 16"><path d="M3 8.5l3.2 3.2L13 5"/></symbol>
 <symbol id="i-x" viewBox="0 0 16 16"><path d="M4 4l8 8M12 4l-8 8"/></symbol>
 <symbol id="i-warn" viewBox="0 0 16 16"><path d="M8 2.2L1.6 13.5h12.8L8 2.2zM8 6.5v3.2M8 11.7v.1"/></symbol>
 <symbol id="i-play" viewBox="0 0 16 16"><path d="M5 3l8 5-8 5z"/></symbol>
 <symbol id="i-stop" viewBox="0 0 16 16"><rect x="3.5" y="3.5" width="9" height="9" rx="1"/></symbol>
 <symbol id="i-eye" viewBox="0 0 16 16"><path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="1.8"/></symbol>
 <symbol id="i-down" viewBox="0 0 16 16"><path d="M8 3v9M4 8.5L8 12.5l4-4"/></symbol>
 <symbol id="i-lock" viewBox="0 0 16 16"><rect x="3" y="7" width="10" height="7" rx="1"/><path d="M5.5 7V5a2.5 2.5 0 015 0v2"/></symbol>
 <symbol id="i-vol" viewBox="0 0 16 16"><ellipse cx="8" cy="4" rx="5.5" ry="2"/><path d="M2.5 4v8c0 1.1 2.5 2 5.5 2s5.5-.9 5.5-2V4M2.5 8c0 1.1 2.5 2 5.5 2s5.5-.9 5.5-2"/></symbol>
 <symbol id="i-gear" viewBox="0 0 16 16"><path d="M2 4.5h7M12.5 4.5H14M2 11.5h1.5M7 11.5h7"/><circle cx="10.8" cy="4.5" r="1.7"/><circle cx="5.2" cy="11.5" r="1.7"/></symbol>
</svg>

<header class="top">
 <div class="plate"><span class="model">N56</span><div><h1>Refract</h1><span data-i18n="sub"></span></div></div>
 <label class="tgt"><span class="lab" data-i18n="target"></span><span class="sel"><select id="target" autocomplete="off"></select></span></label>
 <label class="tgt"><span class="lab" data-i18n="lang"></span><span class="sel lang"><select id="lang" autocomplete="off"></select></span></label>
 <div class="readout" id="pill" data-s="idle"><i></i><b id="pilltext" role="status"></b><time id="pilltime">--:--</time></div>
 <button type="button" class="btn stop" id="stop" disabled><span class="ic"><svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-stop"></use></svg></span><span id="stoptext"></span></button>
</header>

<section class="chainbar" aria-labelledby="h-chain">
 <div class="ph"><h2 id="h-chain" data-i18n="chain"></h2><small data-i18n="chainHint"></small></div>
 <ol class="chain" id="chain"></ol>
</section>

<main class="bench">
 <section class="step" id="step" data-i18n-attr="aria-label:stepAria">
  <div class="notice" id="notice" hidden role="alert"><span class="ic"><svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-warn"></use></svg></span><div id="noticetext"></div><button type="button" id="noticex" data-i18n-attr="aria-label:closeNotice">×</button></div>
  <div id="stcard">
   <div class="sthead"><span class="stnum" id="stnum"></span><div><h2 id="sttitle"></h2><div class="stmeta" id="stmeta"></div></div></div>
   <p class="stnote" id="stnote"></p>
   <dl class="spec" id="stspec"></dl>
   <div id="alloc" hidden>
    <span class="lab" id="alloclab"></span>
    <div class="vform">
     <label class="field"><span id="allocSysLab"></span><span class="sel"><select id="allocSys" autocomplete="off"></select></span></label>
     <label class="field"><span id="allocDataLab"></span><span class="sel"><select id="allocData" autocomplete="off"></select></span></label>
     <label class="field"><span id="allocDpLab"></span><span class="sel"><select id="allocDp" autocomplete="off"></select></span></label>
    </div>
    <p class="hint" id="allocNote"></p>
   </div>
   <div id="bootpick" hidden>
    <span class="lab" id="bootpicklab"></span>
    <div class="bootlist" id="bootlist" role="radiogroup"></div>
    <div class="vrow"><span class="lab">LLB</span><span class="tag" id="llbBadge"></span><button type="button" class="btn sm" id="btnLlbStatus"></button><button type="button" class="btn sm" id="btnLlbDfu"></button><button type="button" class="btn sm" id="btnLlbRestore"></button></div>
    <p class="hint" id="llbHint"></p>
   </div>
   <div id="llbmode" hidden>
    <label class="field"><span data-i18n="llbMode.label"></span>
     <select id="llbmodesel" autocomplete="off">
      <option value="" data-i18n="llbMode.keep"></option>
      <option value="dfu" data-i18n="llbMode.dfu"></option>
      <option value="restore" data-i18n="llbMode.restore"></option>
     </select></label>
    <p class="hint" data-i18n="llbMode.hint"></p>
   </div>
   <button type="button" class="btn primary" id="run"></button>
  </div>
  <div class="combos">
   <span class="lab" data-i18n="combos"></span>
   <ul id="combos"></ul>
   <div class="diy" id="diy" hidden><div><b id="diyseq"></b><small id="diynote"></small></div>
    <button type="button" class="btn sm primary" id="diyrun" data-i18n="diy.run"></button>
    <button type="button" class="btn sm" id="diyclear" data-i18n="diy.clear"></button></div>
   <p class="hint" id="diytip" data-i18n="diy.tip"></p>
  </div>
 </section>

 <section class="console" id="logpanel" aria-labelledby="h-log">
  <div class="ph"><h2 id="h-log" data-i18n="console"></h2><small id="logcount"></small>
   <span class="end"><span id="queries" style="display:contents"></span><button type="button" class="btn sm" id="logcopy" data-i18n="copy"></button><button type="button" class="btn sm" id="logclear" data-i18n="clear" data-i18n-attr="title:clearTitle"></button></span></div>
  <div class="logwrap"><div id="log" role="log" aria-live="off" tabindex="0" data-i18n-attr="data-empty:logEmpty"></div>
   <button type="button" class="btn sm" id="jump" hidden><span class="ic"><svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-down"></use></svg></span><span data-i18n="jump"></span></button></div>
 </section>
</main>

<footer class="bar">
 <button type="button" class="fsum" id="fsum" data-i18n-attr="title:openOpts"><span class="lab">Features</span><b id="featcount"></b><span id="featlist"></span></button>
 <div class="flags" id="flags"></div>
 <label class="drysw"><input type="checkbox" role="switch" id="dry" autocomplete="off"><span class="sw"></span>dry-run</label>
 <button type="button" class="btn sm" id="openopts"><span class="ic"><svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-gear"></use></svg></span><span data-i18n="options"></span></button>
</footer>

<dialog class="drawer" id="drawer" aria-labelledby="h-opts"><div class="dw">
 <div class="dwh"><h2 id="h-opts" data-i18n="options"></h2><button type="button" class="btn sm" id="closeopts" data-i18n="close"></button></div>
 <div class="dwb">
  <section class="dws" aria-labelledby="h-volsec">
   <div class="ph"><h2 id="h-volsec" data-i18n="sys.section"></h2><span class="end"><button type="button" class="btn sm" id="openvol"><span class="ic"><svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-vol"></use></svg></span><span data-i18n="sysNav"></span></button></span></div>
   <p class="hint" id="volsum"></p>
  </section>
  <section class="dws" aria-labelledby="h-feat">
   <div class="ph"><h2 id="h-feat">Feature</h2><small id="featcount2"></small>
    <span class="end"><button type="button" class="btn sm" id="featdef" data-i18n="restore"></button><button type="button" class="btn sm" id="featall" data-i18n="selectAll"></button></span></div>
   <div class="chips" id="feats"></div>
   <p class="hint" id="featnone" data-i18n="featNone" hidden></p>
   <p class="hint" data-i18n="featHint"></p>
  </section>
  <section class="dws" id="jailbreaksection" aria-labelledby="h-jailbreak" hidden>
   <div class="ph"><h2 id="h-jailbreak" data-i18n="jbMode"></h2></div>
   <label class="field"><span data-i18n="jbMode"></span><select id="jailbreakmode" autocomplete="off" disabled>
    <option value="rootless" data-i18n="jbRootless"></option><option value="rootful" data-i18n="jbRootful"></option>
   </select></label>
   <p class="hint" data-i18n="jbHint"></p>
   <p class="hint" id="jailbreakwarning" data-i18n="jbPending" hidden></p>
  </section>
  <section class="dws" aria-labelledby="h-risk">
   <div class="ph"><h2 id="h-risk" data-i18n="risk"></h2></div>
   <label class="optrow"><span><b>allow-manual</b><em data-i18n="manualDesc"></em></span><input type="checkbox" role="switch" id="manual" autocomplete="off"><span class="sw"></span></label>
   <label class="optrow"><span><b data-i18n="recreateDataB"></b><em data-i18n="recreateDataBDesc"></em></span><input type="checkbox" role="switch" id="recreatedb" autocomplete="off"><span class="sw"></span></label>
   <label class="optrow"><span><b data-i18n="noid"></b><em data-i18n="noidDesc"></em></span><input type="checkbox" role="switch" id="noid" autocomplete="off"><span class="sw"></span></label>
  </section>
  <section class="dws" aria-labelledby="h-input">
   <div class="ph"><h2 id="h-input" data-i18n="input"></h2></div>
   <label class="field"><span>N66 IPSW</span><input type="text" id="n66ipsw" data-i18n-attr="placeholder:ipswPh" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></label>
   <label class="field"><span>J96 IPSW</span><input type="text" id="j96ipsw" data-i18n-attr="placeholder:ipswPh" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></label>
   <label class="field"><span data-i18n="bootargs"></span><input type="text" id="bootargs" data-i18n-attr="placeholder:bootargsPh" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></label>
   <p class="hint" id="bootargsHint"></p>
  </section>
 </div>
</div></dialog>

<dialog class="confirm" id="dlg" aria-labelledby="dlgtitle"><form method="dialog" class="dlg">
 <h3><span class="ic"><svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-warn"></use></svg></span><span id="dlgtitle"></span></h3>
 <p id="dlgnote"></p>
 <dl id="dlgrows"></dl>
 <menu><button class="btn" value="cancel" autofocus data-i18n="cancel"></button><button class="btn danger go" value="go" data-i18n="confirm"></button></menu>
</form></dialog>

<dialog class="confirm" id="pwdlg" data-sev="edit" aria-labelledby="pwtitle"><form method="dialog" class="dlg">
 <h3><span class="ic"><svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-lock"></use></svg></span><span id="pwtitle" data-i18n="pw.title"></span></h3>
 <p id="pwnote"></p>
 <label class="field"><span data-i18n="pw.label"></span><input type="password" id="pwinput" autocomplete="current-password"></label>
 <p class="pwerr" id="pwerr" data-i18n="pw.bad" role="alert" hidden></p>
 <menu><button class="btn" value="cancel" data-i18n="cancel"></button><button class="btn go" value="go" data-i18n="pw.go"></button></menu>
</form></dialog>

<dialog class="modal" id="vol" aria-labelledby="h-vol"><div class="dw">
 <div class="dwh"><div><h2 id="h-vol" data-v="title"></h2><small data-v="sub"></small></div><button type="button" class="btn sm" id="closevol" data-i18n="close"></button></div>
 <div class="dwb">
  <section class="dws"><div class="ph"><h2 data-v="gateTitle"></h2><span class="end"><button type="button" class="btn sm" id="btnIdentify" data-v="identify"></button></span></div>
   <p class="hint" id="vgatenote"></p></section>
  <section class="dws"><div class="ph"><h2 data-v="tSystems"></h2></div>
   <div class="tablewrap"><table class="vt"><thead><tr><th data-v="cId"></th><th data-v="cSlices"></th><th data-v="cConfig"></th><th data-v="cStatus"></th><th data-v="cAction"></th></tr></thead><tbody id="systems"></tbody></table></div>
   <p class="hint" data-v="sysHint"></p></section>
  <section class="dws" id="orphanbox" hidden><div class="ph"><h2 data-v="tOrphans"></h2></div>
   <div class="tablewrap"><table class="vt"><thead><tr><th data-v="cSystemVol"></th><th data-v="cDataVol"></th><th data-v="cAction"></th></tr></thead><tbody id="orphans"></tbody></table></div>
   <p class="hint" data-v="orphanHint"></p></section>
  <section class="dws"><div class="ph"><h2 data-v="tSlices"></h2></div>
   <div class="tablewrap"><table class="vt"><thead><tr><th data-v="cSlice"></th><th data-v="cVolume"></th><th data-v="cBelongs"></th><th data-v="cContent"></th><th data-v="cAction"></th></tr></thead><tbody id="slices"></tbody></table></div>
   <p class="hint" data-v="sliceHint"></p></section>
  <section class="dws"><div class="ph"><h2 data-v="tDevice"></h2><span class="end"><button type="button" class="btn sm" id="btnVerify" data-v="verify"></button><button type="button" class="btn sm" id="btnSnapshot" data-v="snapshot"></button><button type="button" class="btn sm" id="btnRebind" data-v="rebind"></button></span></div>
   <div class="vrow"><code id="deviceText"></code><span class="tag" id="donorBadge"></span></div>
   <p class="hint" data-v="deviceHint"></p></section>
 </div>
 <div class="vfoot"><span id="vmsg" role="status"></span><button type="button" class="btn sm" id="vol2console" data-v="toConsole"></button></div>
</div></dialog>

<script>
const STAGES=%STAGES%;
const I18N={
 "zh-CN":{
  sysNav:"系统与分区","sys.section":"系统","notice.volAuto":"正在进入 ramdisk 读取设备分区，读完回到这张卡片确认分区，再执行{stage}。","notice.volFail":"读取设备分区失败，见控制台。","notice.allocReady":"已读取设备分区：在卡片上确认 System/Data 分区后执行{stage}。","notice.needSys":"{stage} 作用于某个系统：先在顶部选一个系统，或选「新建」。","dlg.clean":"端到端会建卷并写入整个系统。设备上已有的其他系统不受影响，但所选分区上的内容会被清空。","sys.summary":"{id} · System s{sys} · Data s{data} · Data {dp}","sys.draft":"新建 iOS {v}：分区在执行写盘阶段时确认","sys.installed":"已装","sys.planned":"未装","sys.unverified":"待识别","sel.new":"新建 iOS {v}","sel.newGroup":"新建","spec.sys":"系统","alloc.title":"新系统 · iOS {v} 的分区","alloc.titleSys":"{id} 的分区（未装，可改）","alloc.sys":"System 分区","alloc.data":"Data 分区","alloc.dp":"Data 加密","alloc.new":"新建","alloc.s1":"覆盖原机 12（需要 donor 快照）","alloc.needIdentify":"执行时会先进入 ramdisk 读取设备分区，读完在这里确认。","alloc.same":"System 与 Data 不能是同一个分区。","alloc.s1note":"s1 上的原机 iOS 12 会被覆盖，需要先有 donor 快照。","alloc.planned":"已装之前都可以改。","alloc.noneDp":"Data 不加密：iCloud 备份等依赖内容保护的功能不可用。","btn.alloc":"确认分区并执行 {name}","btn.draftDry":"演练需要已有系统","boot.stale":"启动包过期","boot.none":"还没有装好的系统。","pw.title":"需要输入密码","pw.note":"「{what}」需要管理员权限。本界面不是用 sudo 启动的，请输入这台 Mac 的登录密码。密码只用来启动这一次，不会保存。","pw.label":"密码","pw.go":"确定","pw.bad":"密码不对，请重试。","notice.pwCancel":"已取消：{stage} 需要管理员密码。","llbMode.label":"装完后的开机方式","llbMode.keep":"保持现状（不改 LLB）","llbMode.dfu":"开机默认进 DFU（启动前自动重启）","llbMode.restore":"正常开机（回原机 iOS 12）","llbMode.hint":"在启动新系统之前、设备还在 ramdisk 时设置。默认进 DFU 时，启动阶段会自动重启设备并等它回到 DFU；正常开机则需要手动进 DFU 才能启动新系统。","dlg.llb":"开机方式","diy.run":"运行","diy.clear":"清空","diy.title":"自定义管线","diy.tip":"点流水线里阶段左上角的方块可以勾选，勾选的阶段按顺序组成自定义管线。","diy.hint":"自定义管线：按顺序依次执行，任何一步失败或停止就不再往下跑。","diy.progress":"自定义管线进行中：第 {n}/{total} 步","diy.padTip":"勾选加入自定义管线","notice.diyStop":"自定义管线在 {stage} 停止（第 {n}/{total} 步），后面的阶段没有执行。","notice.diyDone":"自定义管线 {seq} 全部完成。","notice.diyDraft":"新系统要先单独运行一个写盘阶段，在卡片上确认分区后，才能用自定义管线。",
  sub:"iPhone 6 Plus",lang:"语言",target:"系统",stop:"停止",stopping:"停止中…",
  chain:"启动链",chainHint:"节点状态只记录本次服务运行期间的结果，不代表设备实际状态",stepAria:"当前步骤",closeNotice:"关闭提示",
  combos:"一键组合",console:"控制台",copy:"复制",copied:"已复制",copyFail:"复制失败",clear:"清屏",clearTitle:"只清空显示，不影响后端缓冲",jump:"回到底部",logEmpty:"尚无输出。选中阶段并点击执行后，日志会显示在这里。",
  openOpts:"打开选项",options:"选项",close:"关闭",restore:"恢复默认",selectAll:"全选",featNone:"未选 feature：仅构建基础层。",featHint:"功能选择用于构建、自动构建启动和安装阶段，真实依赖自动补齐。",
  jbMode:"palera1n 布局",jbRootless:"rootless（推荐）",jbRootful:"rootful",jbHint:"iOS 15 及以上开启 palera1n 后可选；切换模式需重建启动包和 bootstrap。",jbPending:"此目标的 rootful 后端尚未实现：可选择或 dry-run，但禁止实际构建和写盘。",
  risk:"放宽检查",manualDesc:"执行标记为 manual 的 patch",recreateDataB:"自动重建 DataB",recreateDataBDesc:"清理失败时只重建 s5/DataB（会清空该卷）",noid:"不校验设备身份",noidDesc:"boot 时跳过身份检查",input:"输入与覆盖",dp:"Data 加密",dpDefaultEnc:"清单默认",ipswPh:"已导入 DMG 时可留空",bootargs:"boot-args",bootargsPh:"留空用清单默认",bootargsHint:"清单默认：{d}。启动时自动在前面加 rd=disk0s1s<System 分区>；要滚屏日志加 -v，要串口输出加 serial=3。",
  cancel:"取消",confirm:"确认执行",modified:"改",
  "tag.sudo":"写盘 · sudo","tag.edit":"写设备","tag.must":"刷机后必做","tag.opt":"可选",
  "result.run":"运行中","result.ok":"成功","result.dry":"演练通过（未实际执行）","result.fail":"失败","result.stop":"已停止","result.none":"本次未运行",
  "spec.effect":"影响","spec.need":"前置","spec.perm":"权限","spec.result":"结果",permText:"需要管理员权限：未用 sudo 启动本界面时，执行前会弹窗输入密码（dry-run 不需要）",
  "btn.running":"运行中 · {stage}","btn.offline":"本地服务断开","btn.loading":"加载 feature…","btn.dry":"演练 {name}","btn.run":"执行 {name}","boot.pick":"启动哪个系统","boot.native":"原机","boot.built":"已构建","boot.unbuilt":"未构建",
  "pill.idle":"空闲","pill.off":"与本地服务断开，重连中…","pill.dryRun":"演练中 · {stage}","pill.run":"运行中 · {stage}","pill.starting":"正在启动…","pill.stage":"阶段","pill.dryOk":"演练通过","pill.ok":"完成","pill.stop":"已停止","pill.fail":"失败","pill.end":"{status} · {stage} · 退出码 {code}",
  "log.gap":"… 更早的 {n} 行已从显示中移除","log.lines":"{n} 行",
  "feat.base":"仅基础层","feat.changed":"已改","feat.loading":"加载中…","feat.loadFail":"feature 加载失败。","feat.none":"该目标没有可选 feature。",flagNoid:"跳过身份校验",
  "dlg.stage":"阶段","dlg.target":"目标","dlg.manifest":"清单默认","dlg.on":"开","dlg.titleEdit":"确认写设备：{name}","dlg.titleWipe":"确认写盘：{name}",
  "dlg.noteEdit":"此阶段会改动设备（新建/修改卷或向系统卷写入文件、改卷 role）。确认设备{ready}。","dlg.noteWipe":"此阶段会写入设备存储（rootfs 全量流写会先清空目标卷）。确认设备{ready}，运行期间不要断开连接。",
  "ready.ramdisk":"已进 ramdisk","ready.dfu":"处于 DFU",
  "notice.sudo":"当前未以 root 启动，{stage} 未执行（写盘需 root；dry-run 不受此限）。请退出后用 sudo python3 gui.py 重新启动本界面。","notice.req":"请求失败：{msg}","notice.stop":"停止请求失败：{msg}",
  s:{
   init:{short:"初始化",note:"补齐 donor（checkra1n、apfsios14）和 IPSW 派生输入，已有的跳过。首次需联网，并把 IPSW 放进 ipsw/。",effect:"只写本地 donors/、ipsw/cache/，不碰设备",need:"无"},
   ramdisk:{short:"进 ramdisk",note:"DFU → gaster → SSH ramdisk 就绪",effect:"引导 SSH ramdisk，不写设备存储",need:"设备处于 DFU"},
   "extract-im4m":{short:"重提 IM4M",label:"重提 IM4M（刷机后）",note:"从 LLB 位置重提本机 IM4M，并备份原版 LLB。刷机后必须执行，否则组件可能无法通过校验。",effect:"只读设备，写入本地 state/IM4M.bin 和 state/llb/",need:"ramdisk 已就绪"},
   volumes:{short:"建系统卷",note:"按当前系统的记录准备 System / Data 卷：Data 删卷重建，缺的卷按记录的分区号新建，System 清空。",effect:"写设备：重建 Data、清空 System",need:"ramdisk 已就绪"},
   rootfs:{short:"写 rootfs",note:"清空目标 System 卷后把所选版本的 rootfs 流式写入，约 20–30 分钟。",effect:"写设备：清空目标卷后全量写入",need:"ramdisk 已就绪"},
   "patch-rootfs":{short:"施加 patch",label:"施加 rootfs patch",note:"向系统卷写入 overlay（含越狱与 Cydia），完成收尾并改卷 role。",effect:"写设备：写入文件、改卷 role",need:"ramdisk 已就绪"},
   build:{short:"构建启动镜像",note:"iBSS / iBEC / DT / TC / KC → img4",effect:"只写本地 build 目录",need:"首次构建需设备处于 DFU（解密 iBSS、iBEC）"},
   boot:{short:"启动系统",note:"在下面选要启动的系统，经 DFU 发送启动链；缺组件时先 build。",effect:"向设备发送启动链，不写设备存储",need:"设备处于 DFU"},
   all:{short:"端到端",note:"init（缺 iBSS/iBEC 时顺带解密）+ ramdisk + extract-im4m + volumes + rootfs + patch-rootfs + build + boot",effect:"写设备：清空目标卷后全量写入",need:"设备处于 DFU；所选系统的分区已确认（新系统在卡片上确认）"},
   status:{short:"查看卷 role",note:"各卷 apfs_role · 需 ramdisk"},
   list:{short:"列出选挂",note:"当前选挂的 patch"}
  }
 },
 "en":{
  sysNav:"Systems and partitions","sys.section":"System","notice.volAuto":"Entering ramdisk to read the device partitions. When done, confirm the partitions on this card, then run {stage}.","notice.volFail":"Reading the device partitions failed. See the console.","notice.allocReady":"Device partitions read: confirm the System/Data partitions on the card, then run {stage}.","notice.needSys":"{stage} works on a system: pick one in the top menu, or pick “New”.","dlg.clean":"End to end creates the volumes and writes the whole system. Other systems on the device are untouched, but the content of the chosen partitions is erased.","sys.summary":"{id} · System s{sys} · Data s{data} · Data {dp}","sys.draft":"New iOS {v}: partitions are confirmed when a disk-writing stage runs","sys.installed":"installed","sys.planned":"not installed","sys.unverified":"Not verified","sel.new":"New iOS {v}","sel.newGroup":"New","spec.sys":"System","alloc.title":"Partitions for new iOS {v}","alloc.titleSys":"Partitions of {id} (not installed, editable)","alloc.sys":"System partition","alloc.data":"Data partition","alloc.dp":"Data encryption","alloc.new":"new","alloc.s1":"overwrite stock iOS 12 (needs donor snapshot)","alloc.needIdentify":"Running first enters ramdisk to read the device partitions; confirm them here afterwards.","alloc.same":"System and Data must be different partitions.","alloc.s1note":"The stock iOS 12 on s1 will be overwritten; a donor snapshot is required first.","alloc.planned":"Editable until installed.","alloc.noneDp":"Data unencrypted: features that need content protection, such as iCloud backup, will not work.","btn.alloc":"Confirm partitions and run {name}","btn.draftDry":"Dry run needs an existing system","boot.stale":"boot chain outdated","boot.none":"No installed system yet.","pw.title":"Password required","pw.note":"\"{what}\" needs administrator rights. This UI was not started with sudo, so enter the login password for this Mac. It is used only to start this run and is not stored.","pw.label":"Password","pw.go":"OK","pw.bad":"Incorrect password. Try again.","notice.pwCancel":"Cancelled: {stage} needs the administrator password.","llbMode.label":"Power-on behavior after install","llbMode.keep":"Keep as is (LLB unchanged)","llbMode.dfu":"Start in DFU by default (auto reboot before booting)","llbMode.restore":"Normal boot (back to stock iOS 12)","llbMode.hint":"Applied before booting the new system, while the device is still in ramdisk. With DFU by default, the boot stage reboots the device and waits for DFU automatically; with normal boot you must enter DFU by hand to boot the new system.","dlg.llb":"Power-on","diy.run":"Run","diy.clear":"Clear","diy.title":"Custom pipeline","diy.tip":"Click the square at the top left of a pipeline stage to tick it; ticked stages form a custom pipeline in order.","diy.hint":"Custom pipeline: runs in order and stops at the first stage that fails or is stopped.","diy.progress":"Custom pipeline running: step {n}/{total}","diy.padTip":"Tick to add to the custom pipeline","notice.diyStop":"Custom pipeline stopped at {stage} (step {n}/{total}); the remaining stages were not run.","notice.diyDone":"Custom pipeline {seq} finished.","notice.diyDraft":"For a new system, run one disk-writing stage on its own and confirm the partitions on the card before using a custom pipeline.",
  sub:"iPhone 6 Plus",lang:"Language",target:"System",stop:"Stop",stopping:"Stopping…",
  chain:"Boot chain",chainHint:"Node status only reflects results from this server session, not the actual device state",stepAria:"Current step",closeNotice:"Dismiss notice",
  combos:"Combos",console:"Console",copy:"Copy",copied:"Copied",copyFail:"Copy failed",clear:"Clear",clearTitle:"Clears the display only, not the server buffer",jump:"Back to bottom",logEmpty:"No output yet. Select a stage and run it to see logs here.",
  openOpts:"Open options",options:"Options",close:"Close",restore:"Restore defaults",selectAll:"Select all",featNone:"No features selected: only the base layer is built.",featHint:"Feature selection applies to the build, auto-build boot and install stages. Real dependencies are added automatically.",
  jbMode:"palera1n layout",jbRootless:"rootless (recommended)",jbRootful:"rootful",jbHint:"Available with palera1n on iOS 15+. Changing layout requires rebuilding boot artifacts and bootstrap.",jbPending:"Rootful is not implemented for this target: selection/dry-run is available, real builds and device writes are blocked.",
  risk:"Relaxed checks",manualDesc:"Run patches marked as manual",recreateDataB:"Recreate DataB",recreateDataBDesc:"If cleanup fails, recreate only s5/DataB (erases it)",noid:"Skip device identity check",noidDesc:"Skips the identity check during boot",input:"Inputs and overrides",dp:"Data encryption",dpDefaultEnc:"Manifest default",ipswPh:"Optional if the DMG is already imported",bootargs:"boot-args",bootargsPh:"Leave empty for the manifest default",bootargsHint:"Manifest default: {d}. rd=disk0s1s<System slice> is prepended at boot; add -v for verbose boot, serial=3 for serial output.",
  cancel:"Cancel",confirm:"Run",modified:"edited",
  "tag.sudo":"Writes · sudo","tag.edit":"Writes device","tag.must":"Required after restore","tag.opt":"Optional",
  "result.run":"Running","result.ok":"Succeeded","result.dry":"Dry run passed (nothing executed)","result.fail":"Failed","result.stop":"Stopped","result.none":"Not run this session",
  "spec.effect":"Effect","spec.need":"Requires","spec.perm":"Permission","spec.result":"Result",permText:"Needs administrator rights: if this UI was not started with sudo, you will be asked for your password before it runs (not needed for dry-run)",
  "btn.running":"Running · {stage}","btn.offline":"Local server disconnected","btn.loading":"Loading features…","btn.dry":"Dry run: {name}","btn.run":"Run: {name}","boot.pick":"System to boot","boot.native":"stock","boot.built":"built","boot.unbuilt":"not built",
  "pill.idle":"Idle","pill.off":"Disconnected from local server, reconnecting…","pill.dryRun":"Dry run · {stage}","pill.run":"Running · {stage}","pill.starting":"Starting…","pill.stage":"Stage","pill.dryOk":"Dry run passed","pill.ok":"Done","pill.stop":"Stopped","pill.fail":"Failed","pill.end":"{status} · {stage} · exit code {code}",
  "log.gap":"… {n} earlier lines removed from the display","log.lines":"{n} lines",
  "feat.base":"Base layer only","feat.changed":"edited","feat.loading":"Loading…","feat.loadFail":"Failed to load features.","feat.none":"This target has no optional features.",flagNoid:"Identity check skipped",
  "dlg.stage":"Stage","dlg.target":"Target","dlg.manifest":"Manifest default","dlg.on":"On","dlg.titleEdit":"Confirm device write: {name}","dlg.titleWipe":"Confirm disk write: {name}",
  "dlg.noteEdit":"This stage changes the device: it creates or modifies volumes, or writes files to the second-system volumes and changes volume roles. Make sure the device {ready}.","dlg.noteWipe":"This stage writes to device storage, and the full rootfs stream wipes the target volume first. Make sure the device {ready}, and stay connected while it runs.",
  "ready.ramdisk":"is in ramdisk","ready.dfu":"is in DFU",
  "notice.sudo":"This server is not running as root, so {stage} did not run. Disk writes need root; dry-run does not. Quit and restart this UI with sudo python3 gui.py.","notice.req":"Request failed: {msg}","notice.stop":"Stop request failed: {msg}",
  s:{
   init:{short:"Initialize",note:"Prepares donors (checkra1n, apfsios14) and IPSW-derived inputs, skipping what already exists. First run needs network access and the IPSWs in ipsw/.",effect:"Writes only local donors/ and ipsw/cache/; does not touch the device",need:"Nothing"},
   ramdisk:{short:"Enter ramdisk",note:"DFU → gaster → SSH ramdisk ready",effect:"Boots the SSH ramdisk without writing device storage",need:"Device in DFU"},
   "extract-im4m":{short:"Re-extract IM4M",label:"Re-extract IM4M (after restore)",note:"Re-extracts this device's IM4M from the LLB area and backs up the stock LLB. Required after a restore, or components may fail validation.",effect:"Reads the device and writes local state/IM4M.bin and state/llb/",need:"Ramdisk ready"},
   volumes:{short:"Create volumes",label:"Create System/Data volumes",note:"Prepares the current system's System and Data volumes from its record: Data is recreated, missing volumes are created at the recorded partition numbers, and System is erased.",effect:"Writes device: recreates Data, erases System",need:"Ramdisk ready"},
   rootfs:{short:"Write rootfs",note:"Wipes the target System volume, then streams the selected version's rootfs. Takes about 20–30 minutes.",effect:"Writes device: wipes the target volume, then writes everything",need:"Ramdisk ready"},
   "patch-rootfs":{short:"Apply patches",label:"Apply rootfs patches",note:"Writes overlays (including the jailbreak and Cydia) to the second-system volumes, finishes setup and changes volume roles.",effect:"Writes device: writes files and changes volume roles",need:"Ramdisk ready"},
   build:{short:"Build images",label:"Build boot images",note:"iBSS / iBEC / DT / TC / KC → img4",effect:"Writes the local build directory only",need:"First build needs the device in DFU (to decrypt iBSS and iBEC)"},
   boot:{short:"Boot system",note:"Pick the system below; sends its boot chain through DFU, building first if components are missing.",effect:"Sends the boot chain without writing device storage",need:"Device in DFU"},
   all:{short:"End to end",note:"init (also decrypts iBSS/iBEC if missing) + ramdisk + extract-im4m + volumes + rootfs + patch-rootfs + build + boot",effect:"Writes device: wipes the target volume, then writes everything",need:"Device in DFU; the selected system's partitions are confirmed (for a new system, on the card)"},
   status:{short:"Volume roles",note:"apfs_role of each volume · needs ramdisk"},
   list:{short:"List selection",note:"Currently selected patches"}
  }
 },
 "zh-TW":{
  sysNav:"系統與分區","sys.section":"系統","notice.volAuto":"正在進入 ramdisk 讀取裝置分區，讀完回到這張卡片確認分區，再執行{stage}。","notice.volFail":"讀取裝置分區失敗，見主控台。","notice.allocReady":"已讀取裝置分區：在卡片上確認 System/Data 分區後執行{stage}。","notice.needSys":"{stage} 作用於某個系統：先在頂部選一個系統，或選「新建」。","dlg.clean":"端到端會建卷並寫入整個系統。裝置上已有的其他系統不受影響，但所選分區上的內容會被清空。","sys.summary":"{id} · System s{sys} · Data s{data} · Data {dp}","sys.draft":"新建 iOS {v}：分區在執行寫入磁碟的階段時確認","sys.installed":"已安裝","sys.planned":"未安裝","sys.unverified":"待辨識","sel.new":"新建 iOS {v}","sel.newGroup":"新建","spec.sys":"系統","alloc.title":"新系統 · iOS {v} 的分區","alloc.titleSys":"{id} 的分區（未安裝，可改）","alloc.sys":"System 分區","alloc.data":"Data 分區","alloc.dp":"Data 加密","alloc.new":"新建","alloc.s1":"覆寫原機 12（需要 donor 快照）","alloc.needIdentify":"執行時會先進入 ramdisk 讀取裝置分區，讀完在這裡確認。","alloc.same":"System 與 Data 不能是同一個分區。","alloc.s1note":"s1 上的原機 iOS 12 會被覆寫，需要先有 donor 快照。","alloc.planned":"安裝之前都可以改。","alloc.noneDp":"Data 不加密：iCloud 備份等依賴內容保護的功能無法使用。","btn.alloc":"確認分區並執行 {name}","btn.draftDry":"演練需要已有系統","boot.stale":"啟動包過期","boot.none":"還沒有安裝好的系統。","pw.title":"需要輸入密碼","pw.note":"「{what}」需要管理員權限。本介面不是用 sudo 啟動的，請輸入這台 Mac 的登入密碼。密碼只用來啟動這一次，不會儲存。","pw.label":"密碼","pw.go":"確定","pw.bad":"密碼不正確，請重試。","notice.pwCancel":"已取消：{stage} 需要管理員密碼。","llbMode.label":"安裝後的開機方式","llbMode.keep":"保持現狀（不改 LLB）","llbMode.dfu":"開機預設進 DFU（啟動前自動重新開機）","llbMode.restore":"正常開機（回原機 iOS 12）","llbMode.hint":"在啟動新系統之前、裝置仍在 ramdisk 時設定。預設進 DFU 時，啟動階段會自動重新開機並等它回到 DFU；正常開機則需要手動進 DFU 才能啟動新系統。","dlg.llb":"開機方式","diy.run":"執行","diy.clear":"清空","diy.title":"自訂管線","diy.tip":"點流水線裡階段左上角的方塊即可勾選，勾選的階段依順序組成自訂管線。","diy.hint":"自訂管線：依序執行，任何一步失敗或停止就不再往下執行。","diy.progress":"自訂管線進行中：第 {n}/{total} 步","diy.padTip":"勾選加入自訂管線","notice.diyStop":"自訂管線在 {stage} 停止（第 {n}/{total} 步），後面的階段沒有執行。","notice.diyDone":"自訂管線 {seq} 全部完成。","notice.diyDraft":"新系統要先單獨執行一個寫入磁碟的階段，在卡片上確認分區後，才能使用自訂管線。",
  sub:"iPhone 6 Plus",lang:"語言",target:"系統",stop:"停止",stopping:"停止中…",
  chain:"啟動鏈",chainHint:"節點狀態只記錄本次服務執行期間的結果，不代表裝置實際狀態",stepAria:"目前步驟",closeNotice:"關閉提示",
  combos:"一鍵組合",console:"主控台",copy:"複製",copied:"已複製",copyFail:"複製失敗",clear:"清除",clearTitle:"只清除顯示，不影響後端緩衝",jump:"回到底部",logEmpty:"尚無輸出。選取階段並點擊執行後，日誌會顯示在這裡。",
  openOpts:"開啟選項",options:"選項",close:"關閉",restore:"恢復預設",selectAll:"全選",featNone:"未選 feature：僅建置基礎層。",featHint:"功能選擇用於建置、自動建置啟動和安裝階段，實際相依項目自動補齊。",
  jbMode:"palera1n 佈局",jbRootless:"rootless（建議）",jbRootful:"rootful",jbHint:"iOS 15 以上啟用 palera1n 後可選；切換模式需重建啟動包與 bootstrap。",jbPending:"此目標的 rootful 後端尚未實作：可選擇或 dry-run，但禁止實際建置與寫入。",
  risk:"放寬檢查",manualDesc:"執行標記為 manual 的 patch",recreateDataB:"自動重建 DataB",recreateDataBDesc:"清理失敗時只重建 s5/DataB（會清空該卷）",noid:"不驗證裝置身分",noidDesc:"boot 時略過身分檢查",input:"輸入與覆蓋",dp:"Data 加密",dpDefaultEnc:"清單預設",ipswPh:"已匯入 DMG 時可留空",bootargs:"boot-args",bootargsPh:"留空使用清單預設",bootargsHint:"清單預設：{d}。啟動時自動在前面加上 rd=disk0s1s<System 分割區>；要捲動日誌加 -v，要序列埠輸出加 serial=3。",
  cancel:"取消",confirm:"確認執行",modified:"改",
  "tag.sudo":"寫入磁碟 · sudo","tag.edit":"寫入裝置","tag.must":"刷機後必做","tag.opt":"選用",
  "result.run":"執行中","result.ok":"成功","result.dry":"演練通過（未實際執行）","result.fail":"失敗","result.stop":"已停止","result.none":"本次未執行",
  "spec.effect":"影響","spec.need":"前置","spec.perm":"權限","spec.result":"結果",permText:"需要管理員權限：未用 sudo 啟動本介面時，執行前會彈窗輸入密碼（dry-run 不需要）",
  "btn.running":"執行中 · {stage}","btn.offline":"本機服務已中斷","btn.loading":"載入 feature…","btn.dry":"演練 {name}","btn.run":"執行 {name}","boot.pick":"啟動哪個系統","boot.native":"原機","boot.built":"已建置","boot.unbuilt":"未建置",
  "pill.idle":"閒置","pill.off":"與本機服務中斷，重新連線中…","pill.dryRun":"演練中 · {stage}","pill.run":"執行中 · {stage}","pill.starting":"正在啟動…","pill.stage":"階段","pill.dryOk":"演練通過","pill.ok":"完成","pill.stop":"已停止","pill.fail":"失敗","pill.end":"{status} · {stage} · 結束代碼 {code}",
  "log.gap":"… 更早的 {n} 行已從顯示中移除","log.lines":"{n} 行",
  "feat.base":"僅基礎層","feat.changed":"已改","feat.loading":"載入中…","feat.loadFail":"feature 載入失敗。","feat.none":"此目標沒有可選 feature。",flagNoid:"略過身分驗證",
  "dlg.stage":"階段","dlg.target":"目標","dlg.manifest":"清單預設","dlg.on":"開","dlg.titleEdit":"確認寫入裝置：{name}","dlg.titleWipe":"確認寫入磁碟：{name}",
  "dlg.noteEdit":"此階段會變更裝置（新建/修改磁碟區或向系統磁碟區寫入檔案、變更磁碟區 role）。請確認裝置{ready}。","dlg.noteWipe":"此階段會寫入裝置儲存空間（rootfs 全量串流寫入會先清空目標磁碟區）。請確認裝置{ready}，執行期間不要中斷連線。",
  "ready.ramdisk":"已進入 ramdisk","ready.dfu":"處於 DFU",
  "notice.sudo":"目前未以 root 啟動，{stage} 未執行（寫入磁碟需要 root；dry-run 不受此限）。請結束後用 sudo python3 gui.py 重新啟動本介面。","notice.req":"請求失敗：{msg}","notice.stop":"停止請求失敗：{msg}",
  s:{
   init:{short:"初始化",note:"補齊 donor（checkra1n、apfsios14）和 IPSW 衍生輸入，已有的會跳過。首次需連網，並把 IPSW 放進 ipsw/。",effect:"只寫入本機 donors/、ipsw/cache/，不碰裝置",need:"無"},
   ramdisk:{short:"進入 ramdisk",note:"DFU → gaster → SSH ramdisk 就緒",effect:"引導 SSH ramdisk，不寫入裝置儲存空間",need:"裝置處於 DFU"},
   "extract-im4m":{short:"重新提取 IM4M",label:"重新提取 IM4M（刷機後）",note:"從 LLB 位置重新提取本機 IM4M，並備份原版 LLB。刷機後必須執行，否則元件可能無法通過驗證。",effect:"唯讀裝置，寫入本機 state/IM4M.bin 和 state/llb/",need:"ramdisk 已就緒"},
   volumes:{short:"建立系統磁碟區",label:"建立 System/Data 磁碟區",note:"依目前系統的記錄準備 System / Data 磁碟區：Data 刪除重建，缺少的磁碟區依記錄的分區號新建，System 清空。",effect:"寫入裝置：重建 Data、清空 System",need:"ramdisk 已就緒"},
   rootfs:{short:"寫入 rootfs",note:"清空目標 System 磁碟區後把所選版本的 rootfs 串流寫入，約 20–30 分鐘。",effect:"寫入裝置：清空目標磁碟區後全量寫入",need:"ramdisk 已就緒"},
   "patch-rootfs":{short:"套用 patch",label:"套用 rootfs patch",note:"向系統磁碟區寫入 overlay（含越獄與 Cydia），完成收尾並變更磁碟區 role。",effect:"寫入裝置：寫入檔案、變更磁碟區 role",need:"ramdisk 已就緒"},
   build:{short:"建置啟動映像",note:"iBSS / iBEC / DT / TC / KC → img4",effect:"只寫入本機 build 目錄",need:"首次建置需裝置處於 DFU（解密 iBSS、iBEC）"},
   boot:{short:"啟動系統",note:"在下方選擇要啟動的系統，經 DFU 傳送啟動鏈；缺元件時先 build。",effect:"向裝置傳送啟動鏈，不寫入裝置儲存空間",need:"裝置處於 DFU"},
   all:{short:"端到端",note:"init（缺 iBSS/iBEC 時順帶解密）+ ramdisk + extract-im4m + volumes + rootfs + patch-rootfs + build + boot",effect:"寫入裝置：清空目標磁碟區後全量寫入",need:"裝置處於 DFU；所選系統的分區已確認（新系統在卡片上確認）"},
   status:{short:"查看磁碟區 role",note:"各磁碟區 apfs_role · 需要 ramdisk"},
   list:{short:"列出選取項目",note:"目前選取的 patch"}
  }
 },
 "ja":{
  sysNav:"システムとパーティション","sys.section":"システム","notice.volAuto":"ramdisk に入ってデバイスのパーティションを読み取っています。終わったらこのカードでパーティションを確定し、{stage}を実行します。","notice.volFail":"パーティションの読み取りに失敗しました。コンソールを確認してください。","notice.allocReady":"パーティションを読み取りました：カードで System/Data パーティションを確定してから{stage}を実行します。","notice.needSys":"{stage} はシステムに対して実行します。上部のメニューでシステムを選ぶか、「新規」を選んでください。","dlg.clean":"エンドツーエンドはボリュームを作成し、システム全体を書き込みます。デバイス上の他のシステムには影響しませんが、選んだパーティションの内容は消去されます。","sys.summary":"{id} · System s{sys} · Data s{data} · Data {dp}","sys.draft":"新規 iOS {v}：パーティションは書き込みステージの実行時に確定します","sys.installed":"インストール済み","sys.planned":"未インストール","sys.unverified":"未確認","sel.new":"新規 iOS {v}","sel.newGroup":"新規","spec.sys":"システム","alloc.title":"新しい iOS {v} のパーティション","alloc.titleSys":"{id} のパーティション（未インストール、変更可）","alloc.sys":"System パーティション","alloc.data":"Data パーティション","alloc.dp":"Data の暗号化","alloc.new":"新規","alloc.s1":"純正 iOS 12 を上書き（donor スナップショットが必要）","alloc.needIdentify":"実行するとまず ramdisk に入ってパーティションを読み取り、その後ここで確定します。","alloc.same":"System と Data は別のパーティションにしてください。","alloc.s1note":"s1 の純正 iOS 12 は上書きされます。先に donor スナップショットが必要です。","alloc.planned":"インストールするまで変更できます。","alloc.noneDp":"Data を暗号化しません：iCloud バックアップなど、コンテンツ保護が必要な機能は使えません。","btn.alloc":"パーティションを確定して{name}","btn.draftDry":"ドライランには既存のシステムが必要です","boot.stale":"ブートチェーンが古い","boot.none":"インストール済みのシステムはまだありません。","pw.title":"パスワードが必要です","pw.note":"「{what}」には管理者権限が必要です。この画面は sudo で起動されていないため、この Mac のログインパスワードを入力してください。パスワードは今回の起動にだけ使い、保存しません。","pw.label":"パスワード","pw.go":"OK","pw.bad":"パスワードが違います。もう一度入力してください。","notice.pwCancel":"キャンセルしました：{stage} には管理者パスワードが必要です。","llbMode.label":"インストール後の起動方法","llbMode.keep":"現状のまま（LLB を変更しない）","llbMode.dfu":"既定で DFU に入る（起動前に自動再起動）","llbMode.restore":"通常起動（純正 iOS 12 に戻す）","llbMode.hint":"新しいシステムを起動する前、デバイスがまだ ramdisk にある間に設定します。既定で DFU の場合、起動ステージがデバイスを再起動して DFU に戻るのを自動で待ちます。通常起動の場合は、新しいシステムを起動するには手動で DFU に入る必要があります。","dlg.llb":"起動方法","diy.run":"実行","diy.clear":"クリア","diy.title":"カスタムパイプライン","diy.tip":"パイプラインの各ステージ左上の四角をクリックするとチェックでき、チェックしたステージが順にカスタムパイプラインになります。","diy.hint":"カスタムパイプライン：順に実行し、失敗または停止したステージで止まります。","diy.progress":"カスタムパイプライン実行中：{n}/{total} ステップ目","diy.padTip":"カスタムパイプラインに追加","notice.diyStop":"カスタムパイプラインは {stage} で停止しました（{n}/{total} ステップ目）。残りのステージは実行していません。","notice.diyDone":"カスタムパイプライン {seq} がすべて完了しました。","notice.diyDraft":"新しいシステムは、まず書き込みステージを単独で実行してカードでパーティションを確定してから、カスタムパイプラインを使ってください。",
  sub:"iPhone 6 Plus",lang:"言語",target:"システム",stop:"停止",stopping:"停止中…",
  chain:"ブートチェーン",chainHint:"ノードの状態はこのサーバー実行中の結果のみで、デバイスの実際の状態ではありません",stepAria:"現在のステップ",closeNotice:"通知を閉じる",
  combos:"ワンクリック",console:"コンソール",copy:"コピー",copied:"コピーしました",copyFail:"コピー失敗",clear:"クリア",clearTitle:"表示のみクリアし、サーバーのバッファには影響しません",jump:"一番下へ",logEmpty:"出力はまだありません。ステージを選択して実行すると、ここにログが表示されます。",
  openOpts:"オプションを開く",options:"オプション",close:"閉じる",restore:"デフォルトに戻す",selectAll:"すべて選択",featNone:"feature 未選択：ベースレイヤーのみビルドします。",featHint:"機能の選択はビルド、自動ビルド起動、インストールの各ステージに適用され、依存関係は自動で補完されます。",
  jbMode:"palera1n レイアウト",jbRootless:"rootless（推奨）",jbRootful:"rootful",jbHint:"iOS 15 以降で palera1n を有効にすると選択できます。変更時は起動ファイルと bootstrap の再ビルドが必要です。",jbPending:"このターゲットの rootful バックエンドは未実装です。選択と dry-run は可能ですが、実ビルドと書き込みは拒否されます。",
  risk:"チェックの緩和",manualDesc:"manual と指定された patch を実行",recreateDataB:"DataB を自動再作成",recreateDataBDesc:"クリーンアップ失敗時に s5/DataB のみ再作成（内容は消去）",noid:"デバイス ID を検証しない",noidDesc:"boot 時に ID チェックをスキップ",input:"入力と上書き",dp:"Data 暗号化",dpDefaultEnc:"マニフェスト既定",ipswPh:"DMG をインポート済みなら空欄可",bootargs:"boot-args",bootargsPh:"空欄でマニフェスト既定を使用",bootargsHint:"マニフェスト既定：{d}。起動時に rd=disk0s1s<System スライス> が先頭に付きます。詳細ログは -v、シリアル出力は serial=3 を追加。",
  cancel:"キャンセル",confirm:"実行する",modified:"変更",
  "tag.sudo":"書き込み · sudo","tag.edit":"デバイス書き込み","tag.must":"復元後に必須","tag.opt":"任意",
  "result.run":"実行中","result.ok":"成功","result.dry":"ドライラン成功（実行なし）","result.fail":"失敗","result.stop":"停止しました","result.none":"今回は未実行",
  "spec.effect":"影響","spec.need":"前提","spec.perm":"権限","spec.result":"結果",permText:"管理者権限が必要：この画面を sudo で起動していない場合は、実行前にパスワードの入力を求めます（dry-run では不要）",
  "btn.running":"実行中 · {stage}","btn.offline":"ローカルサーバーから切断","btn.loading":"feature を読み込み中…","btn.dry":"ドライラン：{name}","btn.run":"実行：{name}","boot.pick":"起動するシステム","boot.native":"純正","boot.built":"ビルド済み","boot.unbuilt":"未ビルド",
  "pill.idle":"待機中","pill.off":"ローカルサーバーから切断、再接続中…","pill.dryRun":"ドライラン中 · {stage}","pill.run":"実行中 · {stage}","pill.starting":"起動中…","pill.stage":"ステージ","pill.dryOk":"ドライラン成功","pill.ok":"完了","pill.stop":"停止しました","pill.fail":"失敗","pill.end":"{status} · {stage} · 終了コード {code}",
  "log.gap":"… 以前の {n} 行を表示から削除しました","log.lines":"{n} 行",
  "feat.base":"ベースレイヤーのみ","feat.changed":"変更あり","feat.loading":"読み込み中…","feat.loadFail":"feature の読み込みに失敗しました。","feat.none":"このターゲットに選択可能な feature はありません。",flagNoid:"ID 検証をスキップ",
  "dlg.stage":"ステージ","dlg.target":"ターゲット","dlg.manifest":"マニフェスト既定","dlg.on":"オン","dlg.titleEdit":"デバイス書き込みの確認：{name}","dlg.titleWipe":"ディスク書き込みの確認：{name}",
  "dlg.noteEdit":"このステージはデバイスを変更します（ボリュームの作成・変更、ボリュームへのファイル書き込み、ボリューム role の変更）。デバイスが{ready}ことを確認してください。","dlg.noteWipe":"このステージはデバイスのストレージに書き込みます（rootfs の全量書き込みでは先にターゲットボリュームを消去します）。デバイスが{ready}ことを確認し、実行中は接続を切らないでください。",
  "ready.ramdisk":"ramdisk に入っている","ready.dfu":"DFU 状態である",
  "notice.sudo":"root で起動していないため、{stage} は実行されませんでした（書き込みには root が必要です。dry-run は対象外です）。終了して sudo python3 gui.py で再起動してください。","notice.req":"リクエスト失敗：{msg}","notice.stop":"停止リクエスト失敗：{msg}",
  s:{
   init:{short:"初期化",note:"donor（checkra1n、apfsios14）と IPSW 由来の入力を用意します。既にあるものはスキップ。初回はネット接続と ipsw/ への IPSW 配置が必要です。",effect:"ローカルの donors/ と ipsw/cache/ のみ書き込み、デバイスには触れません",need:"なし"},
   ramdisk:{short:"ramdisk に入る",note:"DFU → gaster → SSH ramdisk 準備完了",effect:"SSH ramdisk を起動。デバイスのストレージには書き込みません",need:"デバイスが DFU 状態"},
   "extract-im4m":{short:"IM4M を再抽出",label:"IM4M を再抽出（復元後）",note:"LLB 領域からこのデバイスの IM4M を再抽出し、純正 LLB をバックアップします。復元後は必須で、実行しないとコンポーネントが検証を通らない場合があります。",effect:"デバイスは読み取りのみ。ローカルの state/IM4M.bin と state/llb/ に書き込みます",need:"ramdisk 準備完了"},
   volumes:{short:"ボリュームを作成",label:"System/Data ボリュームを作成",note:"現在のシステムの記録に従って System / Data ボリュームを準備します。Data は作り直し、足りないボリュームは記録のパーティション番号で作成し、System は消去します。",effect:"デバイス書き込み：Data を作り直し、System を消去",need:"ramdisk 準備完了"},
   rootfs:{short:"rootfs を書き込み",note:"ターゲットの System ボリュームを消去し、選択したバージョンの rootfs をストリーム書き込みします。約 20〜30 分かかります。",effect:"デバイス書き込み：ターゲットボリュームを消去して全量書き込み",need:"ramdisk 準備完了"},
   "patch-rootfs":{short:"patch を適用",label:"rootfs patch を適用",note:"ボリュームに overlay（脱獄と Cydia を含む）を書き込み、仕上げを行ってボリューム role を変更します。",effect:"デバイス書き込み：ファイル書き込み、ボリューム role の変更",need:"ramdisk 準備完了"},
   build:{short:"イメージをビルド",label:"ブートイメージをビルド",note:"iBSS / iBEC / DT / TC / KC → img4",effect:"ローカルの build ディレクトリのみ書き込み",need:"初回ビルドではデバイスを DFU にする必要があります（iBSS、iBEC の復号）"},
   boot:{short:"システムを起動",note:"下で起動するシステムを選び、DFU 経由でブートチェーンを送信します。コンポーネントが不足していれば先に build します。",effect:"ブートチェーンを送信。デバイスのストレージには書き込みません",need:"デバイスが DFU 状態"},
   all:{short:"エンドツーエンド",note:"init（iBSS/iBEC がなければ復号も）+ ramdisk + extract-im4m + volumes + rootfs + patch-rootfs + build + boot を実行",effect:"デバイス書き込み：ターゲットボリュームを消去して全量書き込み",need:"デバイスが DFU 状態で、選んだシステムのパーティションが確定済み（新規システムはカード上で確定）"},
   status:{short:"ボリューム role",note:"各ボリュームの apfs_role · ramdisk が必要"},
   list:{short:"選択を一覧表示",note:"現在選択中の patch"}
  }
 }
};
const LANGS=[["zh-CN","简体中文"],["en","English"],["zh-TW","繁體中文"],["ja","日本語"]];
function detectLang(){
 try{const s=localStorage.getItem('n56-lang');if(I18N[s])return s}catch(e){}
 for(const l of navigator.languages||[navigator.language]){
  const x=(l||'').toLowerCase();
  if(/^zh-(tw|hk|mo|hant)/.test(x))return 'zh-TW';
  if(x.startsWith('zh'))return 'zh-CN';
  if(x.startsWith('ja'))return 'ja';
  if(x.startsWith('en'))return 'en';
 }
 return 'en';
}
let lang=detectLang();
function t(key,vars){
 const s=I18N[lang][key]??I18N['zh-CN'][key]??key;
 return vars?s.replace(/\{(\w+)\}/g,(m,k)=>k in vars?vars[k]:m):s;
}
const st=(id,f)=>(I18N[lang].s[id]||{})[f]||'';
function applyStatic(){
 document.documentElement.lang=lang;
 for(const e of document.querySelectorAll('[data-i18n]'))e.textContent=t(e.dataset.i18n);
 for(const e of document.querySelectorAll('[data-i18n-attr]')){
  for(const pair of e.dataset.i18nAttr.split(';')){
   const [attr,key]=pair.split(':');
   e.setAttribute(attr,t(key));
  }
 }
}
const TAG_CLASS_OF={sudo:'danger',edit:'edit',must:'must',opt:'opt'};
const META={
 init:{group:'flow'},
 ramdisk:{group:'flow'},
 'extract-im4m':{group:'flow',tone:'must',tag:'must'},
 volumes:{group:'flow',tone:'edit',confirm:1,sev:'edit',tag:'edit',ready:'ready.ramdisk'},
 rootfs:{group:'flow',tone:'danger',confirm:1,sev:'wipe',sudo:1,tag:'sudo',ready:'ready.ramdisk'},
 'patch-rootfs':{group:'flow',tone:'edit',confirm:1,sev:'edit',tag:'edit',ready:'ready.ramdisk'},
 build:{group:'flow'},
 boot:{group:'flow'},
 all:{group:'combo',num:'A',tone:'danger',confirm:1,sev:'wipe',sudo:1,tag:'sudo',members:['init','ramdisk','extract-im4m','volumes','rootfs','patch-rootfs','build','boot'],ready:'ready.dfu'},
 status:{group:'query'},
 list:{group:'query'}
};
// 作用于某个系统的阶段（带 --system）；新建系统要先在卡片上确认分区
const SYSTEM_STAGES=new Set(['volumes','rootfs','patch-rootfs','install','all','build','boot']);
let pendingRun=null;   // 读完设备分区后要回到的阶段 {stage}
let VS=null;           // /api/slots：系统、分区、设备
let pendingSelect=null;
const FEATURE_STAGES=new Set(['build','boot','patch-rootfs','install','all','list']);
const RESULT_TEXT={run:'v-run',ok:'v-ok',dry:'v-ok',fail:'v-fail',stop:''};
const MAX_LINES=5000;

const $=id=>document.getElementById(id);
function h(tag,attrs,...kids){
 const e=document.createElement(tag);
 for(const k in attrs||{}){
  if(k==='class')e.className=attrs[k];
  else if(k.startsWith('on'))e.addEventListener(k.slice(2),attrs[k]);
  else e.setAttribute(k,attrs[k]);
 }
 e.append(...kids.filter(x=>x!=null));
 return e;
}
function icon(name){
 const s=h('span',{class:'ic'});
 s.innerHTML='<svg viewBox="0 0 16 16" aria-hidden="true"><use href="#i-'+name+'"></use></svg>';
 return s;
}
async function j(u,o){
 const r=await fetch(u,o);
 if(!r.ok)throw new Error('HTTP '+r.status);
 return r.json();
}

/* ---------- 运行状态：全部从日志流推导，刷新页面后也能恢复 ---------- */
const FLOW=STAGES.filter(id=>(META[id]||{}).group==='flow');
const state={active:null,sub:null,activeDry:false,pending:false,stopping:false,online:true,startedAt:0,last:null,results:{}};
let stopTimer=0,selected=FLOW[0],replaying=true,stepKey='',bootKey=null,bootPickKey='';   // bootKey：null 跟随顶部目标，'12' 为原机
const RUN_LINE=/^\$ .*refract\.py (\S+)/,END_LINE=/阶段结束，退出码 (-?\d+)/,SUB_LINE=/^\[>\] (\S+)/;
const label=id=>st(id,'label')||st(id,'short')||id;
const rows={};
const title=id=>st(id,'short')||id;
const tagEl=m=>h('span',{class:'tag '+TAG_CLASS_OF[m.tag]},t('tag.'+m.tag));

// 自定义管线：点阶段方块勾选，按流水线顺序依次执行；失败或停止即中断
const diy=new Set(JSON.parse(localStorage.getItem('n56-diy')||'[]').filter(id=>FLOW.includes(id)));
let queue=null;   // {stages,i}
function diyList(){return FLOW.filter(id=>diy.has(id))}
function diySeq(stages){return stages.map(id=>rows[id]?rows[id].num:id).join(' → ')}
function saveDiy(){localStorage.setItem('n56-diy',JSON.stringify([...diy]))}
function toggleDiy(id){
 if(queue)return;
 diy.has(id)?diy.delete(id):diy.add(id);
 saveDiy();render();
}
function renderDiy(){
 const list=diyList();
 $('diy').hidden=!list.length;
 $('diytip').hidden=!!list.length;
 if(!list.length)return;
 $('diyseq').textContent=t('diy.title')+' · '+diySeq(list);
 $('diynote').textContent=queue?t('diy.progress',{n:queue.i+1,total:queue.stages.length}):t('diy.hint');
 $('diyrun').disabled=isBusy()||!!queue||(list.some(s=>FEATURE_STAGES.has(s))&&!featsReady);
 $('diyclear').disabled=!!queue;
}
async function runDiy(){
 const stages=diyList();
 if(!stages.length||isBusy()||queue)return;
 if(isDraft()&&stages.some(s=>SYSTEM_STAGES.has(s))){notice('notice.diyDraft');return}
 const body=payload(stages[0]);
 const risky=stages.map(s=>META[s]||{}).filter(m=>m.confirm);
 if(risky.length&&!body.dry&&!(await confirmRun(body,risky.find(m=>m.sev!=='edit')||risky[0],stages)))return;
 queue={stages,i:0};
 if(!(await launch(stages[0],body)))queue=null;
 render();
}
function diyAdvance(stage,kind){
 const q=queue;
 if(!q||stage!==q.stages[q.i])return;
 if(kind!=='ok'){
  queue=null;
  notice('notice.diyStop',{stage:label(stage),n:q.i+1,total:q.stages.length});
  return;
 }
 if(++q.i>=q.stages.length){queue=null;notice('notice.diyDone',{seq:diySeq(q.stages)});return}
 const next=q.stages[q.i];
 selected=next;
 setTimeout(async()=>{if(!(await launch(next,payload(next))))queue=null;render()},0);
}
$('diyrun').addEventListener('click',runDiy);
$('llbmodesel').value=localStorage.getItem('n56-llbmode')||'';
$('llbmodesel').addEventListener('change',()=>localStorage.setItem('n56-llbmode',$('llbmodesel').value));
$('diyclear').addEventListener('click',()=>{diy.clear();saveDiy();render()});
function nextFlow(id){
 const i=FLOW.indexOf(id);
 if(i<0)return null;
 return FLOW.slice(i+1).find(s=>!META[s].opt)||null;
}
function markSub(kind){
 if(state.sub)state.results[state.sub]=kind==='ok'&&state.activeDry?'dry':kind;
}
function enterSub(id){
 if(!((META[state.active]||{}).members||[]).includes(id))return;
 markSub('ok');
 state.sub=id;state.subN=(state.subN||0)+1;state.results[id]='run';
}
// 端到端运行时带上当前子阶段和进度，其他阶段只显示 ID
function activeName(){
 if(!state.sub)return state.active;
 const ms=META[state.active].members;
 return label(state.active)+' · '+title(state.sub)+' · '+state.subN+'/'+ms.length;   // 按实际进入顺序计数（15 的 build 排在 rootfs 之前）
}
function trackLine(line){
 let m;
 if((m=line.match(RUN_LINE))){
  state.active=m[1];state.activeDry=line.includes(' --dry-run');
  state.startedAt=Date.now();state.results[m[1]]='run';state.last=null;follow=true;state.sub=null;state.subN=0;
  for(const s of (META[m[1]]||{}).members||[])delete state.results[s];
  if(replaying&&(META[m[1]]||{}).group!=='query')selected=m[1];
 }else if((m=line.match(END_LINE))){
  finish(+m[1]);
 }else if((m=line.match(SUB_LINE))){
  enterSub(m[1]);
 }else if(line.includes('[ERROR] 启动失败')){
  finish(1);
 }
}
function finish(code){
 const stage=state.active;
 const kind=code===0?'ok':(code<0||code===130||state.stopping)?'stop':'fail';
 if(stage)state.results[stage]=kind==='ok'&&state.activeDry?'dry':kind;
 markSub(kind);state.sub=null;
 state.last={stage,code,kind,dry:state.activeDry};
 state.active=null;state.stopping=false;clearTimeout(stopTimer);
 // 成功后选中下一步（只选中，不运行）；用户已切到别的阶段时不打扰
 if(kind==='ok'&&stage===selected){const n=nextFlow(stage);if(n)selected=n}
 vload();
 // 新系统自动读分区的那次识别结束：成功就回到原阶段，在卡片上确认分区
 if(pendingRun&&stage==='slots'&&!replaying){
  const p=pendingRun;pendingRun=null;
  if(code===0){selected=p.stage;notice('notice.allocReady',{stage:label(p.stage)})}
  else notice('notice.volFail');
 }
 if(!replaying)diyAdvance(stage,kind);
}
function isBusy(){return state.pending||!!state.active||!state.online||!$('target').value}
function fmtTime(ms){
 const s=Math.max(0,Math.floor(ms/1000)),p=n=>String(n).padStart(2,'0');
 return (s>=3600?Math.floor(s/3600)+':':'')+p(Math.floor(s/60)%60)+':'+p(s%60);
}
function tickTimer(){
 $('pilltime').textContent=state.active?fmtTime(Date.now()-state.startedAt):'--:--';
}
function setPad(pad,res){
 pad.className='pad'+(res?' r-'+res:'');
 const name={ok:'check',dry:'check',pick:'check',fail:'x',stop:'stop'}[res];
 if(pad.dataset.ic!==(name||'')){
  pad.dataset.ic=name||'';
  pad.replaceChildren(...(name?[icon(name)]:[]));
 }
}
function renderStep(){
 const m=META[selected]||{},res=state.results[selected];
 const key=lang+'|'+selected+'|'+res+'|'+sysText();
 if(key!==stepKey){
  stepKey=key;
  const idx=FLOW.indexOf(selected);
  $('stcard').className=m.tone==='danger'?'stage-danger':'';
  $('stnum').textContent=m.num||String(idx).padStart(2,'0');
  $('sttitle').textContent=title(selected);
  $('stmeta').replaceChildren(selected,...(m.tag?[tagEl(m)]:[]));
  $('stnote').textContent=st(selected,'note');
  const specs=[[t('spec.effect'),st(selected,'effect'),m.tone==='danger'?'v-warn':''],[t('spec.need'),st(selected,'need'),'']];
  if(m.sudo)specs.push([t('spec.perm'),t('permText'),'']);
  if(SYSTEM_STAGES.has(selected))specs.push([t('spec.sys'),sysText(),'']);
  specs.push([t('spec.result'),t('result.'+(res in RESULT_TEXT?res:'none')),RESULT_TEXT[res]||'']);
  $('stspec').replaceChildren(...specs.flatMap(([k,v,c])=>[h('dt',null,k),h('dd',{class:c},v)]));
 }
 const busy=isBusy(),notReady=FEATURE_STAGES.has(selected)&&!featsReady,dry=$('dry').checked,btn=$('run');
 renderAlloc(busy);renderBootPick(busy);
 const boot=selected==='boot'?bootEntry():null,name=title(selected)+(boot?' · '+boot.name:'');
 const draft=isDraft()&&SYSTEM_STAGES.has(selected);
 btn.disabled=busy||notReady||(selected==='boot'&&(!boot||boot.native&&dry))||(draft&&dry);
 btn.className='btn '+(m.tone==='danger'&&!dry?'danger':'primary');
 const text=state.active?t('btn.running',{stage:activeName()}):!state.online?t('btn.offline'):notReady?t('btn.loading'):draft&&dry?t('btn.draftDry'):draft&&VS&&VS.session_identified?t('btn.alloc',{name}):t(dry?'btn.dry':'btn.run',{name});
 if(btn.dataset.text!==text){
  btn.dataset.text=text;
  btn.replaceChildren(icon('play'),h('span',null,text));
 }
}
// ---- 当前系统：顶部下拉的值是系统编号，或 new:<版本>（还没建的新系统）----
function selVal(){return $('target').value}
function isDraft(){return selVal().startsWith('new:')}
function curSystem(){const v=selVal();return v&&!isDraft()&&VS&&VS.systems[v]?v:null}
function curRecord(){const s=curSystem();return s?VS.systems[s]:null}
function curVersion(){const v=selVal();if(!v||!VS)return null;return isDraft()?v.slice(4):(VS.systems[v]||{}).version||null}
function curTarget(){const v=curVersion();return v&&VS?VS.versions[v].target:''}
function defaultBootargs(){const v=curVersion();return v&&VS?VS.versions[v].bootargs||'':''}
function bootargsValue(){const v=$('bootargs').value.trim();return v===defaultBootargs()?'':v}
function fillBootargs(){
 const rec=curRecord(),d=defaultBootargs();
 $('bootargs').value=(rec&&rec.config.bootargs)||d;
 $('bootargsHint').textContent=d?t('bootargsHint',{d}):'';
}
function idKey(id){return id.split('-').map(Number)}
function sortedIds(){return Object.keys((VS&&VS.systems)||{}).sort((a,b)=>{const x=idKey(a),y=idKey(b);return x[0]-y[0]||x[1]-y[1]})}
function sysLabel(id){
 const r=VS.systems[id];
 return [id,'iOS '+r.os_version,'s'+r.system+'/s'+r.data,r.config.jailbreak_mode,t('sys.'+r.install_status)].filter(Boolean).join(' · ');
}
function sysText(){
 const r=curRecord();
 if(r)return t('sys.summary',{id:curSystem(),sys:r.system,data:r.data,dp:r.config.data_protection})+' · '+t('sys.'+r.install_status);
 const v=curVersion();
 return v?t('sys.draft',{v:VS.versions[v].os_version}):'—';
}
function fillSystems(){
 const sel=$('target');
 let want=pendingSelect||sel.value;
 if(!want){try{want=localStorage.getItem('n56-system')||''}catch(e){want=''}}
 pendingSelect=null;
 const ids=sortedIds(),vers=Object.keys(VS.versions);
 sel.replaceChildren(...ids.map(id=>h('option',{value:id},sysLabel(id))),
  h('optgroup',{label:t('sel.newGroup')},...vers.map(v=>h('option',{value:'new:'+v},t('sel.new',{v:VS.versions[v].os_version})))));
 const values=[...ids,...vers.map(v=>'new:'+v)];
 const before=sel.dataset.cur||'';
 sel.value=values.includes(want)?want:(ids[0]||'new:'+vers[vers.length-1]);
 sel.dataset.cur=sel.value;
 return sel.value!==before;
}
function systemChanged(){
 $('target').dataset.cur=selVal();
 try{localStorage.setItem('n56-system',selVal())}catch(e){}
 bootKey=null;allocKey='';loadFeats();renderVolSummary();render();
}

// ---- 新系统（或还没装的系统）的分区分配：直接在阶段卡片上选，不弹窗 ----
let allocKey='';
function allocOptions(current,forSystem){
 const nums=new Set([...(VS.free||[]),...current.filter(Boolean)]);
 const taken=new Set(Object.entries(VS.systems).filter(([id])=>id!==curSystem()).flatMap(([,r])=>[r.system,r.data]));
 if(forSystem&&VS.native12&&!taken.has(1))nums.add(1);
 return [...nums].sort((a,b)=>a-b).map(n=>{
  const idn=(VS.identified||{})[n];
  const desc=n===1?t('alloc.s1'):idn?(idn.name||idn.kind||'?'):t('alloc.new');
  return h('option',{value:String(n)},'s'+n+' · '+desc);
 });
}
function renderAlloc(busy){
 const box=$('alloc'),r=curRecord();
 const show=!!VS&&SYSTEM_STAGES.has(selected)&&(isDraft()||(r&&r.install_status==='planned'));
 box.hidden=!show;
 if(!show)return;
 const editable=!!VS.session_identified;
 const key=[lang,selVal(),editable,JSON.stringify(VS.free),r?[r.system,r.data,r.config.data_protection].join():''].join('|');
 if(key!==allocKey){
  allocKey=key;
  const v=curVersion(),info=VS.versions[v];
  $('alloclab').textContent=r?t('alloc.titleSys',{id:curSystem()}):t('alloc.title',{v:info.os_version});
  $('allocSysLab').textContent=t('alloc.sys');$('allocDataLab').textContent=t('alloc.data');$('allocDpLab').textContent=t('alloc.dp');
  const free=VS.free||[];
  const sysVal=r?r.system:free[0],dataVal=r?r.data:free[1];
  $('allocSys').replaceChildren(...allocOptions([sysVal],true));
  $('allocData').replaceChildren(...allocOptions([dataVal],false));
  if(sysVal)$('allocSys').value=String(sysVal);
  if(dataVal)$('allocData').value=String(dataVal);
  $('allocDp').replaceChildren(...info.dp_modes.map(m=>h('option',{value:m},m+(m===info.dp?' ('+t('dlg.manifest')+')':''))));
  $('allocDp').value=r?r.config.data_protection:info.dp;
 }
 for(const id of ['allocSys','allocData','allocDp'])$(id).disabled=busy||!editable;
 allocNote();
}
function allocNote(){
 const notes=[];
 if(!VS.session_identified)notes.push(t('alloc.needIdentify'));
 else{
  const sys=+$('allocSys').value,data=+$('allocData').value;
  if(sys===data)notes.push(t('alloc.same'));
  if(sys===1)notes.push(t('alloc.s1note'));
  if(!isDraft())notes.push(t('alloc.planned'));
 }
 if($('allocDp').value==='none')notes.push(t('alloc.noneDp'));
 $('allocNote').textContent=notes.join(' ');
}
// 已建但未装的系统：改分区、改加密直接记入
async function allocSave(){
 allocNote();
 const sid=curSystem();
 if(!sid)return;
 const r=await j('/api/systems/update',post({id:sid,system:+$('allocSys').value,data:+$('allocData').value,
  config:{data_protection:$('allocDp').value}}));
 if(!r.ok)notice('notice.req',{msg:r.error||''});
 vload();
}
for(const id of ['allocSys','allocData','allocDp'])$(id).addEventListener('change',allocSave);
function draftConfig(){
 return {features:selectedFeats(),jailbreak_mode:selectedJailbreakMode()||null,
  data_protection:$('allocDp').value,bootargs:bootargsValue()};
}
async function createDraft(){
 const sys=+$('allocSys').value,data=+$('allocData').value;
 if(!sys||!data||sys===data){notice('notice.req',{msg:t('alloc.same')});return false}
 const r=await j('/api/systems/new',post({version:curVersion(),system:sys,data,config:draftConfig()}));
 if(!r.ok){notice('notice.req',{msg:r.error||''});return false}
 pendingSelect=r.id;
 await vload();
 return true;
}

// ---- 07 启动系统：原机 12 加全部系统，卡片内一组单选，按列自动换行；选中即切换当前系统 ----
function bootEntries(){
 if(!VS)return [];
 const list=VS.native12?[{key:'12',label:'iOS 12.5.8',name:'iOS 12.5.8',meta:t('boot.native')+' · s1',native:true,ok:true}]:[];
 for(const id of sortedIds()){
  const r=VS.systems[id],b=r.boot;
  const state=!r.installed?t('sys.'+r.install_status):!b?t('boot.unbuilt'):b.stale?t('boot.stale'):t('boot.built');
  list.push({key:id,label:'iOS '+r.os_version,name:id+' · iOS '+r.os_version,ok:r.bootable,
   meta:[id,'s'+r.system+'/s'+r.data,r.config.jailbreak_mode,state].filter(Boolean).join(' · ')});
 }
 return list;
}
function bootChoice(){return bootKey||selVal()}
function bootEntry(){return bootEntries().find(b=>b.key===bootChoice()&&b.ok)}
function pickBoot(key){
 if(key==='12')bootKey='12';
 else{bootKey=null;if(selVal()!==key){$('target').value=key;systemChanged()}}
 render();
}
function renderBootPick(busy){
 const box=$('bootpick');
 box.hidden=selected!=='boot';
 if(box.hidden)return;
 const list=bootEntries();
 if(bootKey&&!list.some(b=>b.key===bootKey))bootKey=null;
 const cur=bootChoice(),key=[lang,cur,busy,JSON.stringify(list),VS&&VS.llb_backup].join('|');
 if(key===bootPickKey)return;
 bootPickKey=key;
 $('bootpicklab').textContent=t('boot.pick');
 $('bootlist').replaceChildren(...(list.length?list.map(b=>{
  const off=busy||!b.ok;
  const input=h('input',{type:'radio',name:'bootsys',value:b.key,onchange:()=>pickBoot(b.key)});
  input.checked=b.key===cur;input.disabled=off;
  return h('label',{class:'bt'+(b.key===cur?' on':'')+(off?' dis':'')},input,h('b',null,b.label),h('small',null,b.meta));
 }):[h('p',{class:'hint'},t('boot.none'))]));
 const lb=$('llbBadge');
 lb.textContent=vt(VS&&VS.llb_backup?'llbOk':'llbNo');
 lb.className='tag '+(VS&&VS.llb_backup?'okt':'edit');
 for(const [id,k] of [['btnLlbStatus','llb-status'],['btnLlbDfu','llb-dfu'],['btnLlbRestore','llb-restore']]){$(id).textContent=vt(k);$(id).disabled=busy}
 if(!(VS&&VS.llb_backup))$('btnLlbRestore').disabled=true;
 $('llbHint').textContent=vt('llbHint');
}
// 卡片上的设备操作（LLB）：和弹窗的 vact 一样交给 refract.py，消息走主界面提示
async function mact(body,confirmSpec){
 if(isBusy())return;
 if(confirmSpec&&!(await ask(...confirmSpec)))return;
 notice();state.pending=true;render();
 try{
  const r=await postRoot('/api/slots/run',{...body,target:curTarget()},vt(body.action));
  if(r.reason==='cancelled')notice('notice.pwCancel',{stage:vt(body.action)});
  else if(!r.ok)notice('notice.req',{msg:r.reason||'busy'});
 }catch(e){notice('notice.req',{msg:e.message})}
 await pull();await pull();
 state.pending=false;render();
}
$('btnLlbStatus').addEventListener('click',()=>mact({action:'llb-status'}));
$('btnLlbDfu').addEventListener('click',()=>mact({action:'llb-dfu'},[vt('llb-dfu'),vt('llbDfuConfirm'),'edit']));
$('btnLlbRestore').addEventListener('click',()=>mact({action:'llb-restore'},[vt('llb-restore'),vt('llbRestoreConfirm'),'edit']));
function render(){
 const busy=isBusy();
 const combo=[...((META[selected]||{}).members||[]),...((META[state.active]||{}).members||[])];
 for(const id in rows){
  const {btn,pad,li}=rows[id],res=state.results[id],running=state.active===id||state.sub===id,on=selected===id;
  // 运行中优先；勾进自定义管线的显示黄底对号；其余显示本次结果
  if(pad)setPad(pad,running?'run':li&&diy.has(id)?'pick':res==='run'?'':res);
  if(btn.classList.contains('q')){
   btn.disabled=busy||(FEATURE_STAGES.has(id)&&!featsReady);
   btn.dataset.r=res==='run'?'':res||'';
  }else{
   btn.classList.toggle('sel-on',on);
   btn.setAttribute('aria-pressed',on?'true':'false');
   btn.classList.toggle('in-combo',combo.includes(id));
  }
  btn.setAttribute('aria-busy',running?'true':'false');
  if(li){
   li.classList.toggle('done',res==='ok'||res==='dry');
   li.classList.toggle('running',running);
  }
 }
 renderStep();
 renderDiy();
 $('llbmode').hidden=selected!=='all';
 $('llbmodesel').disabled=busy;
 $('stop').disabled=!state.active||state.stopping||!state.online;
 $('stoptext').textContent=t(state.stopping?'stopping':'stop');
 let s='idle',text=t('pill.idle');
 if(!state.online){s='off';text=t('pill.off')}
 else if(state.active){s='run';text=t(state.activeDry?'pill.dryRun':'pill.run',{stage:activeName()})}
 else if(state.pending){s='run';text=t('pill.starting')}
 else if(state.last){
  s=state.last.kind;
  const name=state.last.stage||t('pill.stage');
  text=t('pill.end',{status:t(s==='ok'?(state.last.dry?'pill.dryOk':'pill.ok'):s==='stop'?'pill.stop':'pill.fail'),stage:name,code:state.last.code});
 }
 const pill=$('pill');
 pill.dataset.s=s;
 if($('pilltext').textContent!==text)$('pilltext').textContent=text;
 tickTimer();
 document.title=(state.active?'▶ '+activeName()+' — ':'')+'Refract';
}
function select(id){
 selected=id;
 render();
 if(matchMedia('(max-width:999px)').matches)$('run').scrollIntoView({block:'nearest'});
}

/* ---------- 日志 ---------- */
const logEl=$('log');
let off=0,tail='',tailEl=null,progEl=null,follow=true,lineCount=0,dropped=0,gapEl=null,inflight=null;
const ANSI=/\x1b\[[0-9;]*[A-Za-z]/g;
const PROG=/^\s*(\[[=#>\s-]*\]\s*[\d.]+%|[\d.]+%\s*\[[=#>\s-]*\])\s*$/;   // 进度条：连续的只占一行
const TAG=/^(\s*)(\[\*\]|\[!\]|\[>\]|\[ERROR\]|\[\d+\/\d+\])/;
const TAG_CLASS={'[*]':'l-ok','[!]':'l-warn','[ERROR]':'l-err'};

function lineEl(text){
 const e=document.createElement('div');
 if(/^\$ /.test(text)){e.className='l-cmd'+(RUN_LINE.test(text)?' l-run':'');e.textContent=text;return e}
 const m=text.match(TAG);
 if(!m){e.textContent=text;return e}
 const end=text.match(END_LINE);
 e.className=end?(end[1]==='0'?'l-ok':'l-err')+' l-end':TAG_CLASS[m[2]]||'l-step';
 e.append(m[1],h('span',{class:'ltag'},m[2]),text.slice(m[0].length));
 return e;
}
function renderLogMeta(){
 if(gapEl)gapEl.textContent=t('log.gap',{n:dropped});
 $('logcount').textContent=lineCount?t('log.lines',{n:(lineCount+dropped).toLocaleString('en-US')}):'';
}
function trimLog(){
 const extra=lineCount-MAX_LINES;
 if(extra<=0)return;
 for(let i=0;i<extra&&logEl.firstChild;i++){
  if(logEl.firstChild===gapEl)gapEl.remove();
  if(logEl.firstChild)logEl.firstChild.remove();
 }
 lineCount=MAX_LINES;dropped+=extra;
 if(!gapEl)gapEl=h('div',{class:'l-gap'});
 logEl.prepend(gapEl);
 renderLogMeta();
}
function ingest(text){
 // 元素可能以换行开头、含多行或缺结尾换行，故按整段拼接后再切行
 const parts=(tail+text.replace(ANSI,'')).split('\n');
 tail=parts.pop();
 if(tailEl){tailEl.remove();tailEl=null;lineCount--}
 const frag=document.createDocumentFragment();
 for(const [i,p] of parts.entries()){
  trackLine(p);
  if(p===''&&(lineCount===0||RUN_LINE.test(parts[i+1]||'')))continue;
  const el=lineEl(p);
  if(PROG.test(p)){
   if(progEl&&progEl.parentNode){progEl.replaceWith(el);progEl=el;continue}
   progEl=el;
  }else progEl=null;
  frag.append(el);lineCount++;
 }
 if(tail){tailEl=lineEl(tail);frag.append(tailEl);lineCount++}
 logEl.append(frag);
 trimLog();
 renderLogMeta();
 if(follow)logEl.scrollTop=logEl.scrollHeight;
 $('jump').hidden=follow;
}
function clearDisplay(){
 logEl.replaceChildren();tailEl=null;progEl=null;gapEl=null;lineCount=0;dropped=0;
 $('logcount').textContent='';follow=true;$('jump').hidden=true;
}
function resetAll(){
 // 服务重启后日志缓冲归零：丢弃本地推导的全部状态
 clearDisplay();off=0;tail='';selected=FLOW[0];replaying=true;
 Object.assign(state,{active:null,sub:null,activeDry:false,stopping:false,last:null,results:{}});
}
function pull(){
 if(inflight)return inflight;
 return inflight=(async()=>{
  try{
   const d=await j('/api/log?off='+off);
   state.online=true;
   if(VS&&d.session_identified!==VS.session_identified){
    if(!d.session_identified)clearIdentification();
    await vload();
   }
   if(d.off<off){resetAll();return}
   if(d.lines.length)ingest(d.lines.join(''));
   off=d.off;
   replaying=false;
   // 用后端记录的开始时间，刷新页面后计时仍准
   if(state.active&&d.started)state.startedAt=d.started*1000;
  }catch(e){
   state.online=false;
   clearIdentification();
  }finally{
   inflight=null;
   render();
  }
 })();
}
logEl.addEventListener('scroll',()=>{
 follow=logEl.scrollHeight-logEl.scrollTop-logEl.clientHeight<24;
 $('jump').hidden=follow;
});
$('jump').addEventListener('click',()=>{follow=true;logEl.scrollTop=logEl.scrollHeight;$('jump').hidden=true});
$('logclear').addEventListener('click',clearDisplay);
$('logcopy').addEventListener('click',async()=>{
 const text=[...logEl.children].map(e=>e.textContent).join('\n');
 const btn=$('logcopy');
 try{
  await navigator.clipboard.writeText(text);
  btn.textContent=t('copied');
 }catch(e){
  btn.textContent=t('copyFail');
 }
 setTimeout(()=>{btn.textContent=t('copy')},1200);
});

/* ---------- 目标、feature 与选项 ---------- */
let featToken=0,featDefault=[],targetsLoaded=false,featsReady=false,featMsg='';
let jailbreakMeta={available:false,modes:[],default:'rootless',implemented:[]};
const jailbreakPrefs=Object.create(null);
function setFeatMsg(key){featMsg=key;$('feats').textContent=t(key)}
function featInputs(){return [...document.querySelectorAll('[data-f]')]}
function selectedFeats(){return featInputs().filter(c=>c.checked).map(c=>c.dataset.f)}
function selectedJailbreakMode(){
 return featsReady&&jailbreakMeta.available&&selectedFeats().includes('palera1n')?$('jailbreakmode').value:'';
}
function syncJailbreakMode(){
 const active=!!selectedJailbreakMode();
 $('jailbreaksection').hidden=!active;
 $('jailbreakmode').disabled=!active;
 $('jailbreakwarning').hidden=!active||jailbreakMeta.implemented.includes($('jailbreakmode').value);
}
function refreshFeats(){
 const inputs=featInputs(),sel=selectedFeats(),n=sel.length;
 let changed=false;
 for(const c of inputs){
  const dev=c.checked!==featDefault.includes(c.dataset.f);
  c.closest('.chip').classList.toggle('dev',dev);
  c.nextElementSibling.dataset.dev=t('modified');
  changed=changed||dev;
 }
 const count=inputs.length?n+' / '+inputs.length:'';
 $('featcount').textContent=count;
 $('featcount2').textContent=count;
 $('featlist').textContent=inputs.length?(n?sel.join(' '):t('feat.base'))+(changed?' · '+t('feat.changed'):''):'';
 $('featnone').hidden=!inputs.length||n>0;
 $('featdef').disabled=$('featall').disabled=!inputs.length;
 syncJailbreakMode();renderFlags();
}
function dataBRecoveryAvailable(){
 const rec=curRecord();
 return Boolean(rec && rec.version==='13' && rec.data===5 && rec.names.data==='DataB');
}
function dataBRecoveryEnabled(){
 return dataBRecoveryAvailable() && $('recreatedb').checked;
}
function renderFlags(){
 $('recreatedb').disabled=!dataBRecoveryAvailable();
 if($('recreatedb').disabled)$('recreatedb').checked=false;
 const flags=[];
 const mode=selectedJailbreakMode();
 if(mode)flags.push(['palera1n · '+mode,jailbreakMeta.implemented.includes(mode)?'info':'risk']);
 if($('manual').checked)flags.push(['allow-manual','risk']);
 if(dataBRecoveryEnabled())flags.push([t('recreateDataB'),'risk']);
 if($('noid').checked)flags.push([t('flagNoid'),'risk']);
 const rec=curRecord();
 if(rec)flags.push([curSystem()+' · s'+rec.system+'/s'+rec.data+' · '+rec.config.data_protection,rec.config.data_protection==='none'?'risk':'info']);
 if(bootargsValue())flags.push(['boot-args','info']);
 if($('n66ipsw').value.trim())flags.push(['N66 IPSW','info']);
 if($('j96ipsw').value.trim())flags.push(['J96 IPSW','info']);
 $('flags').replaceChildren(...flags.map(([t,c])=>h('span',{class:'flag '+c},t)));
}
async function loadFeats(){
 const t=curTarget(),tok=++featToken,box=$('feats');
 if(!t)return;
 featsReady=false;
 jailbreakMeta={available:false,modes:[],default:'rootless',implemented:[]};
 setFeatMsg('feat.loading');
 refreshFeats();render();
 let d;
 try{d=await j('/api/features?target='+encodeURIComponent(t))}
 catch(e){if(tok===featToken){setFeatMsg('feat.loadFail');refreshFeats()}return}
 if(tok!==featToken)return;
 jailbreakMeta=d.jailbreak||{available:false,modes:[],default:'rootless',implemented:[]};
 const layout=new Set(jailbreakMeta.layout_features||[]);
 featDefault=d.sel.filter(f=>!layout.has(f));featMsg='';
 // 已有系统：勾选、越狱方式、boot-args 都是它自己记住的配置；新系统用目标默认值
 const rec=curRecord(),chosen=rec?rec.config.features:d.sel;
 const preferred=(rec&&rec.config.jailbreak_mode)||jailbreakPrefs[selVal()]||jailbreakMeta.default||'rootless';
 $('jailbreakmode').value=jailbreakMeta.modes.includes(preferred)?preferred:'rootless';
 fillBootargs();
 const names=[...new Set([...d.all,...d.sel,...chosen])].filter(f=>!layout.has(f)).sort();
 box.replaceChildren(...names.map(f=>{
  const input=h('input',{type:'checkbox','data-f':f,autocomplete:'off',onchange:()=>{refreshFeats();saveConfigSoon()}});
  input.checked=chosen.includes(f);
  return h('label',{class:'chip'},input,h('span',null,f));
 }));
 if(!names.length)setFeatMsg('feat.none');
 featsReady=true;
 refreshFeats();render();
}
async function loadTargets(){
 await vload();
 if(!VS)return;
 targetsLoaded=true;
 systemChanged();
}
// 已有系统：抽屉里的改动（feature、越狱方式、boot-args）记进它的配置，启动包随之过期、启动时自动重建
let saveTimer=0;
function saveConfigSoon(){
 const sid=curSystem();
 if(!sid||!featsReady)return;
 clearTimeout(saveTimer);
 saveTimer=setTimeout(async()=>{
  try{
   const r=await j('/api/systems/update',post({id:sid,config:{features:selectedFeats(),
    jailbreak_mode:selectedJailbreakMode()||null,bootargs:bootargsValue()}}));
   if(!r.ok)notice('notice.req',{msg:r.error||''});
  }catch(e){notice('notice.req',{msg:e.message})}
  vload();
 },400);
}
function setAllFeats(fn){for(const c of featInputs())c.checked=fn(c.dataset.f);refreshFeats();saveConfigSoon()}
$('target').addEventListener('change',systemChanged);
$('bootargs').addEventListener('change',()=>{if(!$('bootargs').value.trim())$('bootargs').value=defaultBootargs();saveConfigSoon()});
$('featall').addEventListener('click',()=>setAllFeats(()=>true));
$('featdef').addEventListener('click',()=>setAllFeats(f=>featDefault.includes(f)));
$('dry').addEventListener('change',render);
for(const id of ['manual','recreatedb','noid'])$(id).addEventListener('change',renderFlags);
$('jailbreakmode').addEventListener('change',()=>{jailbreakPrefs[selVal()]=$('jailbreakmode').value;syncJailbreakMode();renderFlags();saveConfigSoon()});
const drawer=$('drawer');
for(const id of ['fsum','openopts'])$(id).addEventListener('click',()=>drawer.showModal());
$('closeopts').addEventListener('click',()=>drawer.close());
drawer.addEventListener('click',e=>{if(e.target===drawer)drawer.close()});
for(const ev of ['input','change'])drawer.addEventListener(ev,renderFlags);

/* ---------- 阶段 ---------- */
function mkStages(){
 let flowNum=-1;   // init 编号 00
 for(const id in rows)delete rows[id];
 $('chain').replaceChildren();$('combos').replaceChildren();$('queries').replaceChildren();
 for(const id of STAGES){
  const m=META[id]||{},g=m.group||'query';
  if(g==='flow'){
   const pad=h('span',{class:'pad'}),num=String(++flowNum).padStart(2,'0');
   pad.title=t('diy.padTip');
   const btn=h('button',{type:'button',class:'node'+(m.tone?' t-'+m.tone:''),
    onclick:e=>{if(e.target.closest('.pad'))toggleDiy(id);else select(id)}},pad,
    h('span',{class:'n-num'},num),h('b',{class:'n-name'},title(id)),h('span',{class:'n-id'},id),
    m.tag?tagEl(m):null);
   const li=h('li',null,btn);
   rows[id]={btn,pad,li,num};
   $('chain').append(li);
  }else if(g==='combo'){
   const pad=h('span',{class:'pad'});
   const btn=h('button',{type:'button',class:'combo',onclick:()=>select(id)},h('span',{class:'combo-id'},m.num),
    h('span',null,h('b',null,label(id)),h('small',null,st(id,'note'))),pad);
   rows[id]={btn,pad};
   $('combos').append(h('li',null,btn));
  }else{
   const btn=h('button',{type:'button',class:'btn sm q',title:st(id,'note'),onclick:()=>run(id)},icon('eye'),label(id));
   rows[id]={btn};
   $('queries').append(btn);
  }
 }
}
function payload(stage){
 const system=stage==='boot'&&bootKey==='12'?'12':(curSystem()||'');
 return {stage,target:curTarget(),system,features:selectedFeats(),
  dry:$('dry').checked,manual:$('manual').checked,recreatedb:dataBRecoveryEnabled() && ['all','patch-rootfs'].includes(stage),noid:$('noid').checked,
  jailbreak_mode:selectedJailbreakMode(),n66ipsw:$('n66ipsw').value,j96ipsw:$('j96ipsw').value,
  llb_mode:stage==='all'?$('llbmodesel').value:''};
}
function confirmRun(body,meta,seq){
 const stages=seq||[body.stage];
 const edit=meta.sev==='edit',dlg=$('dlg'),rec=curRecord(),items=[[t('dlg.stage'),seq?stages.map(s=>(rows[s]?rows[s].num+' ':'')+s).join(' → '):body.stage],[t('dlg.target'),body.target]];
 dlg.dataset.sev=edit?'edit':'wipe';
 if(stages.some(s=>SYSTEM_STAGES.has(s)))items.push([t('spec.sys'),sysText()]);
 if(stages.some(s=>FEATURE_STAGES.has(s)))items.push(['features',(rec?rec.config.features:body.features).join(', ')||t('feat.base')]);
 const mode=rec?rec.config.jailbreak_mode:body.jailbreak_mode;
 if(mode)items.push([t('jbMode'),mode]);
 items.push(['boot-args',(rec&&rec.config.bootargs)||(defaultBootargs()+' ('+t('dlg.manifest')+')')]);
 if(body.n66ipsw.trim())items.push(['N66 IPSW',body.n66ipsw.trim()]);
 if(body.j96ipsw.trim())items.push(['J96 IPSW',body.j96ipsw.trim()]);
 if(body.llb_mode)items.push([t('dlg.llb'),t('llbMode.'+body.llb_mode)]);
 if(body.manual)items.push(['allow-manual',t('dlg.on')]);
 if(body.recreatedb)items.push(['recreate-data-b',t('dlg.on')]);
 $('dlgtitle').textContent=t(edit?'dlg.titleEdit':'dlg.titleWipe',{name:seq?t('diy.title'):label(body.stage)});
 $('dlgnote').textContent=(body.stage==='all'?t('dlg.clean')+' ':'')+t(edit?'dlg.noteEdit':'dlg.noteWipe',{ready:t(meta.ready)});
 $('dlgrows').replaceChildren(...items.flatMap(([k,v])=>[h('dt',null,k),h('dd',null,v)]));
 $('dlgrows').hidden=false;
 dlg.returnValue='';
 dlg.showModal();
 return new Promise(res=>dlg.addEventListener('close',()=>res(dlg.returnValue==='go'),{once:true}));
}
let noticeState=null;
function renderNotice(){
 $('noticetext').textContent=noticeState?t(noticeState[0],noticeState[1]):'';
 $('notice').hidden=!noticeState;
}
function notice(key,vars){noticeState=key?[key,vars]:null;renderNotice()}
$('noticex').addEventListener('click',()=>notice());
$('run').addEventListener('click',()=>run(selected));
async function run(stage){
 if(isBusy()||(FEATURE_STAGES.has(stage)&&!featsReady))return;
 // 新系统：本次还没读过设备分区就先进 ramdisk 读，读完回到这张卡片确认分区；确认即建系统记录
 if(SYSTEM_STAGES.has(stage)&&isDraft()&&stage!=='boot'){
  if(!VS.session_identified){await readPartitionsThen(stage);return}
  if(!(await createDraft()))return;
 }
 const body=payload(stage),meta=META[stage]||{};
 if(meta.confirm&&!body.dry&&!(await confirmRun(body,meta)))return;
 await launch(stage,body);
}
async function readPartitionsThen(stage){
 pendingRun={stage};
 notice('notice.volAuto',{stage:label(stage)});
 state.pending=true;render();
 try{
  const r=await postRoot('/api/slots/run',{action:'identify',target:curTarget()},vt('identify'));
  if(r.reason==='cancelled'){pendingRun=null;notice('notice.pwCancel',{stage:label(stage)})}
  else if(!r.ok){pendingRun=null;notice('notice.volFail')}
 }catch(e){pendingRun=null;notice('notice.req',{msg:e.message})}
 await pull();await pull();
 state.pending=false;render();
}
async function launch(stage,body){
 let started=false;
 notice();
 state.pending=true;render();
 if(matchMedia('(max-width:999px)').matches)$('logpanel').scrollIntoView();
 try{
  const r=await postRoot('/api/run',body,label(stage));
  if(r.reason==='cancelled')notice('notice.pwCancel',{stage:label(stage)});
  else if(r.reason==='need-system')notice('notice.needSys',{stage:label(stage)});
  else if(!r.ok&&r.error)notice('notice.req',{msg:r.error});
  started=!!r.ok;
 }catch(e){
  notice('notice.req',{msg:e.message});
 }
 // 起跑那一行已在后端入缓冲；再拉两次（第一次可能复用发请求前的那轮）后才解除 pending
 await pull();await pull();
 state.pending=false;render();
 return started;
}
$('stop').addEventListener('click',async()=>{
 state.stopping=true;render();
 clearTimeout(stopTimer);
 // 进程可能恰好尚未 spawn，后端不会有回应；超时后允许再点一次
 stopTimer=setTimeout(()=>{state.stopping=false;render()},4000);
 try{await j('/api/stop',{method:'POST'})}
 catch(e){state.stopping=false;notice('notice.stop',{msg:e.message});render()}
 pull();
});

const VT={
"zh-CN":{title:"系统与分区",sub:"每个系统占一对分区（System + Data），编号与分区号都取最小空号；s3 基带永不格式化，s2 原机 Data 不给系统用",
 gateTitle:"读取设备分区",gate:"还没在本次读取设备分区。新建系统、认领前先点「识别分区（设备）」（设备在 DFU 时会先自动进入 ramdisk）。",gateDone:"本次已读取设备分区。分区有变动（删除、刷机）后请重新识别。",identify:"识别分区（设备）",
 tSystems:"系统",cId:"系统",cSlices:"分区",cConfig:"配置",cStatus:"状态",cAction:"操作",
 installed:"已装",planned:"未装",unverified:"待识别",adopted:"认领",configUnknown:"配置未知（按目标默认）",bootNone:"启动包未构建",bootStale:"启动包过期",bootBuilt:"启动包已构建",
 select:"切换到它",boot:"启动",rebuild:"重建启动包",delete:"删除",noSystems:"还没有系统。在顶部选「新建 iOS …」，执行写盘阶段时会在卡片上分配分区。",
 sysHint:"新建系统在主界面顶部下拉里选；配置（feature、越狱方式、boot-args）在选项抽屉里改，改完自动记入当前系统。",
 confirmBoot:"启动会重新发送启动链，设备需进入 DFU。继续？",confirmDelete:"删除 {id}：设备上的 s{sys}、s{data} 两个卷会被删除（s1 只清空），记录与启动包一并删除。不可撤销，继续？",
 tOrphans:"设备上未记录的系统",cSystemVol:"System 卷",cDataVol:"Data 卷",adopt:"认领",orphanHint:"识别到的系统卷不属于任何记录（例如旧版本装的）。认领时会检查 System 版本，并在 Data 卷写入新系统编号。",
 confirmAdopt:"认领 iOS {v}：检查 System 版本，并在 Data 卷写入系统编号。继续？",
 tSlices:"分区明细",cSlice:"分区",cVolume:"设备上的卷",cBelongs:"属于",cContent:"实际内容",empty:"（空）",format:"格式化",needDonor:"覆盖原机 12 System 前必须先完成 donor 快照",
 confirmFormat:"确认清空 {s} 的全部内容？此操作不可撤销。",sliceHint:"分区随系统一起分配和删除；这里只读，只有 s1/s2 原机分区可以单独格式化。",
 tDevice:"设备与 donor 快照",rebind:"改绑",deviceUnbound:"未绑定（连接设备后自动绑定）",rebindConfirm:"改绑会把记录切换到当前连接的设备，原快照保留。确认？",donorOk:"donor 快照可用",donorNo:"donor 快照不可用",
 verify:"校验快照",snapshot:"从设备生成快照",deviceHint:"设备 ID 是 DFU 阶段读取的 ECID，自动绑定。快照按它分目录保存在 state/donors/，覆盖 s1 前必须有。",
 running:"已开始，输出见下方控制台。",busy:"有阶段正在运行，等它结束后再试。",cancelled:"已取消：需要管理员密码。",toConsole:"查看控制台",
 llbOk:"已备份原版",llbNo:"无原版备份","llb-status":"查看","llb-dfu":"默认进 DFU","llb-restore":"恢复正常开机",llbHint:"「默认进 DFU」把 LLB 位置换成开机 logo，之后每次开机都停在 DFU，任何系统（含原机 12）都在上面选了再启动。原版 LLB 在重提 IM4M 时自动备份到 state/llb/，「恢复正常开机」写回它。",llbDfuConfirm:"LLB 位置将换成 logo：之后开机默认进 DFU，任何系统（含 iOS 12）都要经本工具启动。继续？",llbRestoreConfirm:"LLB 位置将写回本机原版备份，恢复正常开机。继续？"},
"en":{title:"Systems and partitions",sub:"Each system takes a pair of partitions (System + Data); IDs and partition numbers use the lowest free number; s3 baseband is never formatted and s2 (stock Data) is never given to a system",
 gateTitle:"Read device partitions",gate:"Device partitions have not been read in this session. Click Identify (device) before creating or adopting a system (a device in DFU enters ramdisk first).",gateDone:"Device partitions read in this session. Identify again after deleting volumes or restoring.",identify:"Identify (device)",
 tSystems:"Systems",cId:"System",cSlices:"Partitions",cConfig:"Configuration",cStatus:"Status",cAction:"Actions",
 installed:"installed",planned:"not installed",unverified:"Not verified",adopted:"adopted",configUnknown:"configuration unknown (target defaults)",bootNone:"boot chain not built",bootStale:"boot chain outdated",bootBuilt:"boot chain built",
 select:"Switch to it",boot:"Boot",rebuild:"Rebuild boot chain",delete:"Delete",noSystems:"No systems yet. Pick “New iOS …” in the top menu; partitions are assigned on the stage card when a disk-writing stage runs.",
 sysHint:"Create systems from the top menu. Its configuration (features, jailbreak mode, boot-args) is edited in the Options drawer and saved to the current system automatically.",
 confirmBoot:"Boot re-sends the boot chain; the device must be in DFU. Continue?",confirmDelete:"Delete {id}: volumes s{sys} and s{data} are deleted on the device (s1 is only erased), together with its record and boot chain. This cannot be undone. Continue?",
 tOrphans:"Unrecorded systems on the device",cSystemVol:"System volume",cDataVol:"Data volume",adopt:"Adopt",orphanHint:"These system volumes belong to no record (for example, installed by an older version). Adopting checks the System version and writes the new system ID on the Data volume.",
 confirmAdopt:"Adopt iOS {v}: checks the System version and writes the system ID on Data. Continue?",
 tSlices:"Partition details",cSlice:"Partition",cVolume:"Volume on device",cBelongs:"Belongs to",cContent:"Content",empty:"(empty)",format:"Format",needDonor:"A donor snapshot is required before overwriting the stock iOS 12 System",
 confirmFormat:"Erase all content of {s}? This cannot be undone.",sliceHint:"Partitions are assigned and deleted together with their system. This list is read-only; only the stock partitions s1/s2 can be formatted on their own.",
 tDevice:"Device and donor snapshot",rebind:"Rebind",deviceUnbound:"Not bound (binds automatically when a device connects)",rebindConfirm:"Rebinding switches the record to the connected device. The old snapshot is kept. Continue?",donorOk:"donor snapshot ready",donorNo:"no donor snapshot",
 verify:"Verify snapshot",snapshot:"Snapshot from device",deviceHint:"The device ID is the ECID read in DFU and is bound automatically. Snapshots are stored per ID under state/donors/ and are required before overwriting s1.",
 running:"Started. Output is in the console below.",busy:"A stage is running. Try again when it finishes.",cancelled:"Cancelled: the administrator password is required.",toConsole:"Show console",
 llbOk:"stock backed up",llbNo:"no stock backup","llb-status":"Check","llb-dfu":"Default to DFU","llb-restore":"Restore normal boot",llbHint:"“Default to DFU” replaces the LLB area with the boot logo, so the device stops in DFU on every power-on; pick any system above (stock iOS 12 included) and boot it. The stock LLB is backed up to state/llb/ whenever the IM4M is re-extracted; “Restore normal boot” writes it back.",llbDfuConfirm:"The LLB area will be replaced with the logo: the device will start in DFU by default and every system (including iOS 12) must be booted by this tool. Continue?",llbRestoreConfirm:"The LLB area will be restored from this device's stock backup, restoring normal boot. Continue?"},
"zh-TW":{title:"系統與分區",sub:"每個系統佔一對分區（System + Data），編號與分區號都取最小空號；s3 基頻永不格式化，s2 原機 Data 不給系統使用",
 gateTitle:"讀取裝置分區",gate:"本次尚未讀取裝置分區。新建系統、認領前先點「識別分區（裝置）」（裝置在 DFU 時會先自動進入 ramdisk）。",gateDone:"本次已讀取裝置分區。分區有變動（刪除、刷機）後請重新識別。",identify:"識別分區（裝置）",
 tSystems:"系統",cId:"系統",cSlices:"分區",cConfig:"設定",cStatus:"狀態",cAction:"操作",
 installed:"已安裝",planned:"未安裝",unverified:"待辨識",adopted:"認領",configUnknown:"設定未知（依目標預設）",bootNone:"啟動包未建置",bootStale:"啟動包過期",bootBuilt:"啟動包已建置",
 select:"切換到它",boot:"啟動",rebuild:"重建啟動包",delete:"刪除",noSystems:"還沒有系統。在頂部選「新建 iOS …」，執行寫入磁碟的階段時會在卡片上分配分區。",
 sysHint:"新建系統在主介面頂部下拉選單裡選；設定（feature、越獄方式、boot-args）在選項抽屜裡改，改完自動記入目前系統。",
 confirmBoot:"啟動會重新發送啟動鏈，裝置需進入 DFU。繼續？",confirmDelete:"刪除 {id}：裝置上的 s{sys}、s{data} 兩個卷會被刪除（s1 只清空），記錄與啟動包一併刪除。無法復原，繼續？",
 tOrphans:"裝置上未記錄的系統",cSystemVol:"System 卷",cDataVol:"Data 卷",adopt:"認領",orphanHint:"識別到的系統卷不屬於任何記錄（例如舊版本安裝的）。認領時會檢查 System 版本，並在 Data 卷寫入新系統編號。",
 confirmAdopt:"認領 iOS {v}：檢查 System 版本，並在 Data 卷寫入系統編號。繼續？",
 tSlices:"分區明細",cSlice:"分區",cVolume:"裝置上的卷",cBelongs:"屬於",cContent:"實際內容",empty:"（空）",format:"格式化",needDonor:"覆寫原機 12 System 前必須先完成 donor 快照",
 confirmFormat:"確認清空 {s} 的全部內容？此操作無法復原。",sliceHint:"分區隨系統一起分配與刪除；這裡唯讀，只有 s1/s2 原機分區可以單獨格式化。",
 tDevice:"裝置與 donor 快照",rebind:"改綁",deviceUnbound:"未綁定（連接裝置後自動綁定）",rebindConfirm:"改綁會把記錄切換到目前連接的裝置，原快照保留。確認？",donorOk:"donor 快照可用",donorNo:"donor 快照不可用",
 verify:"校驗快照",snapshot:"從裝置生成快照",deviceHint:"裝置 ID 是 DFU 階段讀取的 ECID，自動綁定。快照依它分目錄存放在 state/donors/，覆寫 s1 前必須有。",
 running:"已開始，輸出見下方主控台。",busy:"有階段正在執行，等它結束後再試。",cancelled:"已取消：需要管理員密碼。",toConsole:"查看主控台",
 llbOk:"已備份原版",llbNo:"無原版備份","llb-status":"查看","llb-dfu":"預設進 DFU","llb-restore":"恢復正常開機",llbHint:"「預設進 DFU」把 LLB 位置換成開機 logo，之後每次開機都停在 DFU，任何系統（含原機 12）都在上方選好再啟動。原版 LLB 在重新提取 IM4M 時自動備份到 state/llb/，「恢復正常開機」寫回它。",llbDfuConfirm:"LLB 位置將換成 logo：之後開機預設進 DFU，任何系統（含 iOS 12）都要經本工具啟動。繼續？",llbRestoreConfirm:"LLB 位置將寫回本機原版備份，恢復正常開機。繼續？"},
"ja":{title:"システムとパーティション",sub:"各システムはパーティションを 1 組（System + Data）使います。番号とパーティション番号は空いている最小のものを使います。s3 ベースバンドは決してフォーマットせず、s2（純正 Data）はシステムに使いません",
 gateTitle:"デバイスのパーティションを読み取る",gate:"このセッションではまだパーティションを読み取っていません。システムの新規作成や引き取りの前に「識別（デバイス）」を押してください（DFU のデバイスは先に ramdisk に入ります）。",gateDone:"このセッションでパーティションを読み取り済みです。削除や復元の後はもう一度識別してください。",identify:"識別（デバイス）",
 tSystems:"システム",cId:"システム",cSlices:"パーティション",cConfig:"構成",cStatus:"状態",cAction:"操作",
 installed:"インストール済み",planned:"未インストール",unverified:"未確認",adopted:"引き取り",configUnknown:"構成不明（ターゲット既定）",bootNone:"ブートチェーン未ビルド",bootStale:"ブートチェーンが古い",bootBuilt:"ブートチェーンビルド済み",
 select:"これに切り替え",boot:"起動",rebuild:"ブートチェーンを再ビルド",delete:"削除",noSystems:"まだシステムがありません。上部のメニューで「新規 iOS …」を選ぶと、書き込みステージの実行時にカード上でパーティションを割り当てます。",
 sysHint:"システムの新規作成は上部のメニューから。構成（feature、脱獄方式、boot-args）はオプションのドロワーで変更し、現在のシステムに自動で保存されます。",
 confirmBoot:"起動はブートチェーンを再送します。デバイスは DFU である必要があります。続けますか？",confirmDelete:"{id} を削除：デバイス上の s{sys} と s{data} を削除し（s1 は消去のみ）、記録とブートチェーンも削除します。元に戻せません。続けますか？",
 tOrphans:"記録のないシステム",cSystemVol:"System ボリューム",cDataVol:"Data ボリューム",adopt:"引き取る",orphanHint:"どの記録にも属さないシステムボリュームです（旧バージョンでインストールしたものなど）。引き取ると System のバージョンを確認し、Data に新しいシステム番号を書き込みます。",
 confirmAdopt:"iOS {v} を引き取ります：System のバージョンを確認し、Data にシステム番号を書き込みます。続けますか？",
 tSlices:"パーティション詳細",cSlice:"パーティション",cVolume:"デバイス上のボリューム",cBelongs:"所属",cContent:"実際の内容",empty:"（空）",format:"フォーマット",needDonor:"純正 iOS 12 の System を上書きする前に donor スナップショットが必要です",
 confirmFormat:"{s} の内容をすべて消去しますか？元に戻せません。",sliceHint:"パーティションはシステムと一緒に割り当て・削除されます。ここは読み取り専用で、単独でフォーマットできるのは純正の s1/s2 だけです。",
 tDevice:"デバイスと donor スナップショット",rebind:"再バインド",deviceUnbound:"未バインド（デバイス接続時に自動バインド）",rebindConfirm:"再バインドすると記録を接続中のデバイスに切り替えます。古いスナップショットは残ります。続けますか？",donorOk:"donor スナップショットあり",donorNo:"donor スナップショットなし",
 verify:"スナップショットを検証",snapshot:"デバイスから作成",deviceHint:"デバイス ID は DFU で読み取った ECID で、自動でバインドされます。スナップショットは ID ごとに state/donors/ に保存され、s1 を上書きする前に必要です。",
 running:"開始しました。出力は下のコンソールに表示されます。",busy:"ステージが実行中です。終わってからもう一度試してください。",cancelled:"キャンセルしました：管理者パスワードが必要です。",toConsole:"コンソールを表示",
 llbOk:"純正をバックアップ済み",llbNo:"純正バックアップなし","llb-status":"確認","llb-dfu":"既定で DFU 起動","llb-restore":"通常起動に戻す",llbHint:"「既定で DFU 起動」は LLB 領域を起動ロゴに置き換え、電源を入れるたびに DFU で止まるようにします。どのシステム（純正 iOS 12 を含む）も上で選んで起動します。純正 LLB は IM4M 再抽出時に state/llb/ へ自動バックアップされ、「通常起動に戻す」で書き戻します。",llbDfuConfirm:"LLB 領域をロゴに置き換えます。以後は既定で DFU に入り、どのシステム（iOS 12 を含む）もこのツールで起動する必要があります。続けますか？",llbRestoreConfirm:"LLB 領域をこのデバイスの純正バックアップで書き戻し、通常起動に戻します。続けますか？"},
};
/* ---------- 管理员密码（未以 sudo 启动时） ---------- */
function askPassword(what,bad){
 const d=$('pwdlg');
 $('pwnote').textContent=t('pw.note',{what});
 $('pwerr').hidden=!bad;
 $('pwinput').value='';
 d.returnValue='';
 d.showModal();
 $('pwinput').focus();
 return new Promise(res=>d.addEventListener('close',()=>{
  const pw=d.returnValue==='go'?$('pwinput').value:null;
  $('pwinput').value='';
  res(pw);
 },{once:true}));
}
$('pwinput').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('pwdlg').close('go')}});
function post(body){return {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}}
// 需要 root 的请求：本页面会话内记住已验证的管理员密码（只在内存里，刷新即失效），之后自动带上；
// 后端回 need-sudo / bad-password 时才弹窗。
let sudoPw=null;
async function postRoot(url,body,what){
 let pw=sudoPw;
 let r=await j(url,post(pw?{...body,password:pw}:body));
 while(r.reason==='need-sudo'||r.reason==='bad-password'){
  pw=await askPassword(what,r.reason==='bad-password');
  if(pw===null)return {ok:false,reason:'cancelled'};
  r=await j(url,post({...body,password:pw}));
 }
 if(pw&&r.reason!=='bad-password')sudoPw=pw;
 return r;
}
// 通用确认（复用 #dlg）；行列表留空时隐藏
function ask(title,note,sev){
 const dlg=$('dlg');
 dlg.dataset.sev=sev||'wipe';
 $('dlgtitle').textContent=title;
 $('dlgnote').textContent=note||'';
 $('dlgrows').replaceChildren();
 $('dlgrows').hidden=true;
 dlg.returnValue='';
 dlg.showModal();
 return new Promise(res=>dlg.addEventListener('close',()=>res(dlg.returnValue==='go'),{once:true}));
}

/* ---------- 系统与分区（弹窗） ---------- */
function vt(k,vars){
 const s=(VT[lang]||{})[k]??VT['zh-CN'][k]??k;
 return vars?s.replace(/\{(\w+)\}/g,(m,x)=>x in vars?vars[x]:m):s;
}
const vol=$('vol');
function applyVol(){for(const e of vol.querySelectorAll('[data-v]'))e.textContent=vt(e.dataset.v)}
function vbtn(text,onclick,disabled,title){
 const b=h('button',{type:'button',class:'btn sm'},text);
 b.disabled=!!disabled;
 if(title)b.title=title;
 b.addEventListener('click',onclick);
 return b;
}
function vmsg(text){$('vmsg').textContent=text||''}
let volumeRequest=0;
function clearIdentification(){
 if(!VS?.session_identified)return;
 ++volumeRequest;
 VS.session_identified=false;
 VS.identified={};
 VS.free=[];
 for(const r of Object.values(VS.systems)){
  if(r.installed){r.installed=false;r.install_status='unverified'}
  r.pair={};
 }
 fillSystems();renderVolSummary();vrender();
}
async function vload(){
 const request=++volumeRequest;
 try{
  const updated=await j('/api/slots');
  if(request!==volumeRequest)return;
  VS=updated;
  const changed=fillSystems();
  if(changed&&targetsLoaded)systemChanged();
  renderVolSummary();vrender();render();
 }catch(e){vmsg(t('notice.req',{msg:e.message}))}
}
function vrender(){
 if(!VS)return;
 $('vgatenote').textContent=vt(VS.session_identified?'gateDone':'gate');
 $('deviceText').textContent=VS.device_id||vt('deviceUnbound');
 const db=$('donorBadge');
 db.textContent=vt(VS.donor_ready?'donorOk':'donorNo');
 db.className='tag '+(VS.donor_ready?'okt':'edit');
 // 系统
 const rows=sortedIds().map(id=>{
  const r=VS.systems[id],c=r.config,b=r.boot;
  let status=vt(r.install_status);
  if(r.adopted)status+=' · '+vt('adopted');
  if(r.installed)status+=' · '+(!b?vt('bootNone'):b.stale?vt('bootStale'):vt('bootBuilt'));
  if(r.pair&&r.pair.status&&r.pair.status!=='ok')status+=' · '+(r.pair.status==='unknown'?'? ':'! ')+r.pair.note;
  const conf=[c.data_protection,c.jailbreak_mode,c.features.length+' features',c.bootargs?'boot-args':'',r.config_unknown?vt('configUnknown'):''].filter(Boolean).join(' · ');
  return h('tr',null,
   h('td',{class:'mono'},id+' · iOS '+r.os_version),
   h('td',{class:'mono'},'s'+r.system+' / s'+r.data),
   h('td',{class:'v-mut'},conf),
   h('td',{class:r.installed?(b&&!b.stale?'v-ok':'v-warn'):'v-mut'},status),
   h('td',{class:'vacts'},
    vbtn(vt('select'),()=>{vol.close();$('target').value=id;systemChanged()},selVal()===id),
    vbtn(vt('boot'),()=>vact({action:'boot',id},[vt('boot')+' · '+id,vt('confirmBoot'),'edit']),!r.bootable),
    vbtn(vt('rebuild'),()=>vact({action:'rebuild',id}),!r.bootable),
    vbtn(vt('delete'),()=>vact({action:'delete',id},[vt('delete')+' · '+id,vt('confirmDelete',{id,sys:r.system,data:r.data}),'wipe']))));
 });
 $('systems').replaceChildren(...(rows.length?rows:[h('tr',null,h('td',{colspan:'5',class:'v-mut'},vt('noSystems')))]));
 // 设备上有、但不属于任何系统的系统卷：可以认领
 const owned=new Set(Object.values(VS.systems).flatMap(r=>[r.system,r.data]));
 const ident=VS.identified||{};
 const loose=Object.keys(ident).map(Number).filter(n=>n>3&&!owned.has(n)||n===1&&!VS.native12&&!owned.has(1));
 const sysVols=loose.filter(n=>ident[n].kind==='System'&&VS.versions[ident[n].version]);
 const dataVols=loose.filter(n=>ident[n].kind!=='System');
 $('orphanbox').hidden=!sysVols.length;
 $('orphans').replaceChildren(...sysVols.map(n=>{
  const v=ident[n].version,name=ident[n].name||'';
  const guess=dataVols.find(m=>(ident[m].name||'')===name.replace(/^System/,'Data'))??dataVols.find(m=>m===n+1)??dataVols[0];
  const sel=h('select',{autocomplete:'off','aria-label':vt('cDataVol')},
   ...dataVols.map(m=>h('option',{value:String(m)},'s'+m+' · '+(ident[m].name||ident[m].kind||'?'))));
  if(guess!==undefined)sel.value=String(guess);
  return h('tr',null,
   h('td',{class:'mono'},'s'+n+' · '+name+' · iOS '+VS.versions[v].os_version),
   h('td',null,h('span',{class:'sel'},sel)),
   h('td',{class:'vacts'},vbtn(vt('adopt'),()=>vact({action:'adopt',version:v,system:'s'+n,data:'s'+sel.value},
    [vt('adopt')+' · s'+n,vt('confirmAdopt',{v:VS.versions[v].os_version}),'edit']),!dataVols.length)));
 }));
 // 分区明细（只读）；只有 s1/s2 原机分区保留格式化
 $('slices').replaceChildren(...VS.slices.map(row=>{
  const n=row.slice,idn=ident[n]||{};
  const vol=[idn.name,idn.kind&&idn.kind!==idn.name?idn.kind:'',idn.build,idn.marker?'['+idn.marker+']':''].filter(Boolean).join(' · ')||'—';
  const blocked=row.content==='12 Sys'&&!VS.donor_ready;
  return h('tr',null,
   h('td',{class:'mono'},'s'+n),
   h('td',{class:'mono'},vol),
   h('td',{class:'mono'},row.belongs||'—'),
   h('td',{class:'mono'},row.known?(row.content||vt('empty')):'—'),
   h('td',{class:'vacts'},...(n===1||n===2?[vbtn(vt('format'),()=>vact({action:'format',slice:'s'+n},
    [vt('format')+' · s'+n,vt('confirmFormat',{s:'s'+n}),'wipe']),blocked,blocked?vt('needDonor'):row.protection.why)]:[])));
 }));
}
// 设备操作交给 refract.py slots：输出进主控制台，结束后刷新
async function vact(body,confirmSpec){
 if(isBusy()){vmsg(vt('busy'));return}
 body={...body,target:curTarget()};
 if(confirmSpec&&!(await ask(...confirmSpec)))return;
 let r;
 try{r=await postRoot('/api/slots/run',body,vt(body.action))}
 catch(e){vmsg(t('notice.req',{msg:e.message}));return}
 if(r.reason==='cancelled'){vmsg(vt('cancelled'));return}
 vmsg(r.ok?vt('running'):r.reason==='busy'?vt('busy'):(r.reason||''));
 await pull();
}
$('btnRebind').addEventListener('click',()=>vact({action:'rebind'},[vt('rebind'),vt('rebindConfirm'),'edit']));
$('btnVerify').addEventListener('click',()=>vact({action:'verify'}));
$('btnSnapshot').addEventListener('click',()=>vact({action:'snapshot'}));
$('btnIdentify').addEventListener('click',()=>vact({action:'identify'}));
$('vol2console').addEventListener('click',()=>{vol.close();$('logpanel').scrollIntoView({block:'nearest'})});
$('openvol').addEventListener('click',()=>{drawer.close();openVol()});
function renderVolSummary(){$('volsum').textContent=VS?sysText():'';renderFlags()}
function openVol(){vmsg('');if(!vol.open)vol.showModal();vload()}

$('closevol').addEventListener('click',()=>vol.close());
vol.addEventListener('click',e=>{if(e.target===vol)vol.close()});
vol.addEventListener('close',()=>{
 if(location.hash==='#volumes')history.replaceState(null,'',location.pathname);
});

/* ---------- 启动 ---------- */
async function loop(){
 await pull();
 if(!targetsLoaded&&state.online)loadTargets().catch(()=>{});
 setTimeout(loop,500);
}
$('lang').replaceChildren(...LANGS.map(([v,n])=>{const o=h('option',{value:v},n);return o}));
$('lang').value=lang;
$('lang').addEventListener('change',e=>{
 lang=e.target.value;
 try{localStorage.setItem('n56-lang',lang)}catch(err){}
 applyStatic();mkStages();
 if(featMsg)$('feats').textContent=t(featMsg);
 refreshFeats();renderFlags();renderLogMeta();renderNotice();render();
 applyVol();if(VS)fillSystems();allocKey='';vrender();renderVolSummary();render();
});
applyStatic();applyVol();mkStages();render();refreshFeats();loop();
if(location.hash==='#volumes')openVol();
setInterval(tickTimer,250);
</script></body></html>"""


# ---------------------------------------------------------------- 系统与分区
# 系统记录（core/slots.py）的读写。改记录不碰设备；设备操作交给 refract.py slots 执行，输出进主控制台。

def systems_payload():
    from core import slots
    from core.slots_cli import STATE_PATH, donor_ready
    state = slots.load_state(STATE_PATH)
    identified = slots.current_identification(state)
    by_index = None if identified is None else {int(k): v for k, v in identified.items()}
    versions = {}
    for version, name in slots.VERSION_TARGETS.items():
        t = load_target(name)
        versions[version] = {"target": name, "os_version": t.get("os_version", ""),
                             "dp": t.get("data_protection", "encrypted"),
                             "dp_modes": t.get("data_protection_modes", ["encrypted"]),
                             "bootargs": t.get("bootargs", "")}
    systems = {}
    for sid, record in state["systems"].items():
        install_status, status, note = slots.installation_status(state, sid, by_index)
        systems[sid] = {**record, "target": slots.VERSION_TARGETS[record["version"]],
                        "os_version": versions[record["version"]]["os_version"],
                        "installed": install_status == "installed", "install_status": install_status,
                        "bootable": record["installed"] and status != "mismatch",
                        "pair": {"status": status, "note": note}}
    device_id = state.get("device_id")
    return {
        "device_id": device_id,
        "donor_ready": donor_ready(state),
        "llb_backup": bool(device_id) and os.path.exists(os.path.join(targetmod.state_dir(), "llb", device_id, "llb.img4")),
        "session_identified": identified is not None,
        "identified": identified or {},
        "native12": slots.content_of(state, slots.ORIGINAL_SLICES[0]) == slots.purpose(slots.NATIVE, "Sys"),
        "systems": systems,
        "slices": slots.slice_table(state, identified),
        "free": slots.free_slices(state, identified, 6) if identified else [],
        "versions": versions,
    }


def systems_new(body):
    """新建系统记录（卡片上确认分区时）。分区必须基于本次服务里读到的设备分区。"""
    from core import slots
    from core.slots_cli import STATE_PATH
    if not identification_is_current():
        return {"ok": False, "error": "先读取设备分区"}
    holder = {}
    try:
        version = str(body.get("version", ""))
        config = {**slots.default_config(version), **(body.get("config") or {})}

        def apply(state):
            new, holder["id"] = slots.new_system(state, version, int(body["system"]), int(body["data"]), config)
            return new
        slots.mutate(STATE_PATH, apply)
    except (slots.SlotError, KeyError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "id": holder["id"]}


def systems_update(body):
    """改系统：未装时可改分区；配置（feature、越狱方式、boot-args、未装时的 Data 加密）随时可改。"""
    from core import slots
    from core.slots_cli import STATE_PATH
    sid = body.get("id", "")
    try:
        def apply(state):
            if "system" in body and "data" in body:
                if slots.current_identification(state) is None:
                    raise slots.SlotError("先读取设备分区")
                state = slots.set_slices(state, sid, int(body["system"]), int(body["data"]))
            if body.get("config"):
                state = slots.set_config(state, sid, body["config"])
            return state
        slots.mutate(STATE_PATH, apply)
    except (slots.SlotError, KeyError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True}


# identify、verify 只读设备、只写本机记录，不需要 root
SLOT_RUN_SUDO = {"snapshot", "format", "delete", "adopt", "rebind", "boot", "rebuild"}


def slots_run_args(body):
    from core import slots
    action = body.get("action")
    py = sys.executable
    cli = os.path.join(REPO, "refract.py")
    base = [py, cli, "slots"]
    # 设备操作走当前选中系统那个版本的 ramdisk（端口随目标）
    if body.get("target") in slots.VERSION_TARGETS.values():
        base += ["--target", body["target"]]
    simple = {"snapshot": ["snapshot"], "verify": ["verify"], "rebind": ["rebind-device"], "identify": ["identify"]}
    if action in simple:
        return base + simple[action]
    if action == "format":
        return base + ["format", body.get("slice", "")]
    if action in ("delete", "boot", "rebuild"):
        return base + [action, body.get("id", "")]
    if action == "adopt":
        return base + ["adopt", body.get("version", ""), body.get("system", ""), body.get("data", "")]
    if action in ("llb-status", "llb-dfu", "llb-restore"):
        return [py, cli, "llb", action[4:]]
    return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            page = PAGE.replace("%STAGES%", json.dumps(STAGES))
            return self._send(200, page, "text/html")
        if u.path == "/api/targets":
            return self._send(200, list_targets())
        if u.path == "/api/features":
            t = parse_qs(u.query).get("target", ["n56-ios13"])[0]
            sel, allf = target_features(t)
            return self._send(200, {"sel": sel, "all": allf, "jailbreak": jailbreak_metadata(load_target(t))})
        if u.path == "/api/log":
            off = int(parse_qs(u.query).get("off", ["0"])[0])
            lines, total = RUNNER.since(off)
            started = RUNNER.started if RUNNER.running() else 0
            return self._send(200, {"lines": lines, "off": total, "started": started,
                                    "running": RUNNER.running(),
                                    "session_identified": identification_is_current()})
        if u.path == "/volumes":
            # 旧的独立页面：已并入主页面的弹窗
            self.send_response(302)
            self.send_header("Location", "/#volumes")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if u.path == "/api/slots":
            return self._send(200, systems_payload())
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/stop":
            RUNNER.stop()
            return self._send(200, {"ok": True})
        if u.path.startswith("/api/slots") or u.path.startswith("/api/systems"):
            return self._slots_post(u.path)
        if u.path == "/api/run":
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            if body["stage"] in SYSTEM_STAGES and not body.get("system"):
                return self._send(200, {"ok": False, "reason": "need-system"})
            try:
                # 原机 12 不对应任何系统记录：走 slots boot 12（按当前 IM4M 签 12.5.8 原版组件）
                native = body["stage"] == "boot" and body.get("system") == "12"
                if native and body.get("dry"):
                    raise ValueError("iOS 12 启动没有 dry-run")
                args = slots_run_args({"action": "boot", "id": "12"}) if native else self._build_args(body)
            except (ValueError, SystemExit) as exc:
                return self._send(400, {"ok": False, "reason": getattr(exc, "message", str(exc))})
            needs_root = body["stage"] in SUDO_STAGES or (body["stage"] in RAMDISK_STAGES and stale_root_proxies())
            if needs_root and not body.get("dry"):
                return self._send(200, start_privileged(args, body, body["stage"]))
            ok = RUNNER.start(args)
            return self._send(200, {"ok": ok})
        return self._send(404, {"error": "not found"})

    def _json_body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def _slots_post(self, path):
        body = self._json_body()
        if path == "/api/systems/new":
            return self._send(200, systems_new(body))
        if path == "/api/systems/update":
            return self._send(200, systems_update(body))
        if path == "/api/slots/run":
            action = body.get("action")
            tail = slots_run_args(body)
            if tail is None:
                return self._send(400, {"ok": False, "reason": "unknown-action"})
            needs_ramdisk = action == "identify" or action.startswith("llb-")
            if action in SLOT_RUN_SUDO or (needs_ramdisk and stale_root_proxies()):
                return self._send(200, start_privileged(tail, body, action))
            ok = RUNNER.start(tail)
            return self._send(200, {"ok": ok, "reason": "" if ok else "busy"})
        return self._send(404, {"error": "not found"})

    def _build_args(self, b):
        """有系统时只传 --system：feature、越狱方式、Data 加密、boot-args 都取自系统记录。
        没有系统（新建前的草稿）只跑不作用于系统的阶段，带上抽屉里的 feature 预览。"""
        a = [sys.executable, os.path.join(REPO, "refract.py"), b["stage"]]
        if b.get("system"):
            a += ["--system", b["system"]]
        else:
            a += ["--target", b.get("target") or "n56-ios13"]
            if "features" in b and b["stage"] == "list":
                a += ["--features", ",".join(b["features"])]
                if b.get("jailbreak_mode"):
                    a += ["--jailbreak-mode", b["jailbreak_mode"]]
        if b.get("dry"):
            a.append("--dry-run")
        if b.get("manual"):
            a.append("--allow-manual")
        if b.get("recreatedb") and b.get("system") and b["stage"] in {"all", "patch-rootfs"}:
            a.append("--recreate-data-b")
        if b.get("noid"):
            a.append("--no-identity-check")
        if b["stage"] == "all" and b.get("llb_mode") in ("dfu", "restore"):
            a += ["--llb", b["llb_mode"]]
        if (b.get("n66ipsw") or "").strip():
            a += ["--n66-ipsw", b["n66ipsw"].strip()]
        if (b.get("j96ipsw") or "").strip():
            a += ["--j96-ipsw", b["j96ipsw"].strip()]
        return a

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8756)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}"
    print(f"Refract GUI: {url}  (Ctrl-C 退出)")
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n退出。")


if __name__ == "__main__":
    main()
