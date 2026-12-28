"""用 fork 把互相独立的活分给多个核：子进程直接继承父进程已经解析好的内核与缓存，不用序列化输入，只把结果传回来。"""
import atexit
import contextlib
import fcntl
import gc
import os
import pickle
import resource
import signal
import threading
import time
import traceback
from pathlib import Path
from multiprocessing import connection, get_context, util  # noqa: F401 —— util 先登记它的退出回调，_stop 才会排在它前面跑

FORK = get_context("fork")
CORES = os.cpu_count()


def _more_files():
    """macOS 终端默认每个进程只能开 256 个文件；relay 一次把全部元素的管道都开着，要一千来个。"""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = 8192 if hard == resource.RLIM_INFINITY else min(hard, 8192)
    if soft != resource.RLIM_INFINITY and soft < want:
        resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))


_more_files()


def _follow():
    """父进程没了就跟着退出：父进程被杀时来不及结束子进程，子进程的子进程更没人管，会一直占着核。"""
    parent = os.getppid()

    def check(*_):
        if os.getppid() != parent or parent == 1:
            os._exit(1)
    signal.signal(signal.SIGALRM, check)
    signal.setitimer(signal.ITIMER_REAL, 1, 1)


os.register_at_fork(after_in_child=_follow)


# ---- 核心名额：同时跑的几个构建（包括别的工作副本）合起来，在算的子进程不超过核数。每个名额是一个文件锁，进程没了内核自动放掉。
# 只有正在算的占名额；等别的子进程、等接力棒时先让出来，所以不会互相等死。
SLOTS = f"/tmp/refract-cores-{os.getuid()}"
_held = []                                                              # 本进程占着的 (fd, 所属进程号)


def _try_slot():
    for i in range(CORES):
        fd = os.open(f"{SLOTS}/{(i + os.getpid()) % CORES}", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            os.close(fd)
    return None


def _mine():
    """fork 时继承来的描述符不是自己的名额，关掉（不影响父进程的锁）。"""
    for fd, pid in _held[:]:
        if pid != os.getpid():
            os.close(fd)
            _held.remove((fd, pid))
    return _held


def _free(fd):
    fcntl.flock(fd, fcntl.LOCK_UN)                                      # 别的子进程可能还继承着这个描述符，光关掉放不掉锁
    os.close(fd)


def _take():
    os.makedirs(SLOTS, exist_ok=True)
    wait = 0.002
    while (fd := _try_slot()) is None:
        time.sleep(wait)
        wait = min(wait * 1.5, 0.05)
    _held.append((fd, os.getpid()))


@contextlib.contextmanager
def core():
    """占一个名额再算；已经占着就直接算。"""
    if _mine():
        yield
        return
    _take()
    try:
        yield
    finally:
        _free(_held.pop()[0])


@contextlib.contextmanager
def idle():
    """等别人的时候把名额让出来，等完再要回来。"""
    if not _mine():
        yield
        return
    _free(_held.pop()[0])
    try:
        yield
    finally:
        _take()


@contextlib.contextmanager
def spare(most=CORES):
    """给原生代码的线程要名额：空着几个用几个，至少 1 个线程，不等。"""
    _mine()
    extra = []
    if most > 1:
        os.makedirs(SLOTS, exist_ok=True)
    while len(extra) < most - 1 and (fd := _try_slot()) is not None:
        extra.append(fd)
    try:
        yield 1 + len(extra)
    finally:
        for fd in extra:
            _free(fd)


_reading = {}                                                           # 本进程正在用的派生数据 {锁文件: 打开的文件}


def shared(lock, fresh, make):
    """几个构建共用的一套派生数据：fresh() 不成立就 make() 重做，一次一个进程，后来的等它做完直接用。
    之后一直占着读锁到进程结束：另一份代码要重做这套数据时先等着，不会把正在读的换掉。"""
    lock = Path(lock)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as turn:
        fcntl.flock(turn, fcntl.LOCK_EX)                                # 排队：下面读锁换写锁的空当里别人插不进来
        if lock not in _reading:
            _reading[lock] = open(f"{lock}.read", "w")
        held = _reading[lock]
        fcntl.flock(held, fcntl.LOCK_SH)
        if fresh():
            return None
        fcntl.flock(held, fcntl.LOCK_EX)
        try:
            return make()
        finally:
            fcntl.flock(held, fcntl.LOCK_SH)


def put(path, text):
    """整个写好再换上：别的进程不会读到半截。"""
    path = Path(path)
    part = path.with_name(f"{path.name}.{os.getpid()}")
    part.write_text(text)
    part.replace(path)


_STARTED = []                                                           # 本进程开的子进程


@atexit.register
def _stop():
    """某个任务出错提前退出时，其余子进程可能正卡在写管道上，multiprocessing 会一直等它们：先结束掉。"""
    for pid, process in _STARTED:
        if pid == os.getpid() and process.is_alive():
            process.terminate()


def _finish(process):
    """等子进程退出，放掉它占的两个描述符。"""
    process.join()
    _STARTED.remove((os.getpid(), process))
    process.close()


class Task:
    """子进程里算一件事。start 可以在别的子进程里调（谁调谁 fork，继承它那一刻的状态），result 在建 Task 的进程里取；
    work 抛的异常在 result 处重新抛出。"""

    def __init__(self):
        self.pipe, self._child = FORK.Pipe(duplex=False)

    def start(self, work, room=True):
        """room=False：这个活自己管什么时候占核心名额（relay）。"""
        process = FORK.Process(target=self._run, args=(work, room))
        process.start()
        _STARTED.append((os.getpid(), process))
        return process

    def _run(self, work, room=True):
        gc.disable()                                                     # 算完就退出，不用回收
        _mine()
        try:
            with core() if room else contextlib.nullcontext():
                out = True, work()
        except Exception as e:                                          # 连同出错位置一起送回去
            e.add_note("子进程：\n" + traceback.format_exc())
            out = False, e
        self._child.send_bytes(pickle.dumps(out, pickle.HIGHEST_PROTOCOL))

    def result(self):
        self._child.close()                                              # 自己不留写端：子进程没交结果就退出时，读端立刻报 EOFError
        with idle():
            raw = self.pipe.recv_bytes()
        ok, value = pickle.loads(raw)
        self.pipe.close()
        if not ok:
            raise value
        return value


def fork_map(work, items, cost=None):
    """[work(x) for x in items]：最多开 CORES 个子进程，谁闲下来谁领下一个；cost(x) 大的先领。"""
    items = list(items)
    if not items:
        return []
    queue, ticket = os.pipe()                                           # 每个元素的序号写进管道，领到底就读到头
    os.write(ticket, b"".join(i.to_bytes(4, "little") for i in (sorted(range(len(items)), key=lambda i: -cost(items[i])) if cost else range(len(items)))))
    os.close(ticket)

    def some():
        mine = []
        while number := os.read(queue, 4):
            i = int.from_bytes(number, "little")
            mine.append((i, work(items[i])))
        return mine
    out, running = [None] * len(items), {}
    for _ in range(min(CORES, len(items))):
        task = Task()
        running[task.pipe] = task, task.start(some)
    os.close(queue)
    while running:
        with idle():
            done = connection.wait(list(running))
        for pipe in done:
            task, process = running.pop(pipe)
            for i, result in task.result():
                out[i] = result
            _finish(process)
    return out


def relay(items, ready, step, after, baton, cost=None):
    """一串前后相接的活，能提前算和能事后查的都并行，只有 step 按顺序接力。每个元素一个子进程：

        准备 = ready(x)；等到前一个交棒；新棒, 半成品 = step(x, 准备, 棒)；交棒；结果 = after(x, 半成品)

    返回 ([结果], 最后的棒)。step 抛的异常就地重新抛出；要跳过失败的，step 自己接住并原样交回旧棒。"""
    items = list(items)
    pipes = [FORK.Pipe(duplex=False) for _ in range(len(items) + 1)]

    def run(i):
        with core():                                                     # 接力那一段不占名额，免得后面的把前面的堵住
            prepared = ready(items[i])
        held = pickle.loads(pipes[i][0].recv_bytes())
        held, half = step(items[i], prepared, held)
        pipes[i + 1][1].send_bytes(pickle.dumps(held, pickle.HIGHEST_PROTOCOL))
        with core():
            return after(items[i], half)
    heavy = sorted(range(len(items)), key=lambda i: -cost(items[i]))[:CORES // 2] if cost else []
    running = {}
    for i in [*heavy, *(i for i in range(len(items)) if i not in heavy)]:   # 重的先算，不让它们拖住接力
        task = Task()
        process = task.start(lambda i=i: run(i), room=False)
        task._child.close()
        running[task.pipe] = i, task, process
    out = [None] * len(items)
    feeder = threading.Thread(target=lambda: pipes[0][1].send_bytes(pickle.dumps(baton, pickle.HIGHEST_PROTOCOL)), daemon=True)
    feeder.start()
    last = []
    reader = threading.Thread(target=lambda: last.append(pipes[-1][0].recv_bytes()), daemon=True)
    reader.start()
    while running:
        ends = {process.sentinel: pipe for pipe, (_, _, process) in running.items()}
        with idle():
            finished = connection.wait([*running, *ends])
        for ready_end in finished:
            pipe = ends.get(ready_end, ready_end)
            if pipe not in running:
                continue
            i, task, process = running.pop(pipe)
            if not pipe.poll():
                raise RuntimeError(f"{items[i]}：子进程没交结果就退出了")
            ok, value = pickle.loads(pipe.recv_bytes())
            if not ok:
                raise value
            out[i] = value
            _finish(process)
    reader.join()
    return out, pickle.loads(last[0])
