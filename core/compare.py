"""refract.py compare：两份代码各离线建一次 iBSS / iBEC / 设备树 / 内核，逐字节比较，列出哪里变了。

改了内核补丁、重构或合并 PR 前后用：
  refract.py compare --device j81                                   # origin/master 和当前工作目录（含没提交的改动）比，这台设备的全部系统
  refract.py compare --target j81-macos12 --target j72-ios15        # 只比这几个目标
  refract.py compare 5f16704 7edba47 --target j81-macos12           # 比两个提交

几个目标、新旧两份同时建，按写的次序报结果。
不碰设备，不要 IM4M（比的是签名前的内容），不读也不写系统记录；产物在临时目录，比完就删，--keep 留下。
不比 TrustCache：它要 patch-rootfs 的产物。iBSS / iBEC 要设备解密过一次（state/ 里有）才比。
全部相同时退出码 0，有不同是 1，建不出来是 2。
"""
import argparse
import bisect
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
PARTS = ("iBSS", "iBEC", "DT", "KC")
SHARED = ("donors", "ipsw", "state", "tools/bin", "tools/apfs-fuse", "tools/ldid")      # 不入库的输入
SHOW = 40
MEMORY = 3 << 30                      # 每份构建留多少内存，决定同时建几份
running = set()                       # 正在建的子进程


def child(name, out):
    """在当前目录那份代码里建 name，签名前的内容写到 out/<组件>.raw。"""
    sys.path[0] = os.getcwd()
    from core import target
    target.use(name.rpartition("-")[0])
    import refract
    from core import slots
    version = next(v for v, t in slots.VERSION_TARGETS.items() if t == name)
    args = refract.build_parser().parse_args(
        ["build", "--system", f"new:{version}", "--slices", "1/2", "--allow-experimental", "--workdir", os.path.join(out, "work")])
    ctx, _, flow = refract.make_flow(args)
    os.makedirs(ctx.work, exist_ok=True)
    flow._pack_kc = lambda raw, path: shutil.copyfile(raw, path)
    flow.t.img4_sign = lambda raw, path, *_: shutil.copyfile(raw, path)
    ctx.t["tools"].update(gaster="/usr/bin/false", irecovery="/usr/bin/false")       # 绝不碰设备
    from core import firmware
    decrypted = all(firmware.iboot_path(ctx, key).exists() for key in firmware.IBOOT)
    try:
        for part in PARTS if decrypted else PARTS[2:]:
            getattr(flow, f"_build_{part.lower()}")(os.path.join(out, f"{part}.raw"))
    finally:
        ctx.close_source_mounts()


def checkout(rev, where):
    """rev 的干净副本；没入库的输入和子模块链接到本仓库。"""
    subprocess.run(["git", "-C", REPO, "worktree", "add", "-q", "--detach", where, rev], check=True)
    modules = subprocess.check_output(["git", "-C", REPO, "config", "-f", ".gitmodules", "--get-regexp", "path$"], text=True)
    for name in (*SHARED, *(line.split()[1] for line in modules.splitlines())):
        link = where / name
        if (REPO / name).exists():
            if link.is_dir():
                link.rmdir()
            link.symlink_to(REPO / name)


def build(tree, name, out):
    """建一份，返回 (成没成, 要报的话)。"""
    out.mkdir(parents=True)
    env = dict(os.environ, REFRACT_SLOTS_STATE=str(out / "volumes.json"), PYTHONDONTWRITEBYTECODE="1")
    env.pop("REFRACT_DEVICE", None)
    log, start = out / "build.log", time.time()
    with open(log, "wb") as f:
        process = subprocess.Popen([sys.executable, __file__, "--child", name, str(out)], cwd=tree, env=env,
                                   stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        running.add(process)
        code = process.wait()
        running.discard(process)
    if code:
        return False, f"  建不出来（{out.name}）：\n    " + "\n    ".join(log.read_text(errors="replace").splitlines()[-15:])
    return True, f"  {out.name} 建好，{time.time() - start:.0f} 秒"


def stop(pool):
    """中断时没开始的不建了，在建的连它起的编译器等一起停。"""
    pool.shutdown(wait=False, cancel_futures=True)
    while running:
        for process in list(running):
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        time.sleep(0.2)


def ranges(a, b, gap=16):
    """不同的字节区间 [(起, 止)]，相隔不到 gap 字节的并成一段。"""
    import numpy as np
    n = min(len(a), len(b))
    at = np.flatnonzero(np.frombuffer(a, "u1", n) != np.frombuffer(b, "u1", n))
    if not len(at):
        return []
    cut = np.flatnonzero(np.diff(at) > gap)
    return list(zip(at[np.r_[0, cut + 1]].tolist(), (at[np.r_[cut, len(at) - 1]] + 1).tolist()))


def namer(path):
    """内核文件偏移 → “段 地址 最近的符号”。"""
    sys.path.insert(0, str(REPO))
    from patches.lib.kernel.image import Kernel
    kernel = Kernel(path)
    names = sorted((va, name) for name, va in kernel.symbols().items())
    starts = [va for va, _ in names]

    def name(offset):
        for s in kernel.segs:
            if s["fo"] <= offset < s["fo"] + s["fs"]:
                va = s["vm"] + offset - s["fo"]
                i = bisect.bisect_right(starts, va) - 1
                near = f"  {names[i][1]}+{va - starts[i]:#x}" if i >= 0 and va - starts[i] < 0x400 else ""
                return f"{s['name']} {va:#x}{near}"
        return f"偏移 {offset:#x}"
    return name


def compare(old, new):
    same = True
    for part in PARTS:
        if not all((d / f"{part}.raw").exists() for d in (old, new)):
            print(f"  {part:5} 没比：还没有这台设备解密好的 iBoot")
            continue
        a, b = ((d / f"{part}.raw").read_bytes() for d in (old, new))
        if a == b:
            print(f"  {part:5} 相同")
            continue
        same = False
        found = ranges(a, b)
        size = f"，大小 {len(a)} → {len(b)}" if len(a) != len(b) else ""
        print(f"  {part:5} 不同：{len(found)} 段，共 {sum(e - s for s, e in found)} 字节{size}")
        name = namer(new / "KC.raw") if part == "KC" else lambda offset: f"偏移 {offset:#x}"
        for start, end in found[:SHOW]:
            print(f"        {name(start)}  {end - start} 字节")
        if len(found) > SHOW:
            print(f"        …还有 {len(found) - SHOW} 段")
    return same


def main(argv):
    from core import slots
    p = argparse.ArgumentParser(prog="refract.py compare", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("old", nargs="?", default="origin/master", help="提交、分支或标签，默认 origin/master")
    p.add_argument("new", nargs="?", help="不写就是当前工作目录")
    p.add_argument("--target", action="append", metavar="<设备>-<系统>", help="可以写多次；不写就是当前设备的全部系统")
    p.add_argument("--keep", metavar="目录", help="产物和构建日志留在这里")
    args = p.parse_args(argv)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))      # 被停掉时也走 finally 清理
    base = Path(args.keep).resolve() if args.keep else Path(tempfile.mkdtemp(prefix="refract-compare-"))
    trees, code = {}, 0
    jobs = max(2, min(os.cpu_count(), os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // MEMORY))
    pool = ThreadPoolExecutor(jobs)
    try:
        for side, rev in (("old", args.old), ("new", args.new)):
            trees[side] = base / f"tree-{side}" if rev else REPO
            if rev:
                checkout(rev, trees[side])
        names = list(dict.fromkeys(args.target or slots.VERSION_TARGETS.values()))
        out = {name: {side: base / name / side for side in trees} for name in names}
        built = {name: [pool.submit(build, trees[side], name, out[name][side]) for side in trees] for name in names}
        for name in names:
            print(name, flush=True)
            results = [future.result() for future in built[name]]
            print("\n".join(text for _, text in results), flush=True)
            if not all(ok for ok, _ in results):
                code = 2
            elif not compare(out[name]["old"], out[name]["new"]):
                code = max(code, 1)
    finally:
        stop(pool)
        for tree in trees.values():
            if tree != REPO:
                subprocess.run(["git", "-C", REPO, "worktree", "remove", "--force", tree], check=False)
        if not args.keep:
            shutil.rmtree(base, ignore_errors=True)
    return code


if __name__ == "__main__":                              # 只由 build() 启动：工作目录是要建的那份代码
    child(*sys.argv[2:4])
