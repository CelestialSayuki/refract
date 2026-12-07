"""为加密 Data 卷创建/重建 systembag，保留设备全局 BAG1。

macOS 用 xcrun/clang 构建 helper；Linux 用 core.iosbuild 的交叉编译链。
跨 ramdisk 会话的 APFS volume cookie 会失效，重建时强制走 KBSetCookie 路径。
"""
from pathlib import Path
import subprocess
import shutil
import sys

from core import log
from core.context import REPO
from core.iosbuild import build_macho
from core.tools import run

FRAMEWORK = "/System/Library/PrivateFrameworks/MobileKeyBag.framework/MobileKeyBag"
REMOTE = "/mnt6/.refract-bootstrap"
# KBSaveSystemBagHandle 第 5 参数：mov w4, #0 → #1，沿用已有 BAG1 包裹材料。
PRESERVE_BAG1 = (0x8d20, bytes.fromhex("04008052"), bytes.fromhex("24008052"))

# KBMapVolume 默认复用 APFS 卷里已存的 cookie。跨 ramdisk 会话这个 cookie
# 会失效，导致 aks_set_keybag_for_volume_with_cookie -> 0xe007c018。两处 NOP
# 让 APFSVolumePayloadGet 的成功分支也走 "Not cookie... KBSetCookie" 路径，
# 每次都用当前 SEP 会话重新生成并写回 volume cookie。
FORCE_NEW_VOLUME_COOKIE = (
    (0x5ee4, bytes.fromhex("e0060034")),  # cbz w0, 0x5fc0
    (0x5f0c, bytes.fromhex("21020054")),  # b.ne 0x5f50
)
NOP = bytes.fromhex("1f2003d5")


def patch_framework(data):
    patches = [PRESERVE_BAG1, *((off, before, NOP) for off, before in FORCE_NEW_VOLUME_COOKIE)]
    for offset, before, after in patches:
        if data[offset:offset + 4] != before:
            raise ValueError("MobileKeyBag 与 16H88 ramdisk 版本不符，拒绝打补丁")
        data = data[:offset] + after + data[offset + 4:]
    return data


def build_helper(ctx):
    source = Path(REPO) / "tools/systembag/create_systembag.c"
    output = ctx.wk("systembag/create_systembag")
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        probe = subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"],
                               capture_output=True, text=True)
        if probe.returncode:
            # This helper only imports POSIX libSystem. Use the bounded iOS12
            # toolchain fallback; do not turn it into an arbitrary iOS SDK.
            run([sys.executable, str(source.with_name("build_helper.py")), output])
            return output
        sdk = probe.stdout.strip()
        run(["clang", "-arch", "arm64", "-isysroot", sdk, "-miphoneos-version-min=12.0", "-O2",
             str(source), "-o", output])
    else:
        # Linux：不用 Apple SDK，走仓库内最小 iOS SDK + clang 交叉编译。
        build_macho(source, output, min_version="12.0", optimize="-O2")
    run(["codesign", "-s", "-", "-f", "--entitlements",
         str(source.with_suffix(".entitlements")), output])
    return output


def build_framework(ctx):
    native = ctx.ssh.pull_file(FRAMEWORK, ctx.wk("systembag/MobileKeyBag.native"))
    output = Path(ctx.wk("systembag/MobileKeyBag.preserve-BAG1"))
    output.write_bytes(patch_framework(Path(native).read_bytes()))
    run(["codesign", "-s", "-", "-f", str(output)])
    return str(output)


def _remote(ssh, cmd, check=True):
    """运行远端命令，失败时把 stdout 和 stderr 都带进报错。"""
    result = subprocess.run(ssh.ssh_argv() + [cmd], capture_output=True)
    out = (result.stdout or b"").decode(errors="replace")
    err = (result.stderr or b"").decode(errors="replace")
    if check and result.returncode:
        log.die(f"远端命令失败({result.returncode}): {cmd}\n{out}{err}")
    return result.returncode, out, err


def _run_helper(ssh, helper, cmd):
    """助手偶尔会在 main() 前被 AMFI 杀掉；重新部署后再试一次。"""
    for attempt in range(2):
        rc, out, err = _remote(ssh, cmd, check=False)
        print(out, end="")
        if err:
            print(err, end="")
        if rc == 137 and attempt == 0:
            log.log("helper 启动被杀死，重新部署后重试一次…")
            ssh.deploy_path(helper, f"{REMOTE}/create_systembag")
            ssh.sh(f'chmod 755 "{REMOTE}/create_systembag"')
            continue
        if rc:
            log.die(f"远端命令失败({rc}): {cmd}\n{out}{err}")
        return
    log.die("helper 连续两次启动失败")


class DataBCleanupError(RuntimeError):
    """DataB 里有普通挂载删不掉的受保护残留；可由上层决定是否重建卷。"""


# iOS 在 DataB 顶层会自带这两个目录；流式写入 private/var 时会重新填充它们。
# 只要它们是空的，留在原地是安全的；非空内容仍然按残留拒绝。
EMPTY_OK = ("/mnt7/MobileAsset", "/mnt7/mobile")


def filter_residual(ssh, paths):
    """过滤掉已知安全的空目录，返回真正需要人工处理的残留路径（每行一个）。"""
    bad = []
    for path in paths.decode(errors="replace").strip().splitlines():
        if path in EMPTY_OK:
            empty = ssh.sh(f'test -d "{path}" && [ -z "$(/bin/ls -A "{path}" 2>/dev/null)" ] '
                           '&& echo empty || true', check=False).strip()
            if empty == b"empty":
                continue
        bad.append(path)
    return "\n".join(bad)


def _wipe_data_b(ssh):
    """普通挂载下清空整个 DataB，包括旧的 keybags/systembag.kb。

    aks_load_bag → aks_set_system 这条重载路径在本 ramdisk 上无法把 systembag
    发布给 SEP（aks_get_system 仍为 0，卷映射返回 0xe007c018）。因此只走已知
    可用的 MKBKeyBagCreateSystem 创建路径；它要求卷上没有旧的 systembag 状态。
    """
    entries = ('for p in /mnt7/.[!.]* /mnt7/..?* /mnt7/*; do '
               '{ [ -e "$p" ] || [ -L "$p" ]; } || continue; ')
    ssh.sh('if command -v chgflags >/dev/null 2>&1; then '
           + entries + 'chgflags -R nouchg,noschg "$p" 2>/dev/null || true; done; fi')
    # 受保护残留会让 rm 返回非 0；不能在这里中断，必须留给 filter_residual
    # 判定并抛出 DataBCleanupError，这样上层的 --recreate-data-b 才有机会生效。
    ssh.sh(entries + '/bin/rm -rf "$p"; done', check=False)
    leftover = filter_residual(ssh, ssh.sh(entries + 'echo "$p"; done', check=False))
    if leftover:
        raise DataBCleanupError("DataB 清理后仍有残留，拒绝重建 systembag:\n" + leftover)

def ensure_systembag(ctx, artifacts=None, force=False):
    """需已读写挂载 /mnt6；本函数加载 SEP 并挂载 /mnt7。

    iOS13 的失败重试必须 force=True 并清掉整个 DataB：跨 ramdisk 会话残留的
    APFS volume cookie 会令 aks_set_keybag_for_volume_with_cookie 失败（0xe007c018）。
    iOS14/15 的独立 Data 卷初始化保留上游的“已存在则跳过”语义。
    artifacts 是上游 prepare_artifacts() 预构建的 helper/framework。
    """
    ssh = ctx.ssh
    ssh.require_sep()
    device = f'/dev/disk0s1s{ctx.t["mounts"]["data_b"]}'

    if force:
        # 回到首次成功创建时的状态：普通读写挂载清空 DataB，再 protect 挂载创建。
        ssh.sh("/sbin/umount /mnt7", check=False)
        ssh.sh(f"/sbin/mount_apfs {device} /mnt7")
        _wipe_data_b(ssh)
        ssh.sh("/sbin/umount /mnt7")
        ssh.sh(f"/sbin/mount_apfs -o protect {device} /mnt7")
        mount_line = ssh.sh('/sbin/mount | grep "on /mnt7 " || true').decode(errors="replace").strip()
        log.log(f"systembag 创建挂载状态: {mount_line}")
        ssh.sh("test ! -e /mnt7/keybags && test ! -L /mnt7/keybags")
    else:
        mode = ssh.sh(f'/sbin/mount | grep -q "{device} on /mnt7" && echo mounted || '
                      f'{{ /sbin/mount_apfs -o protect {device} /mnt7 && echo protect || '
                      f'{{ /sbin/mount_apfs {device} /mnt7 && echo plain; }}; }}').decode().strip()
        log.log(f"Data 卷挂载方式: {mode}")
        if ssh.sh("test -s /mnt7/keybags/systembag.kb && echo yes || true").strip() == b"yes":
            log.log("systembag 已存在，跳过创建。")
            return

    log.log("创建 systembag（保留 BAG1）…")
    helper = artifacts["helper"] if artifacts else build_helper(ctx)
    framework = artifacts["framework"] if artifacts else build_framework(ctx)
    ssh.deploy_path(helper, f"{REMOTE}/create_systembag")
    ssh.deploy_path(framework, f"{REMOTE}/MobileKeyBag.preserve-BAG1")
    ssh.sh(f'chmod 755 "{REMOTE}/create_systembag" "{REMOTE}/MobileKeyBag.preserve-BAG1"; '
           'mkdir -p /mnt7/keybags && chmod 700 /mnt7/keybags')
    cmd = (f'echo N56_CREATE_BEGIN; '
           f'"{REMOTE}/create_systembag" --create /mnt7 '
           f'"{REMOTE}/MobileKeyBag.preserve-BAG1"; '
           f'_n56_rc=$?; echo N56_CREATE_RC=$_n56_rc; exit $_n56_rc')
    _run_helper(ssh, helper, cmd)
    ssh.sh("echo refract-write-test > /mnt7/.refract-write-test && "
           "/bin/rm -f /mnt7/.refract-write-test")
    log.log("systembag 创建后 DataB 写入预检通过。")
    ssh.sh(f'rm -rf "{REMOTE}"; test -s /mnt7/keybags/systembag.kb')
    ssh.sync()


def prepare_artifacts(ctx):
    bundle = Path(ctx.wk("bootstrap"))
    bundle.mkdir(parents=True, exist_ok=True)
    helper = bundle / "create_systembag"
    shutil.copy2(build_helper(ctx), helper)
    ramdisk = Path(ctx.wk("ramdisk12.dmg"))
    mount = Path(ctx.wk("mounts/ramdisk12"))
    subprocess.run([ctx.tool("img4"), "-i", str(Path(REPO) / ctx.t["ramdisk_dir"] / "ramdisk.img4"),
                    "-o", str(ramdisk)], check=True, capture_output=True)
    from core import dmg as dmgs
    dmgs.attach(ramdisk, mount)
    framework = bundle / "MobileKeyBag.preserve-BAG1"
    try:
        native = (mount / FRAMEWORK.lstrip("/")).read_bytes()
        framework.write_bytes(patch_framework(native))
        subprocess.run(["codesign", "-s", "-", "-f", str(framework)], check=True)
    finally:
        subprocess.run(["hdiutil", "detach", str(mount)], check=True, capture_output=True)
    return {"helper": str(helper), "framework": str(framework)}
