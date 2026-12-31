""""关于本机"里的机型名：macOS 按 hw.model 查几张表，没有这台 iPad 就显示"Mac"。各表加一条，原有的不动。"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import layer

FRAMEWORKS = "System/Library/PrivateFrameworks"
INFO = f"{FRAMEWORKS}/AppleSystemInfo.framework/Versions/A/Resources"
SERVER = f"{FRAMEWORKS}/ServerInformation.framework/Versions/A/Resources"


@layer.overlay("model-name")
def build(ctx, root):
    mac, name = Path(ctx.mount_userland()), ctx.t["device"]["name"]
    board = ctx.t["device"]["model"].upper()                      # hw.model，如 J86AP
    machine = {"_LOCALIZABLE_": {"model": name, "marketingModel": name, "description": f"{name}, Apple A7"}, "architecture": "arm64"}
    edits = [(mac / INFO / "SPMachineTypes.plist", {board: name})]
    edits += [(path, {name: name}) for path in sorted((mac / INFO).glob("*.lproj/AppleSystemInfo.strings"))]   # 名字还要过一遍译文表
    edits += [(path, {board: machine}) for path in sorted((mac / SERVER).glob("*.lproj/SIMachineAttributes.plist"))]
    if len(edits) < 3:
        raise ValueError("机型名的表不在原来的位置")
    for path, extra in edits:
        output = root / path.relative_to(mac)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(plistlib.dumps(plistlib.loads(path.read_bytes()) | extra))
    return []


class ModelName(layer.Layer):
    id = "rootfs.model_name"
    note = "“关于本机”显示 iPad 的机型名"
    build = staticmethod(build)
