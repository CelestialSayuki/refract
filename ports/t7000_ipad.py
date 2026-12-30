"""iPad mini 4（A8，J96、J97）能装的系统：和 iPad Air 2 同一套（ports/ipad5.py），只有内核地址和 GPU 驱动不同。"""
from ports import ipad5


def ports(board):
    return ipad5.ports(
        board,
        # 内核补丁的地址按 Air 2 的内核写，这里换算；换算不了的（GPU、显示驱动）在 moved 里
        kernel_reference="j81-19H422/kernel.raw",
        kernel_moved="patches.device.t7000.macos12.kc.moved",
        agx_sites="patches.device.t7000.macos12.rootfs.agx_sites",
        kernel_ignore_cover=True,                # 磁性保护套合着会一直叫醒 macOS（dt.smart_cover、kc.timer_wake_dark）
    )
