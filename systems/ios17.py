"""iPadOS 17.7.12。只供 prepare 读取，不登记到能安装的 PORTS。"""
from ports.ipsw_sources import SOURCES, ipsw_for

_NAME = ipsw_for("j71b", "21H472")
SYSTEM = {
    "version": "ios17", "os_version": "17.7.12", "build": "21H472",
    "ipsw": _NAME, "sha256": SOURCES[_NAME]["sha256"],
    "prepare_only": True,
}
