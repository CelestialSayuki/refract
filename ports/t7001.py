"""iPad Air 2（A8X）能装的系统，J81、J82 共用。内核补丁的地址就是按它的内核写的，不用换算。"""
from ports import ipad5


def ports(board):
    return ipad5.ports(board, agx_sites="patches.device.t7001.macos12.rootfs.agx_sites")
