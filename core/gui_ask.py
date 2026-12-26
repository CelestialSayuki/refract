"""网页界面下向页面提问：问题打到输出里，回答从启动时存下的 stdin 读。"""
import os

MARK = "\x02ask\x02"
_answers = None


def take_stdin():
    """启动时调用。页面的回答管道另存一份，fd 0 换成 /dev/null：里面起的 ssh 等子进程读到管道会卡住。"""
    global _answers
    if os.environ.get("REFRACT_GUI") == "1" and _answers is None:
        _answers = os.fdopen(os.dup(0))
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)


def ask(*fields):
    """不在网页界面下返回 None；页面答应返回 True，否则 False。"""
    if _answers is None:
        return None
    print(MARK + "\t".join(str(f) for f in fields), flush=True)
    for line in iter(_answers.readline, ""):
        if line.startswith(MARK):           # 免密 sudo 不读密码，那一行会落到这里，跳过
            return line.strip() == MARK + "y"
    return False
