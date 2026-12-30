"""串行跑阶段：每个阶段是一个子进程，输出进内存缓冲，页面按行号拉取。"""
import os
import signal
import subprocess
import threading
import time

from core.gui_ask import MARK
from web.paths import REPO


class Runner:
    KEEP = 20000        # 串口一直在写，缓冲只留最近 KEEP~2*KEEP 行；行号是绝对的（base + 下标）

    def __init__(self):
        self.lines = []
        self.base = 0
        self.proc = None
        self.started = 0.0          # 本次阶段开始的 epoch 秒，页面刷新后计时仍准
        self.lock = threading.Lock()
        self.start_lock = threading.Lock()
        self.starting = False       # 已接下、子进程还没起来：也算在跑，防双击起两个
        self.cancelled = False      # starting 期间按了停止
        self.before_start = None    # 每次起跑前的回调（串口据此换文件）
        self.question = None        # 子进程正在等页面回答的问题
        self.asked = 0

    def running(self):
        return self.starting or (self.proc is not None and self.proc.poll() is None)

    def put(self, text):
        with self.lock:
            self.lines.append(text)
            if len(self.lines) > 2 * self.KEEP:
                drop = len(self.lines) - self.KEEP
                del self.lines[:drop]
                self.base += drop

    def since(self, off):
        with self.lock:
            return self.lines[max(off - self.base, 0):], self.base + len(self.lines)

    def answer(self, qid, yes):
        with self.lock:
            question, proc = self.question, self.proc
            if not question or question["id"] != qid:
                return False
            self.question = None
        try:
            proc.stdin.write(MARK + ("y\n" if yes else "n\n"))
            proc.stdin.flush()
        except (OSError, ValueError):       # 阶段已经结束
            return False
        return True

    def start(self, args, password=None, theme=None):
        """password：用 sudo -S 跑这一个阶段，只写进 sudo 的 stdin 一次，不记录、不保留。theme：页面当前配色，开机图跟着用。"""
        with self.start_lock:       # 检查与占位要原子
            if self.running():
                self.put("[!] 有阶段正在运行。\n")
                return False
            self.starting = True
            self.cancelled = False
        try:
            self.started = time.time()
            self.put("\n$ " + ("sudo " if password else "") + " ".join(args) + "\n")
            if self.before_start:
                self.before_start(args)
            threading.Thread(target=self._run, args=(args, password, theme), daemon=True).start()
        except BaseException:
            self.starting = False   # 线程没起来，_run 不会复位
            raise
        return True

    def _run(self, args, password, theme):
        env = {"REFRACT_GUI": "1", "REFRACT_THEME": "dark" if theme == "dark" else "light"}
        command = ["sudo", "-k", "-S", "-p", "", "--", "env", *(f"{k}={v}" for k, v in env.items()), *args] if password else args    # sudo 会丢环境变量
        # Popen 与 starting 复位在同一把锁里：stop() 看到的要么是"还没启动"，要么是新进程
        with self.start_lock:
            try:
                if self.cancelled:
                    self.put("[!] 已在启动前停止，阶段没有运行。\n")
                    self.put("[*] 阶段结束，退出码 130\n")
                    return
                proc = self.proc = subprocess.Popen(
                    command, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1, text=True,
                    env={**os.environ, **env}, stdin=subprocess.PIPE)
            except Exception as exc:
                self.put(f"[ERROR] 启动失败：{exc}\n")
                return
            finally:
                self.starting = False
        if password:
            try:
                proc.stdin.write(password + "\n")
                proc.stdin.flush()      # 管道留着回答提问
            except OSError as exc:
                self.put(f"[ERROR] 密码没能交给 sudo：{exc}\n")
        for line in proc.stdout:
            head, mark, fields = line.partition(MARK)
            if mark:
                self.asked += 1
                self.question = {"id": self.asked, "fields": fields.rstrip("\n").split("\t")}
                line = head
            if line:
                self.put(line)
        self.question = None
        code = proc.wait()
        try:
            proc.stdin.close()
        except OSError:
            pass
        self.put(f"[*] 阶段结束，退出码 {code}\n")

    def stop(self):
        with self.start_lock:
            if self.starting:
                self.cancelled = True
                self.put("[!] 已请求停止（阶段还没启动，取消启动）。\n")
                return
            proc = self.proc
        if proc is not None and proc.poll() is None:
            children = _descendants(proc.pid)
            proc.terminate()
            self.put("[!] 已请求停止。\n")
            threading.Thread(target=_reap, args=(proc, children), daemon=True).start()


def _descendants(pid):
    """pid 的全部子孙进程 {pid: 启动时间}。"""
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,lstart="], capture_output=True, text=True).stdout
    rows = [line.split(None, 2) for line in out.splitlines()]
    found, parents = {}, {str(pid)}
    while parents:
        level = {child: started for child, parent, started in rows if parent in parents and child not in found}
        found.update(level)
        parents = set(level)
    return found


def _reap(proc, children):
    """主进程收尾退出后，把它留下的子进程也结束：它们占着输出管道，页面会一直以为没停下。"""
    proc.wait()
    alive = dict(line.split(None, 1) for line in subprocess.run(
        ["ps", "-axo", "pid=,lstart="], capture_output=True, text=True).stdout.splitlines())
    for pid, started in children.items():
        if alive.get(pid, "").strip() == started.strip():
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass


RUNNER = Runner()
