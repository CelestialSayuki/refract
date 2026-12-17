"""iOS 16 System16 launchd.plist 修改：注入 palera1n bootstrap 开机任务与 oscard。

向 System/Library/xpc/launchd.plist 注入 com.refract.ios16.bootstrap（开机初始化脚本）和 com.apple.oscard（M8 固件加载，见 rootfs/oscar）：
  rootless：/var/jb/bin/sh /var/jb/etc/refract/bootstrap-init.sh（bootstrap.py 部署）
  rootful ：/bin/sh /usr/libexec/refract/bootstrap-init.sh（rootful.py 部署）
16 的 launchd 只认签名的缓存，改完用 ad-hoc 分离签名重写 .sig。原件留一份 .before-refract。
"""
import hashlib
import os
import plistlib
import subprocess
import tempfile

from patches.device.t7000.ios16.impl.rootfs import oscar

CACHE = "System/Library/xpc/launchd.plist"
LABEL = "com.refract.ios16.bootstrap"
DAEMON = "/System/Library/LaunchDaemons/" + LABEL + ".plist"
PALEINFO = "/usr/libexec/refract-paleinfo"     # rootfs/paleinfo 部署
OSCARD = "/System/Library/LaunchDaemons/com.apple.oscard.plist"


def _bootstrap_job(mode="rootless"):
    """返回注入 launchd cache 的 job dict；rootless 走 /var/jb，rootful 走系统卷原生路径。"""
    if mode == "rootful":
        shell, script = "/bin/sh", "/usr/libexec/refract/bootstrap-init.sh"
        path, home = "/usr/bin:/bin:/usr/sbin:/sbin", "/var/root"
    else:
        shell, script = "/var/jb/bin/sh", "/var/jb/etc/refract/bootstrap-init.sh"
        path = "/var/jb/usr/bin:/var/jb/bin:/var/jb/usr/sbin:/var/jb/sbin:/usr/bin:/bin:/usr/sbin:/sbin"
        home = "/var/jb/var/root"
    program, arguments = shell, [shell, script]
    if mode == "rootful":
        # 照 15：rootful 由 paleinfo 助手先从内核导出再 exec 原任务（REFRACT_PALEINFO_FD），导出失败照常启动
        program, arguments = PALEINFO, [PALEINFO, "--exec", shell, script]
    return {
        "Label": LABEL,
        "Program": program,
        "ProgramArguments": arguments,
        "UserName": "root",
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 15,
        "ProcessType": "Interactive",
        "StandardOutPath": "/dev/console",
        "StandardErrorPath": "/dev/console",
        "EnvironmentVariables": {"PATH": path, "HOME": home},
    }


def compose(stock_plist_data, mode, oscard):
    """mode 为 None 时不加 bootstrap 任务；oscard 为 True 时加 M8 固件加载任务。不修改其他 job。"""
    cache = plistlib.loads(stock_plist_data)
    jobs = cache.get("LaunchDaemons")
    if not isinstance(jobs, dict):
        raise ValueError("launchd.plist 缺少 LaunchDaemons dict")
    for key, job in jobs.items():
        if isinstance(job, dict) and job.get("Label") == LABEL and key != DAEMON:
            raise ValueError(f"Label {LABEL!r} 已被 {key!r} 占用")
    if mode:
        jobs[DAEMON] = _bootstrap_job(mode)
    if oscard:
        jobs[OSCARD] = oscar.job()
    return plistlib.dumps(cache, fmt=plistlib.FMT_BINARY, sort_keys=True)


def sign(plist_path):
    """用 ad-hoc 签名 plist，生成 .sig 文件；返回 sig 路径。"""
    sig_path = plist_path + ".sig"
    subprocess.run(
        ["codesign", "-s", "-", "-f", "--timestamp=none",
         "--identifier", "com.refract.ios16.launchd-composed",
         "--digest-algorithm=sha1,sha256",
         "--pagesize", "4096",
         "--detached", sig_path, plist_path],
        check=True, capture_output=True
    )
    subprocess.run(
        ["codesign", "--verify", "--strict", "--detached", sig_path, plist_path],
        check=True, capture_output=True
    )
    return sig_path


def deploy(rd, mnt, mode, oscard):
    """以原件（.before-refract，首次备份）为底重新合成，重复执行结果相同。"""
    path = f"{mnt}/{CACHE}"
    rd.sh(f"[ -e {path}.before-refract ] || {{ cp -p {path} {path}.before-refract; cp -p {path}.sig {path}.sig.before-refract; }}")
    modified = compose(rd.sh(f"cat {path}.before-refract"), mode, oscard)
    with tempfile.TemporaryDirectory() as tmp:
        plist_path = os.path.join(tmp, "launchd.plist")
        with open(plist_path, "wb") as stream:
            stream.write(modified)
        sig_path = sign(plist_path)
        rd.deploy_path(plist_path, path)
        rd.deploy_path(sig_path, f"{path}.sig")
    rd.sh(f"chmod 644 {path} {path}.sig && /usr/sbin/chown 0:0 {path} {path}.sig")
    if hashlib.sha256(rd.sh(f"cat {path}")).digest() != hashlib.sha256(modified).digest():
        raise ValueError("launchd.plist 写回 sha256 不符")
    rd.sh("sync")
