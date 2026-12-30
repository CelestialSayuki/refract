"""需要 root 的阶段：不是 root 启动时，用页面上输入的管理员密码经 sudo 跑那一个阶段。"""
import os
import subprocess

from web.paths import REPO
from web.runner import RUNNER

IPROXY = os.path.join(REPO, "tools/SSHRD_Script/Darwin/iproxy")


def stale_root_proxies():
    """之前 sudo 跑留下的本项目 iproxy 属于 root，普通用户结束不了，要先拿到密码。"""
    out = subprocess.run(["ps", "-axo", "user=,command="], capture_output=True, text=True).stdout
    rows = (line.split(None, 1) for line in out.splitlines())
    return any(len(row) == 2 and row[0] == "root" and row[1].startswith(IPROXY + " ") for row in rows)


def password_ok(password):
    """先验证密码（-k：不沿用缓存的授权），错了就不启动任何东西。"""
    try:
        return subprocess.run(["sudo", "-S", "-k", "-v", "-p", ""], input=password + "\n",
                              capture_output=True, text=True, timeout=20).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def start(args, what, password=None, needs_root=False, theme=None):
    """起一个阶段。reason：need-sudo（要密码）、bad-password、busy。"""
    if not needs_root or os.geteuid() == 0:
        password = None
    elif not password:
        return {"ok": False, "reason": "need-sudo"}
    elif not password_ok(password):
        RUNNER.put(f"[!] {what}：管理员密码不正确。\n")
        return {"ok": False, "reason": "bad-password"}
    ok = RUNNER.start(args, password=password, theme=theme)
    return {"ok": ok, "reason": "" if ok else "busy"}
