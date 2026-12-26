"""rootful：System 改读写挂载，与 N56 的 15 相同；卷号已在 dt.base 里写好。"""
from patches.system.ios15.dt.rootful_data import RootfulData as Base


class RootfulData(Base):
    requires = ("dt.base", "kc.ssv_livefs")
    after = ("dt.base",)
