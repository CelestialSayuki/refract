"""越狱环境的开机任务，加进 launchd 的任务缓存。"""


def add(cache, label, arguments, path, home):
    cache["LaunchDaemons"][f"/System/Library/LaunchDaemons/{label}.plist"] = {
        "Label": label, "Program": arguments[0], "ProgramArguments": arguments, "UserName": "root",
        "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 15, "ProcessType": "Interactive",
        "StandardOutPath": "/dev/console", "StandardErrorPath": "/dev/console",
        "EnvironmentVariables": {"PATH": path, "HOME": home},
    }
