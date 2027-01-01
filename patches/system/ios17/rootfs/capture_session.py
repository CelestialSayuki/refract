"""17 的 AVCaptureSession.plist 换了写法：每个设备原来写 position、uniqueID、modelID、localizedName，现在只认 uniqueName，
前后位置和镜头类型都由它推出。旧写法的表认不出镜头，所有格式都缺，相机打不开。"""
import plistlib
from pathlib import Path

FILENAME = "AVCaptureSession.plist"
OLD = ("position", "uniqueID", "modelID", "localizedName")


def convert(path):
    """原地换成 17 的写法，返回路径。"""
    path = Path(path)
    config = plistlib.loads(path.read_bytes())
    for device in config["AVCaptureDevices"]:
        name = "Microphone" if device["mediaType"] == "soun" else device["localizedName"]
        for key in OLD:
            device.pop(key, None)
        device["uniqueName"] = name
    path.write_bytes(plistlib.dumps(config, fmt=plistlib.FMT_BINARY))
    return str(path)
