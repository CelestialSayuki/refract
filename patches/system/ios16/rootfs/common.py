"""iOS 16、17 rootfs 共用：用户态镜像挂载、4K 页签名、写入核对、本机 SystemA 取文件。"""
import hashlib
import os
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from patches.lib.model import device_model  # noqa: F401  统一的机型短名
from pathlib import Path

from core import dmg as dmgs, log
from core.trustcache import TrustCache
from patches.lib.userland import macho_patch

REPO = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
PRESERVE_METADATA = macho_patch.PRESERVE


@dataclass(frozen=True)
class Source:
    """用户态取自哪份系统镜像（清单的 userland），以及产物放哪。

    cache 是从镜像解出来、随时能重做的；out 在这个系统自己的工作目录里：重签过的文件和它们的签名清单 <名字>.cdhashes，
    记的是设备上实际装了什么，以后重建启动包（trust cache）要用，不能放共用缓存。"""
    profile: str
    ipsw: Callable                      # () → 整包 IPSW 的路径，要解镜像时才用
    images: dict
    cache: Path
    out: Path

    @property
    def dyld4k(self):
        return self.cache / "dyld4k"

    @property
    def trustcaches(self):
        """系统卷、SystemOS cryptex、AppOS cryptex（后两个已展平）。"""
        return tuple(f"Firmware/{self.images[name]}.trustcache" for name in ("os", "cryptex_os", "cryptex_app"))

    def image(self, name):
        """系统镜像 / cryptex 只读挂载后的根目录（owners 模式；已挂就复用）。"""
        dmg = self.cache / self.images[name]
        if not dmg.exists():
            self.cache.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(self.ipsw()) as z, z.open(self.images[name]) as s, open(dmg.with_suffix(".part"), "wb") as d:
                shutil.copyfileobj(s, d, 1 << 24)
            dmg.with_suffix(".part").replace(dmg)
        mnt = self.cache / "mnt" / name
        root = Path(dmgs.attach(dmg, mnt))        # Linux 上是 mnt/root，不是 mnt
        if not dmgs.owners_on(mnt):
            raise RuntimeError(f"{name} 未以 owners 模式挂载（{mnt}）")
        return root

    def os_root(self):
        return self.image("os")

    @property
    def shared_cache(self):
        """原版 dyld 共享缓存（主文件）。"""
        return self.image("cryptex_os") / "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"


def source(ctx, donor=None):
    """目标的用户态来源；donor：另外借用的一台（source_profiles 里的名字），镜像分开放。"""
    name, out = donor or ctx.t["userland"], Path(ctx.wk("userland"))
    out.mkdir(parents=True, exist_ok=True)
    return Source(name, lambda: ctx.ipsw_input(name), ctx.t["source_profiles"][name]["images"],
                  Path(ctx.derived_root, *([donor] if donor else [])), out)


def sign(path, metadata=PRESERVE_METADATA):
    """A8 内核只认 4K 页签名（宿主 codesign 默认可能给 16K）。返回 cdhash。"""
    macho_patch.sign(path, *macho_patch.PAGE_4K, metadata)
    return macho_patch.cdhash(path)


def record(src, name, cdhashes):
    """做起来慢的产物（共享缓存、从别的缓存提取的库）记下 cdhash，以后只重建启动包时不用再做一遍。"""
    (src.out / f"{name}.cdhashes").write_text("".join(line + "\n" for line in cdhashes))


def recorded(ctx, name):
    """record 记下的，写成 signing_inputs 的形式。"""
    path = source(ctx).out / f"{name}.cdhashes"
    if not path.exists():
        log.die(f"没有 {path}，启动包会缺签名：先对这个系统跑一遍 patch-rootfs")
    return {"entries": [(bytes.fromhex(line), TrustCache.HASH_SHA256) for line in path.read_text().split()]}


def put(rd, local, dest, mode=0o755):
    """写入单个文件（root:wheel），按大小与首尾 64 字节读回核对。"""
    data = Path(local).read_bytes()
    rd.sh(f'mkdir -p "{os.path.dirname(dest)}"')
    rd.deploy_path(str(local), dest)
    rd.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod {mode:o} "{dest}"')
    if int(rd.sh(f'ls -l "{dest}"').split()[4]) != len(data) or \
            rd.read_range(dest, 0, 0x40) != data[:0x40] or \
            rd.read_range(dest, max(0, len(data) - 0x40), min(0x40, len(data))) != data[-0x40:]:
        raise RuntimeError(f"{dest}: 写回校验失败")


def add_boot_job(cache, mode, arguments, path, home, version="ios16"):
    """越狱环境的开机任务加进 launchd 的任务缓存。"""
    label = f"com.refract.{version}.{mode}-bootstrap"
    cache["LaunchDaemons"][f"/System/Library/LaunchDaemons/{label}.plist"] = {
        "Label": label, "Program": arguments[0], "ProgramArguments": arguments, "UserName": "root",
        "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 15, "ProcessType": "Interactive",
        "StandardOutPath": "/dev/console", "StandardErrorPath": "/dev/console",
        "EnvironmentVariables": {"PATH": path, "HOME": home},
    }


def personalized_preboot(ctx):
    """个性化 Preboot 目录（System 卷内相对路径），开机后覆盖 /usr/standalone/firmware 等。"""
    return f"private/preboot/{hashlib.sha1(Path(ctx.im4m()).read_bytes()).hexdigest().upper()}"


def system_a(ctx, relative):
    """本机原 iOS 12 SystemA 上的文件：有 donor 快照读快照，否则只读挂载 s1 读取。"""
    if ctx.donor_dir:
        return (Path(ctx.donor_dir) / relative).read_bytes()
    ctx.ssh.mount(ctx.t["mounts"]["native"], "/mnt1", ro=True)
    data = ctx.ssh.sh(f'cat "/mnt1/{relative}"')
    if not data:
        raise RuntimeError(f"SystemA 上 {relative} 为空")
    return data


def system(ctx):
    """System 挂 /mnt6；由 installation 统一卸载。"""
    ctx.installation.mount_system()
    return "/mnt6"


def data(ctx):
    """挂上 Data（加密时 protect 挂载），返回挂载点。"""
    ctx.installation.mount_data()
    return ctx.data_mount


def native(ctx):
    """原机系统卷。"""
    return Path(ctx.mount_rootfs(ctx.native))
