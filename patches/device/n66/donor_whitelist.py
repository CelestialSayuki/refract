"""首次安装只从原机系统卷读取这些机型文件。"""

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.N66.plist",
    "System/Library/ThermalMonitor/N66AP-Info.plist",
    "usr/share/firmware/multitouch/N66.mtprops",
    "Library/Audio/Tunings/N66",
    "System/Library/Frameworks/MediaToolbox.framework/N66",
    "System/Library/PrivateFrameworks/ACTFramework.framework/N66",
    "System/Library/PrivateFrameworks/CMCapture.framework/N66",
    "System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Other/Modern/N66",
    "System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Synchronized/N66",
)


def union():
    return ("System/Library/CoreServices/SystemVersion.plist", *PATHS)


def covers(path):
    return any(path == entry or path.startswith(entry + "/") for entry in union())
