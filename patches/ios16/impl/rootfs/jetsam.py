"""N56 的 jetsam 配置：本机 iOS 12 的 N56 表为底，补上 iOS 16 才有的条目（取 8 Plus D21 的表，只加缺的键）。

第 34 轮 Setup 第一屏没有壁纸：默认壁纸扩展 CollectionsPoster 每次起来约 0.5 秒就被
"memorystatus: killing_specific_process … (per-process-limit)" 杀掉（占用仅 ~6 MB）。iOS 16 的壁纸扩展靠
Extension/Override/com.apple.posterkit.provider（PosterProvider_Rendering_*SoftMemoryLimit）和
Angel/Override/com.apple.PosterBoard 定上限；从 iOS 12 搬来的 N56 表没有这些（也没有 Angel/DriverKit 类），
扩展落到极小的默认值。N56 已有的键保持 1 GB 机型的原值。
N56 表由 rootfs.n56_model_files 从 SystemA 复制到 System16，这里在原地合并（重复执行不变）。
"""
import plistlib
import tempfile

PLIST = "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist"


def merge(base, extra):
    """extra 里有、base 里没有的键递归补进 base；返回补入的路径。"""
    added = []

    def walk(b, e, path):
        for key, value in e.items():
            if key not in b:
                b[key] = value
                added.append(path + key)
            elif isinstance(b[key], dict) and isinstance(value, dict):
                walk(b[key], value, path + key + "/")
    walk(base, extra, "")
    return added


def apply(rd, mnt):
    n56 = plistlib.loads(rd.sh(f'cat "{mnt}/{PLIST.format("N56")}"'))
    d21 = plistlib.loads(rd.sh(f'cat "{mnt}/{PLIST.format("D21")}"'))
    if n56["Version4"]["PListDevice"]["MemoryCapacity"] != "1024":
        raise ValueError("N56 jetsam 表不是 1 GB 机型")
    added = merge(n56, d21)
    override = n56["Version4"].get("Extension", {}).get("Override", {})
    if "Angel" not in n56["Version4"] or "com.apple.posterkit.provider" not in override:
        raise ValueError("合并结果缺 PosterKit 相关条目")
    with tempfile.NamedTemporaryFile(suffix=".plist") as tmp:
        tmp.write(plistlib.dumps(n56, fmt=plistlib.FMT_BINARY))
        tmp.flush()
        rd.deploy_path(tmp.name, f"{mnt}/{PLIST.format('N56')}")
    rd.sh(f'/usr/sbin/chown 0:0 "{mnt}/{PLIST.format("N56")}" && chmod 644 "{mnt}/{PLIST.format("N56")}" && sync')
    return len(added)
