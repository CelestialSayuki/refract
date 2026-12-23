"""设备上实际部署的是哪一份：各 rootfs 补丁部署成功时把那一刻的 cdhash 存下来，TrustCache 一并收进去。

build 总按现在的代码重做改写层和显卡层，TrustCache 收的是新文件的 cdhash；而 rootfs.macos_userland、rootfs.ipados、
rootfs.macos_data、rootfs.ios_activation 没有断点版本（多半因为层里有 firmlink 落点），装好的系统上 patch-rootfs 不会
重跑它们。代码一变就重建启动包，设备上仍是
旧文件，它们的 cdhash 却不在 TrustCache 里：系统库（DSC）、显卡驱动起不来，整机进不了系统。把部署时的那份也收进去，
旧系统配新启动包照常能用，只是用不上新代码，要重装才更新。

记录在工作目录的 macos-deployed.json：{补丁 id: [[cdhash, 类型], …]}，重装时由各补丁覆盖。
"""
import json
import os
from pathlib import Path

from core import log

RECORD = "macos-deployed.json"
REINSTALL_ONLY = ("rootfs.macos_userland", "rootfs.ipados", "rootfs.macos_data", "rootfs.ios_activation")    # 装好以后不会自动更新的层


def _load(ctx):
    path = Path(ctx.wk(RECORD))
    return json.loads(path.read_text()) if path.is_file() else {}


def record(ctx, patch_id, rows):
    """部署成功后调。rows：[(cdhash 十六进制, 哈希类型)]。"""
    path = Path(ctx.wk(RECORD))
    table = {**_load(ctx), patch_id: sorted({(h, int(kind)) for h, kind in rows})}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(table, indent=0) + "\n")
    os.replace(tmp, path)


def adopt(ctx, patch_id, rows):
    """有这个记录之前装的系统：断点说部署过、却没有记录时，把工作目录里现成的 cdhash 清单当作部署的那份。
    要在按新代码重做这一层之前调。rows 是取清单的函数，只在需要时调。"""
    if patch_id in _load(ctx) or not os.path.exists(ctx.wk(f".checkpoints/{patch_id}")):
        return
    record(ctx, patch_id, rows())


def merge(ctx, current):
    """TrustCache 要另外收的旧 cdhash：部署时有、现在的层（current：全部 [(cdhash, 类型)]）里没有的。"""
    now = {h for h, _ in current}
    extra, behind = [], []
    for patch_id, rows in _load(ctx).items():
        old = [(h, kind) for h, kind in rows if h not in now]
        extra += old
        if old and patch_id in REINSTALL_ONLY:
            behind.append(f"{patch_id}（{len(old)} 个）")
    if behind:
        log.warn(f"这些层的代码在装系统之后变了，设备上还是旧文件：{'、'.join(behind)}。旧文件继续收进 TrustCache，"
                 "系统照常能启动；要用上新代码得重装（install，会清空 Data）")
    return extra
