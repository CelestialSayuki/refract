"""统一彩色日志，沿用 master 脚本的 [*]/[!]/[ERROR] 风格。

进度（progress）一个步骤只占一行：
- 终端：同一行原地刷新进度条；期间的 [!] 警告临时盖在这一行上，下一次进度更新就回到进度条。
- GUI（环境变量 REFRACT_GUI=1）：输出 `[%] 已完成/总量 单位|说明` 行，前端渲染成原地更新的进度条，
  警告在进度条上闪一下；约每 0.25 秒一行。
- 其他（重定向到文件）：每前进 10% 或隔 60 秒才写一行，警告照常逐条写。
"""
import os
import sys
import time

_G, _Y, _R, _N = "\033[0;32m", "\033[1;33m", "\033[0;31m", "\033[0m"
_C = sys.stderr.isatty()
_GUI = os.environ.get("REFRACT_GUI") == "1"
_BAR = 28

_prog = None        # 进行中的进度：{"label", "unit", "shown", "t"}


def _c(code, s):
    return f"{code}{s}{_N}" if _C else s


def _break():
    """终端上进度行还停着：先换行，后面的普通输出另起一行。"""
    global _prog
    if _prog and _C:
        print(file=sys.stderr, flush=True)
    _prog = None


def log(msg):
    _break()
    print(_c(_G, "[*]"), msg, file=sys.stderr, flush=True)


def warn(msg):
    if _prog and _C:
        print("\r\033[K" + _c(_Y, "[!]"), msg, end="", file=sys.stderr, flush=True)
        return
    if not (_prog and _GUI):
        _break()
    print(_c(_Y, "[!]"), msg, file=sys.stderr, flush=True)


def step(n, total, msg):
    _break()
    print(_c(_G, f"[{n}/{total}]"), msg, file=sys.stderr, flush=True)


def stage(name):
    """端到端进入子阶段；GUI 靠这一行更新节点，格式改动要同步 web/static/js/run.js 的 SUB。"""
    _break()
    print(f"[>] {name}", file=sys.stderr, flush=True)


def progress(label, done, total, unit="MiB", scale=20):
    """步骤进度：done/total 为原始量（字节等），显示时右移 scale 位（默认换算成 MiB）。一眨眼就写完的不显示。
    按 MiB 算的带上速度：进行中是最近 10 秒左右的，写完时是全程平均。"""
    global _prog
    if unit == "MiB" and total >> scale < 8:
        return
    now = time.monotonic()
    shown_done, shown_total = done >> scale, max(total >> scale, 1)
    pct = min(done * 100 // total, 100) if total else 100
    final = done >= total
    if _prog is None or _prog["label"] != label:
        _break()
        _prog = {"label": label, "pct": -100, "t": 0.0, "seen": [(now, done)], "first": (now, done)}
    seen = _prog["seen"]
    seen.append((now, done))
    while len(seen) > 2 and now - seen[1][0] >= 10:
        seen.pop(0)
    since, start = _prog["first"] if final else seen[0]
    speed = f" {(done - start) / (now - since) / (1 << 20):.1f} MiB/s" if unit == "MiB" and now - since >= .5 and done > start else ""
    if _C:
        fill = _BAR * pct // 100
        print(f"\r\033[K{_c(_G, '[*]')} [{'#' * fill}{'.' * (_BAR - fill)}] {pct:3d}%  "
              f"{shown_done}/{shown_total} {unit}{speed and ' ' + speed}  {label}", end="", file=sys.stderr, flush=True)
    elif _GUI:
        if final or now - _prog["t"] >= 0.25:
            print(f"[%] {shown_done}/{shown_total} {unit}{speed}|{label}", file=sys.stderr, flush=True)
            _prog["t"] = now
    elif final or pct - _prog["pct"] >= 10 or now - _prog["t"] >= 60:
        print(f"[*]   {label} {pct}%  {shown_done}/{shown_total} {unit}{speed and ' ' + speed}", file=sys.stderr, flush=True)
        _prog.update(pct=pct, t=now)
    if final:
        _break()


class Die(SystemExit):
    """受控失败：带非零退出码，GUI/CLI 都能捕获。"""


def die(msg):
    _break()
    print(_c(_R, "[ERROR]"), msg, file=sys.stderr, flush=True)
    err = Die(1)
    err.message = str(msg)  # 供离线校验等调用方读取原因
    raise err
