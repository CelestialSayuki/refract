"""J72 基带（Mav7，radio 1）在 15.8.8 里缺的地方：与 14 相同（ios14/rootfs/baseband_product.py），只是地址不同，
另外 QMI 设置工作模式也不再认 radio 1（libABMCommandDriversEUR）。"""
from patches.device.s5l8960x.rootfs import baseband_product
from patches.device.s5l8960x.rootfs.baseband_product import Release


class BasebandProduct(baseband_product.BasebandProduct):
    id = "rootfs.baseband_product"
    release = Release(
        addresses={
            "HOST": 0x8bb80, "OPERATOR_NEW": 0xd0eb4, "STACK_CHK_FAIL": -0x7f693a8, "STACK_GUARD_SLOT": 0x34d61988,
            "CF_ALLOCATOR_SLOT": 0x34d61b50, "CF_DATA_CREATE": -0x42fff68, "FRAME_FREE": 0xd0140,
            "CREATE_SERIAL": 0xcfd5c, "PARSE_SERIAL": 0xcfd98, "RECEIVE": 0xcfdb0, "SEND": 0xcfdbc, "NEW_SERIAL": 0x9b654,
            "NEW_CHIP_ID": 0x9ba30, "PK_HASH_VTABLE": 0x34d675e0, "SET_WEIGHT": 0x4f9dc, "BOOTUP": 0x135b8,
            "PREPARE_STAGE": 0x1cbac, "PING_BOOTED": 0x138c0, "FILE_EXISTS": 0x75f4c, "FILE_READ": 0x7610c,
            "MBN_IMAGE": 0x9ccac, "ELF_PARSER": 0xa3a20, "DSP_IMAGE": 0xc5928, "EUR4_ITEM": 0x68c30,
            "SBL_VTABLE": 0x34d65a10, "APPS_VTABLE": 0x34d665c0, "HASH_VTABLE": 0x34d638a8,
        },
        host_size=0xdf8,
        hooks=(
            (0x08d94, 0xd10703ff, "query"),
            (0x838d4, 0xd106c3ff, "populate"),
            (0x88af8, 0xa9bc5ff8, "items"),
            (0x89728, 0xa9bd57f6, "complete"),
            (0x899e0, 0xd106c3ff, "hashes"),
        ),
        boot_call=(0x15528, 0x97fff824),
        prefix=0x3c019d08,
        personality=(
            (0x4a2dc, 0x94015187, 0x528003c0),
            (0x4b098, 0x3906da68, 0x3906da7f),
            (0x4b09c, 0x3906e268, 0x3906e27f),
            (0x4bb48, 0x39066a6a, 0x39066a7f),
            (0x4bb50, 0x3906666a, 0x3906667f),
            (0x4bb54, 0xb901a66a, 0xb901a67f),
            (0x4bb58, 0xb901b26a, 0xb901b27f),
            (0x4bb60, 0xfd000340, 0xf900035f),
            (0x4bb64, 0x3907026a, 0x3907027f),
            (0x4bb68, 0x3903f66a, 0x3903f67f),
        ),
        radio={
            "libBBUpdaterDynamic.dylib": (
                (0xc15a8, 0x94003c06), (0x50df8, 0x9401fdf2), (0x6ce64, 0x94018dd7), (0x74728, 0x94016fa6),
                (0x74bf0, 0x94016e74), (0x7de54, 0x940149db), (0x9c6cc, 0x9400cfbd), (0x9c91c, 0x9400cf29),
                (0xac010, 0x9400916c), (0xac1a4, 0x94009107), (0xb7244, 0x940064df), (0xb7420, 0x94006468),
                (0x7b374, 0x94015493), (0xcb70c, 0x940013ad),
            ),
            "libETLDynamic.dylib": (
                (0x066ac, 0x97cfae60), (0x07838, 0x97cfa9fd), (0x187c4, 0x97cf661a), (0x18d04, 0x97cf64ca),
                (0x1a910, 0x97cf5dc7), (0x1aa8c, 0x97cf5d68), (0x1d2e8, 0x97cf5351), (0x1dc68, 0x97cf50f1),
                (0x1dcc4, 0x97cf50da),
            ),
            "libABMCommandDriversEUR.dylib": (
                (0x436a0, 0x94026e63), (0x437b4, 0x94026e1e), (0xbf570, 0x94007eaf), (0x18b54, 0x94031936),
            ),
            "libBasebandManager.dylib": (
                (0x0a130, 0x97a325ef), (0x0a24c, 0x97a325a8), (0x23c54, 0x97a2bf26), (0x92f68, 0x97a10261),
                (0x92f88, 0x97a10259), (0xcb98c, 0x97a01fd8), (0xd5e3c, 0x979ff6ac), (0xe1c60, 0x979fc723),
                (0x1289a4, 0x979eabd2), (0x1291d8, 0x979ea9c5), (0x1291e8, 0x979ea9c1), (0x173e80, 0x979d7e9b),
            ),
            "ABMHelper": (
                (0x0266c, 0x94046dde), (0x03994, 0x94046914), (0x03aa4, 0x940468d0), (0x4b134, 0x94034b2c),
                (0x4b170, 0x94034b1d), (0x4bc18, 0x94034873), (0x4bc38, 0x9403486b), (0x958e4, 0x94022140),
                (0xdf544, 0x9400fa28), (0xdf5cc, 0x9400fa06), (0xe1ebc, 0x9400efca), (0x111240, 0x940032e9),
                (0x11cbac, 0x9400048e),
            ),
        },
        capabilities={
            "libBasebandManager.dylib": (0x13d74, 0xcb544, 0xcb558, 0xcb5cc, 0xcbc78),
            "ABMHelper": (0x952fc, 0x9549c, 0x954b0, 0x95524, 0x95be4),
        },
        edits={
            "libBBUpdaterDynamic.dylib": (
                (0x6cf40, 0x91382108, 0x910d2108),      # 初始化器：虚表换成 BBUEUR4Initializer
                (0x61178, 0x360001d6, 0x1400000e),      # 阶段 2 的上电：不先断电
                (0x68e08, 0x52800015, 0x529d4c15),      # 每个镜像之间等模块重新握手：60 秒（同 14）
                (0x9c70c, 0x97ff869a, 0x97ff313f),      # 编程器：BBUEUR4Programmer 的构造函数
                (0x9c710, 0xf908667f, 0x14000009),      # 不再换成 Mav10 的虚表
                (0xac118, 0x97ff1b77, 0x97fd6f07),      # 加载器：基类 BBUEURLoader
                (0x68cbc, 0x91018108, 0x91012108),      # 条目：rpm 按 SBL 镜像认
                (0xcb744, 0xd01a64c8, 0x901a64e8),      # 加载器版本：BBUEURLoaderVersion
                (0xcb748, 0x91050108, 0x91034108),
                (0xcb758, 0x97fe7bd2, 0x97ff332a),      #   它的解析函数
                (0x0e16c, 0x54000261, 0x14000013),      # 查询信息前总是复位
                (0x7b900, 0xb94006b5, 0x52800035),      # 序列号带芯片 ID 前缀
                (0xb57f0, 0xb94006e8, 0x52800028),      # 没有崩溃转储 GPIO
                (0x1be58, 0xb94006f7, 0x52800037),      # 没有基带文件系统分区
                (0x0a7b8, 0x531f7908, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 1
                (0xb33f4, 0x531f7908, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 1
                (0x07e38, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
                (0x0a5b4, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
                (0x0e408, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
                (0x0e8e4, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
                (0x880fc, 0xd106c3ff, 0x17ff7442),      # 固件清单：两个只对 Mav10 有意义的虚函数退回基类
                (0x8a1dc, 0xd10183ff, 0x17ffb179),
            ),
            "libETLDLOADDynamic.dylib": (
                (0x00bf0, 0x340000c0, 0x14000007),      # 取序列号的请求只发命令字（新版多一个 0xdd，Mav7 不认）
                (0x019b0, 0x540000c8, 0x14000006),      # 协议版本 0
                (0x019c8, 0x52800040, 0x52800000),      #   同上
            ),
            "libETLDynamic.dylib": (
                (0x28100, 0x52800600, 0x52800280),      # 清单摘要长度 0x30 → 0x14（SHA-1）
                (0x28178, 0x52800614, 0x52800294),      #   同上
            ),
        },
    )
