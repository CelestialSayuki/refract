"""原机 12.5.8 设备树加新系统的卷表，和装 iPadOS 时相同；system/macos12 的那份是给原机就停在 15.8.8 的机型用的。"""
from patches.shared.dt import base


class Base(base.Base):
    id = "dt.base"
