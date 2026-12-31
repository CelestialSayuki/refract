"""iPad mini 2 蜂窝版（J86）。仅 macOS 12.6，实验性，未移植蜂窝数据功能。"""
from ports.s5l8960x import macos12

PORTS = {"macos12": macos12()}
PORTS["macos12"]["patches"].append("kc.trackpad_bt")
