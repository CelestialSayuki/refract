"""通用控制（Universal Control）的机型限制。

UniversalControl.framework 里判断本机型号能不能用的函数：取 hw 型号，逐个和写死的 15 个机型比对
（iMac16,x、iPad5,1~4、iPad6,11/12、MacBookAir7,x、MacBookPro11,4/5、MacBookPro12,1、Macmini7,1、MacPro6,1），
命中返回 NO，否则 YES；系统偏好设置·显示器据此决定是否显示「通用控制」，ensemble 守护进程也读它。
iPad Air 2（iPad5,3）在名单里。改成恒返回 YES（两处：首个比对命中的 mov w20,#0，与循环结束的 cset w20,hi）。
对端 Mac 那边的名单（"Ineligible Device Found Md ..."）不在本机，改不了。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = (
    # 第一个比对命中：mov w20, #0 → mov w20, #1
    (0x1F899571C, 0x52800014, 0x52800034),
    # 其余比对都没命中/命中：cset w20, hi → mov w20, #1
    (0x1F8995788, 0x1A9F97F4, 0x52800034),
)


def apply(paths):
    return patch_words(paths, SITES)
