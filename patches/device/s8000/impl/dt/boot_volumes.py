"""N66 只为新增的 System/Data 指定设备名，保留原机所有卷的角色。"""
import re

from patches.lib.devicetree import add_prop, find_node_by_path, node_name


def expected_paths(target, *, legacy=False):
    mounts = target["mounts"]
    system, data = mounts["system_b"], mounts["data_b"]
    if target["root_device"] != "disk1s" or target["root_part"] != system:
        raise ValueError("N66 根卷配置与系统记录不一致")
    reserved = set(target["slices"].values())
    if system == data or any(type(n) is not int or not 1 <= n <= 100 or n in reserved
                             for n in (system, data)):
        raise ValueError("System、Data 必须不同，且不能使用原机保留卷")
    root = f"disk1s{system}"
    if [arg for arg in target["bootargs"].split() if arg.startswith("rd=")] != ["rd=" + root]:
        raise ValueError("启动参数 rd 与 System 卷不一致")
    disk = "/dev/disk0s1s" if legacy else "/dev/disk1s"
    return {"System": f"{disk}{system}", "Data": f"{disk}{data}"}


def bind_fstab(tree, paths, *, verify=False, previous=None):
    fstab = find_node_by_path(tree, ["filesystems", "fstab"])
    if not fstab:
        raise ValueError("缺少 fstab")
    entries = {}
    for node in fstab:
        if not isinstance(node, list):
            continue
        fields = [prop for prop in node if isinstance(prop, dict)]
        props = {prop["name"]: prop.get("value") for prop in fields}
        name, role = props.get("vol.fs_name"), props.get("vol.fs_role")
        if name not in paths and role not in (1, 64):
            continue
        if (name not in paths or name in entries or len(props) != len(fields)
                or role != {"System": 1, "Data": 64}[name]
                or node_name(node) != name.lower() + "-vol"):
            raise ValueError("System/Data fstab 条目重复或角色不符")
        if verify or previous is not None or "vol.fs_spec" in props:
            current = props.get("vol.fs_spec")
            if current != paths[name] and (verify or previous is None or current != previous[name]):
                raise ValueError(f"{name} 的 vol.fs_spec 不符")
        entries[name] = (node, props.get("vol.fs_spec"))
    if entries.keys() != paths.keys():
        raise ValueError("fstab 缺少 System 或 Data")
    if verify:
        return
    changed = []
    for name, path in paths.items():
        node, current = entries[name]
        if current != path:
            add_prop(node, "vol.fs_spec", path, len(path) + 1, 3)
            changed.append(path)
    return changed


def align_root_name(raw, target):
    """只允许修改唯一 root-matching XML 中相同卷号的 BSD Name。"""
    name = expected_paths(target)["System"].removeprefix("/dev/").encode()
    # 原始镜像另含 ramdisk 的 rd=md0 字符串。核对本次完整参数串。
    if raw.count(b"\0" + target["bootargs"].encode() + b"\0") != 1:
        raise ValueError("实际 rd 与 System 卷不一致")
    marker = b"\0root-matching\0"
    if raw.count(marker) != 1:
        raise ValueError("root-matching 缺失或不唯一")
    start = raw.index(marker) + len(marker)
    end = raw.index(b"\0", start)
    xml = raw[start:end]
    match = re.fullmatch(rb'<dict ID="0"><key>IOProviderClass</key><string ID="1">IOService</string>'
                         rb'<key>BSD Name</key><string ID="2">(disk[0-9s]+)</string></dict>', xml)
    if not match or match[1] not in (name, f"disk0s1s{target['root_part']}".encode()):
        raise ValueError("root-matching 字典或卷号不符")
    updated = xml[:match.start(1)] + name + xml[match.end(1):]
    return raw[:start] + updated.ljust(len(xml), b"\0") + raw[end:]
