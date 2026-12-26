"""D21 20H392 的 libCommCenterBase。机型枚举与 TelephonyUtil 分开判断。"""
from patches.lib.dyld_cache import CACHE, plan_edits

PATCH_ID = "rootfs.n66_radio"
FILE = CACHE + ".31"
STOCK_SHA256 = "1237d57077a75d2be583c66f4d176a70fda8ec1e4b118b01e6c1fd9c944a5441"
PATCHED_SHA256 = "daba84443d439abddb214751b13ab6a0aba45aae082b13518ed102ff1e1dfb51"
STOCK_CDHASH = "ae5a5f265ab0e3a5f916f8eb5ef9d253026f8cfb"
PATCHED_CDHASH = "dcc862200ed42a21a108e72edec8df242feb4d4a"

# 19H422 的 N66 product 0x23 对应 Mav13 手机。20H392 删除了这一项，
# 原表分支回到 Unknown，构造时 RadioModuleType 留在 0，CommCenter 选 NoBB。
# 只给 0x23 选择 D21 手机配置 6，保留原机 product 和 Mav13 的设置。
# 同一构造路径的 0x1fa 是 Mav16 专用 Attach APN 选择位，N66 不使用。
EDITS = ((0x1F03BD4E4 + (0x23 - 0x21), "9d", "b6"),
         (0x1F0364BB8, "69ea0739", "7fea0739"))


def plan(root):
    changes = plan_edits(root, EDITS, owner=PATCH_ID)
    file, = changes["files"]
    directory, = file["directories"]
    if (file["path"] != FILE or directory["original_cdhash"] != STOCK_CDHASH
            or directory["cdhash"] != PATCHED_CDHASH or directory["page_size"] != 16384):
        raise ValueError("D21 20H392 CommCenter 机型表版本不符")
    return changes
