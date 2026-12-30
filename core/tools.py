"""外部工具封装（iBoot64Patcher / kairos / gaster / irecovery / 内核补丁器）。

工具位于仓库 tools/，路径由目标清单声明。
"""
from pathlib import Path
import subprocess
import time

from . import ibootpatch, img4, kpatch, log
from .codesign import ensure_path as ensure_codesign_path

ensure_codesign_path()


def run(cmd, data=None, check=True, capture=True, timeout=None, env=None):
    """统一子进程执行；失败打印 stderr 并受控退出。"""
    r = subprocess.run(cmd, input=data, capture_output=capture, timeout=timeout, env=env)
    if check and r.returncode != 0:
        err = (r.stderr or b"").decode(errors="replace") if capture else ""
        log.die(f"命令失败({r.returncode}): {' '.join(map(str, cmd))}\n{err}")
    return r


def wait_mode(irecovery, mode, timeout=20):
    """轮询 irecovery -q 直到设备以 mode（DFU/Recovery）应答；重枚举期间的超时、断连都算还没好。"""
    deadline = time.time() + timeout
    needle = b"MODE: " + mode.encode()
    while True:
        try:
            if needle in (run([irecovery, "-q"], check=False, timeout=5).stdout or b""):
                return True
        except subprocess.TimeoutExpired:
            pass
        if time.time() > deadline:
            return False
        time.sleep(0.3)


class Tools:
    def __init__(self, ctx):
        self.ctx = ctx

    def _t(self, key):
        return self.ctx.tool(key)

    # ---- img4：解压 / 签名 / 替换载荷 ----
    def img4_extract(self, inp, out):
        Path(out).write_bytes(img4.extract(Path(inp).read_bytes()))

    def img4_sign(self, inp, out, tag):
        """裸数据 → 签好的 IMG4。"""
        Path(out).write_bytes(img4.sign(Path(inp).read_bytes(), tag, self._ticket()))

    def img4_personalize(self, inp, out, tag=None):
        """原版 IM4P → 签好的 IMG4。"""
        Path(out).write_bytes(img4.personalize(Path(inp).read_bytes(), self._ticket(), tag))

    def img4_sign_replace(self, inp, out, tag, payload):
        """原版 IM4P 换上 payload → 签好的 IMG4。"""
        Path(out).write_bytes(img4.personalize(Path(inp).read_bytes(), self._ticket(), tag, payload))

    def pack_kernel(self, raw, reference, compressed, out):
        """内核 raw → compressed（complzss）→ 签好的 out；说明和尾部的 watchtower 取自原版 reference。"""
        data, original = Path(raw).read_bytes(), Path(reference).read_bytes()
        packed = img4.compress_kernel(data)
        Path(compressed).write_bytes(packed)
        self.img4_sign_replace(reference, out, "rkrn", packed + img4.watchtower(original))
        if img4.extract(Path(out).read_bytes()) != data:
            log.die("KC 打包后解出与输入不一致")

    def _ticket(self):
        return Path(self.ctx.im4m()).read_bytes()

    # ---- iBoot 补丁 ----
    def iboot_patch(self, inp, out, bootargs):
        from .target import BootArgsError, check_bootargs_length
        try:
            check_bootargs_length(bootargs, what="最终写进 iBEC 的 boot-args")
        except BootArgsError as exc:
            log.die(str(exc))
        run([self._t("iBoot64Patcher"), inp, out, "-b", bootargs, "-n"])
        Path(out).write_bytes(ibootpatch.fix_nvram_unlock(Path(inp).read_bytes(), Path(out).read_bytes()))

    def kairos(self, inp, out, root_part):
        """iBEC root-matching：启动指定分区（原 kairos -d，现为内置实现）。"""
        Path(out).write_bytes(ibootpatch.set_rootdev(Path(inp).read_bytes(), root_part))

    # ---- 内核补丁链 ----
    def kplooshfinder(self, inp, out):
        run([self._t("KPlooshFinder"), inp, out])

    def kernel64patcher(self, inp, out, flags):
        """iOS 13 内核启动补丁（原 Kernel64Patcher，现为内置实现）。"""
        Path(out).write_bytes(kpatch.patch(Path(inp).read_bytes(), flags))


    # ---- 设备交互 ----
    def gaster(self, *args, check=True):
        return run([self._t("gaster"), *args], capture=False, check=check)

    def irecovery(self, *args, check=True, capture=False):
        return run([self._t("irecovery"), *args], capture=capture, check=check)
