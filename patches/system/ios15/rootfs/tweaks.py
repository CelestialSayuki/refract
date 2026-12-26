"""iOS 15 tweak 注入（rootless + rootful）。底料见 patches/lib/jailbreak/tweaks。

在 finalize 阶段改 /sbin/launchd，改后的靠 amfi_get_out_of_my_way=1 加载。systemhook 的 posix_spawn 黑名单已含 keybagd/
init_data_protection 等解锁链助手，不影响加密 Data 启动。

部署只动 System（Data 此阶段未挂）：systemhook + 打补丁的 launchd 直接写 /mnt6；ellekit
运行时先放 System 暂存 STAGE，rootless 由 firstboot 拷到 /var/jb，rootful 本就在 /usr/lib。
"""
from pathlib import Path

from core.context import REPO
from core.patch import Patch
from patches.lib.jailbreak import tweaks as common
from patches.lib.userland import macho_patch

OUT = Path(REPO) / "ipsw/cache/derived/ios15-19H422/rootfs/tweaks"
LAUNCHD = "sbin/launchd"
STAGE = "usr/lib/refract-tweaks"              # System 上的 ellekit 暂存（rootless firstboot 拷到 /var/jb）


def _sign(path, preserve=True):
    options = (macho_patch.PRESERVE,) if preserve else ()
    macho_patch.sign(path, *macho_patch.PAGE_4K, *macho_patch.SHA256, *options)
    return macho_patch.cdhash(path)


def build(mode):
    jb_prefix = "/var/jb" if mode == "rootless" else ""
    OUT.mkdir(parents=True, exist_ok=True)
    hook, hook_cdhash = common.build_systemhook(OUT, jb_prefix, lambda p: _sign(p, preserve=False))
    ellekit = common.stage_ellekit(OUT, jb_prefix, lambda p: _sign(p, preserve=False))
    return dict(mode=mode, jb_prefix=jb_prefix, systemhook=str(hook), systemhook_cdhash=hook_cdhash,
                ellekit=[r for _, r in ellekit])


def _root_only(session, folders):
    for folder in folders:
        session.sh(f'if [ -d "{folder}" ]; then /usr/sbin/chown 0:0 "{folder}" && chmod 755 "{folder}"; fi')


def deploy(ctx, mode):
    report = build(mode)
    session = ctx.ssh
    ctx.installation.mount_system()
    if not any(f"on /mnt6 " in l for l in session.sh("/sbin/mount").decode().splitlines()):
        raise ValueError("System 未挂载于 /mnt6")
    # launchd：改已部署到 /mnt6 的那份，插 LC_LOAD_WEAK_DYLIB，4K 重签（保留 entitlements）。
    # 重跑 finalize 时 /mnt6 上的已是打过的版本：不再插（会重复），原样取它的 cdhash。
    current = session.sh("cat /mnt6/" + LAUNCHD)
    out_launchd = OUT / "launchd"
    launchd_patched = common.has_systemhook(current)
    if launchd_patched:
        out_launchd.write_bytes(current)
        launchd_cdhash = macho_patch.cdhash(out_launchd)
    else:
        out_launchd.write_bytes(common.patch_launchd(current))
        launchd_cdhash = _sign(out_launchd, preserve=True)
    # System 直写：systemhook（launchd 加载时即可用）+ 打补丁的 launchd
    session.sh("mkdir -p /mnt6/usr/lib")
    session.deploy_path(str(report["systemhook"]), "/mnt6/usr/lib/refract-systemhook.dylib", uid=0, gid=0)
    session.sh("chmod 755 /mnt6/usr/lib/refract-systemhook.dylib")
    if not launchd_patched:
        session.deploy_path(str(out_launchd), "/mnt6/" + LAUNCHD, uid=0, gid=0)
        session.sh("chmod 755 /mnt6/" + LAUNCHD)
    # ellekit：rootful 直落 System /usr/lib、/Library；rootless 先放 STAGE，firstboot 拷到 /var/jb
    base = f"/mnt6/{STAGE}" if mode == "rootless" else "/mnt6"
    for _src, dst_rel, _id in common.ELLEKIT:
        local = OUT / "ellekit" / dst_rel
        remote = f"{base}/{dst_rel}"
        session.sh(f'mkdir -p "{remote.rsplit("/", 1)[0]}"')
        session.deploy_path(str(local), remote, uid=0, gid=0)
    session.sh(f'mkdir -p "{base}/usr/lib/TweakInject"' if mode == "rootful"
               else f'mkdir -p "/mnt6/{STAGE}/usr/lib/TweakInject"')
    # systemhook 只从 root 所有、组/其他不可写的 TweakInject 加载 tweak。ramdisk 的 umask 是 0，mkdir -p 建出来是 0777，
    # 所以显式改成 root:wheel 0755。rootless 的暂存目录由 firstboot 用 cp -a 拷到 /var/jb，每一级目录的权限都会盖过去：
    # /var/jb/usr/lib 成了 0777，PAM 就拒绝加载模块，SSH 一认证就断
    if mode == "rootless":
        folders = sorted({"", "usr/lib/TweakInject", *(str(p) for _, dst, _ in common.ELLEKIT for p in Path(dst).parents if str(p) != "."),
                          "usr", "usr/lib"})
        _root_only(session, [f"{base}/{name}".rstrip("/") for name in folders])
        # 以前装的已经盖坏了，firstboot 只拷一次，直接改 Data 上的
        ctx.installation.mount_data()
        for jb in session.sh("ls -d /mnt7/private/preboot/*/jb-refract-*/procursus 2>/dev/null || true").decode().split():
            _root_only(session, [f"{jb}/{name}".rstrip("/") for name in folders])
    else:
        _root_only(session, [f"{base}/usr/lib/TweakInject"])
    session.sync()
    report.update(launchd_cdhash=launchd_cdhash, launchd_already_patched=launchd_patched)
    (OUT / "tweaks.cdhashes").write_text(f"{report['systemhook_cdhash']}\n{launchd_cdhash}\n")
    return report


class TweaksRootless(Patch):
    """iOS 15 tweak 注入：systemhook（DYLD_INTERPOSE 传播）+ launchd 弱加载 + ellekit。

    rootless/rootful 各一门控，均在
    rootless/rootful_bootstrap 之后、set_roles（卸载卷）之前。--safe-mode 时 systemhook 惰性。
    """
    id = "rootfs.tweaks"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    scope = "version"
    requires = ("rootfs.rootless_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootless_bootstrap",)
    note = "systemhook tweak 注入（DYLD_INTERPOSE）+ launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = deploy(ctx, "rootless")


class TweaksRootful(Patch):
    id = "rootfs.tweaks_rootful"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    scope = "version"
    requires = ("rootfs.rootful_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootful_bootstrap",)
    note = "rootful systemhook tweak 注入 + launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = deploy(ctx, "rootful")
