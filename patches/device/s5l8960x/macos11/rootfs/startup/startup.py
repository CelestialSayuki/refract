"""开机启动：launchd 只自动载入最基本的服务（见 system/macos11/rootfs/finish.py），其余由 startup.sh 按次序打开，登录后再开摄像头、磁盘和蓝牙。

  - startup.sh   登录前后的服务，带防止反复死机的保险；
  - disks.sh     磁盘服务，保证不挂载本容器里别的系统的卷；
  - bluetooth.sh 蓝牙；
  - session.sh   每个用户登录时：音频默认设备、关 JIT 的环境变量。
WebKit 的 XPC 服务收不到 launchctl setenv，环境变量写进它们的 Info.plist。
"""
import plistlib
import shutil
from pathlib import Path

from patches.system.macos12.rootfs import layer

HERE = Path(__file__).parent
FOLDER = "Library/Refract/startup"
SCRIPTS = ("startup.sh", "disks.sh", "bluetooth.sh", "session.sh", "audio_defaults.py")
WEB = "System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices"
WEB_ENVIRONMENT = {"JavaScriptCoreUseJIT": "0", "GIGACAGE_ENABLED": "0"}
CRASH = "com.apple.ReportCrash.Root"
JOBS = {
    "Library/LaunchDaemons/com.refract.startup.plist": dict(
        Label="com.refract.startup", ProgramArguments=["/bin/sh", f"/{FOLDER}/startup.sh"], RunAtLoad=True, ProcessType="Interactive",
        KeepAlive={"SuccessfulExit": False}, ThrottleInterval=10,
        EnvironmentVariables={"HOME": "/var/root", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}),
    "Library/LaunchAgents/com.refract.session.plist": dict(
        Label="com.refract.session", ProgramArguments=["/bin/sh", f"/{FOLDER}/session.sh"], RunAtLoad=True, LimitLoadToSessionType="Aqua"),
    # 系统自带的那份要等异常端口上的消息才起，这里直接常驻，由 startup.sh 换上
    f"{FOLDER}/{CRASH}.plist": dict(
        Label=CRASH, ProgramArguments=["/System/Library/CoreServices/ReportCrash", "daemon"], KeepAlive=True, ProcessType="Interactive",
        MachServices={"com.apple.ReportCrash.DirectoryService": {"DrainMessagesOnCrash": "All", "ExceptionServer": {}}}),
}


@layer.overlay("startup")
def build(ctx, root):
    mac = Path(ctx.mount_userland())
    for name in SCRIPTS:
        (root / FOLDER).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / name, root / FOLDER / name)
        (root / FOLDER / name).chmod(0o755)
    files = dict(JOBS)
    for path in sorted((mac / WEB).glob("*.xpc/Contents/Info.plist")):
        info = plistlib.loads(path.read_bytes())
        info["XPCService"].setdefault("EnvironmentVariables", {}).update(WEB_ENVIRONMENT)
        files[str(path.relative_to(mac))] = info
    if len(files) == len(JOBS):
        raise ValueError("WebKit 的 XPC 服务不在原来的位置")
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(plistlib.dumps(content))
    return []


class Startup(layer.Layer):
    id = "rootfs.startup"
    note = "按次序打开系统服务，不挂载别的系统的卷；音频默认设备；WebKit 不用 JIT"
    build = staticmethod(build)
