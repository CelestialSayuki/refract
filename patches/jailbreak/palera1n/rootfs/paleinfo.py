"""paleinfo 助手 /usr/libexec/refract-paleinfo：--print / --export / --exec，数据来自内核 kc.paleinfo_runtime 的 AMFI 私有调用 0x1000。

rootless 由首启脚本开机 --export；rootful 的首启任务由它包一层（--exec：先从内核取值，用 REFRACT_PALEINFO_FD 传给原任务，取不到照常启动）。

/cores/jbloader 是 palera1n 的标记，Sileo 靠它认越狱：没有就当成未知越狱，改用不存在的 /bin/cp、/bin/mv，软件源存不进去。
"""
from pathlib import Path

from core.context import REPO
from core.jailbreak_mode import selected_mode
from core.overlay import SourceItem, SourceOverlay
from patches.jailbreak.palera1n.runtime import helper

SOURCE = Path(__file__).parent
DEVICE_PATH = "/usr/libexec/refract-paleinfo"
MARKER = "/cores/jbloader"


def wrapped(job):
    """rootful 的首启任务改由助手启动。"""
    arguments = [DEVICE_PATH, "--exec", *job["ProgramArguments"]]
    return dict(job, Program=DEVICE_PATH, ProgramArguments=arguments)


class Paleinfo(SourceOverlay):
    id = "rootfs.paleinfo"
    versions = ("ios15", "ios16", "ios17")
    feature = "palera1n"
    after = ("rootfs.rootful_bootstrap",)               # launchd_edit 要包它的任务
    role = "finalize"
    note = "paleinfo 助手：从内核实时取值；rootful 的首启任务由它包一层；补上 palera1n 的标记文件"
    items = (SourceItem(source="patch:helper", dest=DEVICE_PATH, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
             SourceItem(source="patch:marker", dest=MARKER, op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0))

    def patch(self, ctx, name, item):
        if name == "marker":
            output = Path(ctx.wk("paleinfo")) / "jbloader"
            output.write_text("refract\n")
            return str(output)
        version, output = ctx.t["version"], Path(ctx.wk("paleinfo")) / "refract-paleinfo"
        flags, darwin = 0x81 if selected_mode(ctx.t) == "rootful" else 0x82, int(version[3:]) + 6
        helper.build(SOURCE / "paleinfo.c", helper.LIBSYSTEM, output, f"com.refract.{version}.paleinfo",
                     f"-DREFRACT_PALEINFO_FLAGS={flags}", f'-DREFRACT_DARWIN_RELEASE="{darwin}."', f"-I{REPO}/tools/palera1n-kpf/include")
        return str(output)

    def launchd_edit(self, ctx, cache):
        if selected_mode(ctx.t) == "rootful":
            label = f"/System/Library/LaunchDaemons/com.refract.{ctx.t['version']}.rootful-bootstrap.plist"
            cache["LaunchDaemons"][label] = wrapped(cache["LaunchDaemons"][label])
