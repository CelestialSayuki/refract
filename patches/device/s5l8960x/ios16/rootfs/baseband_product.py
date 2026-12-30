"""J72 基带（Mav7，15 里是 radio 1）在 16.7 里缺的地方。升级程序的改法与 14、15 相同，只是地址不同；其余三处：

机型表   16 重编了 radio 号，1 改指 Mav10，机型表里也没有 J72 了。查表失败的分支改成给出 product 0x12、radio 1、vendor 1（高通），
         于是各处自动按 Mav10 走，不用再像 15 那样逐个改取 radio 的调用。
能力函数 Mav7 与 Mav10 不同的那些，整个函数换成返回 15 给 J72 的值（values）。升级程序里的重试次数、固件目录也归这里管了。
硬件配置 借 iPad Pro 12.9（product 0x21，16 的配置 0），再关掉 Mav7 没有的功能；字段按两代共有的机型逐个对齐过。
"""
from patches.device.s5l8960x.rootfs import baseband_product
from patches.device.s5l8960x.rootfs.baseband_product import Release

# 能力函数在 libTelephonyUtilDynamic 和 libBasebandCapabilities 里各有一份，两边都固定：TelephonyUtil 的名字、另一边的名字、值
VALUES = (
    ("IPCSupportsUnifiedQmux", "3ipc19supportsUnifiedQmux", 0),
    ("IPCSupportsIPMetadataTrailer", "3ipc25supportsIPMetadataTrailer", 0),
    ("RemoteFilesystemSupported", "5radio25remoteFilesystemSupported", 0),              # 没有基带文件系统分区
    ("CoredumpSupportsGPIOSignalling", "8coredump22supportsGPIOSignalling", 0),
    ("CoreDumpSupportsGPIOSignalling", None, 0),
    ("AccessoryDetectionForARTDSupported", "5radio34accessoryDetectionForARTDSupported", 0),
    ("AccessoryTypeDetectionForARTDSupported", "5radio38accessoryTypeDetectionForARTDSupported", 0),
    ("TxPowerAudioJackReportSupported", "7txpower24audioJackReportSupported", 0),
    ("HSICGetNumControlChannels", "4hsic21getNumControlChannels", 5),
    ("HSICGetBootedProductID", "4hsic18getBootedProductID", 0x9033),
    ("DIAGGetBootedProductID", "4diag18getBootedProductID", 0x9033),
    ("GetChipID", "5radio9getChipID", 0xabcd77),
    ("FusingDefaultCertID", "6fusing13defaultCertID", 0xcc3153a8),
    ("GetFirmwarePath", "5radio15getFirmwarePath", b"/usr/local/standalone/firmware/Baseband/Mav7Mav8"),
    ("GetFirmwarePrefix", "5radio17getFirmwarePrefix", b"Mav7Mav8-"),
    ("GetFirmwarePathSuffix", None, b"/Mav7Mav8"),                                      # 另一边是内联的，见 edits
    (None, "7updater24getLoaderConnectAttempts", 4),
    (None, "7updater27getInitialStagePingAttempts", 1),
    (None, "7updater34shouldFDRDataInstanceIncludeChipID", 1),                          # 序列号带芯片 ID 前缀
)
TELEPHONY, CAPABILITIES = "libTelephonyUtilDynamic.dylib", "libBasebandCapabilities.dylib"


class BasebandProduct(baseband_product.BasebandProduct):
    id = "rootfs.baseband_product"
    release = Release(
        addresses={
            "HOST": 0x93c1c, "OPERATOR_NEW": 0xd7684, "STACK_CHK_FAIL": 0x5d751ac, "STACK_GUARD_SLOT": 0x1f3a08d8,
            "CF_ALLOCATOR_SLOT": 0x1f3a8ee8, "CF_DATA_CREATE": 0x5d732bc, "FRAME_FREE": 0x5d73a24,
            "CREATE_SERIAL": 0x5d73640, "PARSE_SERIAL": 0x5d7367c, "RECEIVE": 0x5d73694, "SEND": 0x5d736a0,
            "NEW_SERIAL": 0xa26cc, "NEW_CHIP_ID": 0xa2aa4, "PK_HASH_VTABLE": 0x1d47d6d0, "SET_WEIGHT": 0x4dcc4,
            "BOOTUP": 0x131dc, "PREPARE_STAGE": 0x1b5c8, "PING_BOOTED": 0x134c0, "FILE_EXISTS": 0x7c8ec,
            "FILE_READ": 0x7cac8, "MBN_IMAGE": 0xa3d84, "ELF_PARSER": 0xaaa94, "DSP_IMAGE": 0xc6d38, "EUR4_ITEM": 0x65ab8,
            "SBL_VTABLE": 0x1d47b6e8, "APPS_VTABLE": 0x1d47c648, "HASH_VTABLE": 0x1d4795d8, "CHANNEL": 0x98,
        },
        host_size=0xdf8,
        hooks=(
            (0x0a848, 0xd10703ff, "query"),
            (0x8c160, 0xd106c3ff, "populate"),
            (0x91118, 0xa9bd57f6, "items"),
            (0x91aac, 0xa9be4ff4, "complete"),
            (0x91c10, 0xd10683ff, "hashes"),
        ),
        boot_call=(0x14cc0, 0x97fff947),
        prefix=0x219b0560,
        personality=(
            (0x4de10, 0x94f2d492, 0x52800420),      # bl _TelephonyRadiosGetProduct → mov w0, #0x21
            (0x4f06c, 0xb90002a0, 0xb90002bf),      # eSIM 卡槽数（+0x13c）= 0
            (0x4f094, 0xb9014268, 0xb901427f),      # +0x140（15 的 +0x19c）= 0
            (0x4f370, 0x39074669, 0x3907467f),      # +0x1d1（15 的 +0x19a）= 0
            (0x4f378, 0xb901d669, 0xb901d67f),      # +0x1d4（15 的 +0x1a4）= 0
            (0x4f37c, 0xb901e269, 0xb901e27f),      # +0x1e0（15 的 +0x1b0）= 0
            (0x4f380, 0x3907c269, 0x3907c27f),      # +0x1f0（15 的 +0x1c0）= 0
            (0x4f390, 0x7901fa69, 0x7901fa7f),      # +0xfc（15 的 +0x199，Mav13 式激活）= 0
            (0x4f490, 0x39079a68, 0x39079a7f),      # +0x1e6（15 的 +0x1b6）= 0
            (0x4f494, 0x3907a268, 0x3907a27f),      # +0x1e8（15 的 +0x1b8）= 0
        ),
        edits={
            "libBBUpdaterDynamic.dylib": (
                (0x69c8c, 0x91362108, 0x91024108),      # 初始化器：虚表换成 BBUEUR4Initializer
                (0x5e544, 0x360001d6, 0x1400000e),      # 阶段 2 的上电：不先断电
                (0x65c90, 0x52800015, 0x529d4c15),      # 每个镜像之间等模块重新握手：60 秒（同 14）
                (0xa3798, 0x97ff88d6, 0x97ff08be),      # 编程器：BBUEUR4Programmer 的构造函数
                (0xa379c, 0xf908667f, 0x14000009),      # 不再换成 Mav10 的虚表
                (0xb1c70, 0x97fef650, 0x97fd5fa3),      # 加载器：基类 BBUEURLoader
                (0x65b44, 0x9136a108, 0x91364108),      # 条目：rpm 按 SBL 镜像认
                (0xd1384, 0xb00e9d48, 0x900e9d68),      # 加载器版本：BBUEURLoaderVersion
                (0xd1388, 0x913a2108, 0x91070108),
                (0xd1398, 0x97fe57ea, 0x97ff3957),      #   它的解析函数
                (0x0f0b0, 0x34000240, 0x14000012),      # 查询信息前总是复位
                (0x90798, 0xd106c3ff, 0x17ff46bb),      # 固件清单：两个只对 Mav10 有意义的虚函数退回基类
                (0x922cc, 0xd10143ff, 0x17ffab92),
            ),
            "libETLDLOADDynamic.dylib": (
                (0x00c1c, 0x340000c0, 0x14000007),      # 取序列号的请求只发命令字（新版多一个 0xdd，Mav7 不认）
                (0x019e8, 0x1a881500, 0x52800000),      # 协议版本 0
            ),
            "libETLDynamic.dylib": (
                (0x26860, 0x9a880120, 0xd2800280),      # 清单摘要长度 0x20 → 0x14（SHA-1）
                (0x26898, 0x9a880135, 0xd2800295),      #   同上
            ),
            TELEPHONY: (
                # _TelephonyRadiosDetermineRadio 查表失败：写 product / radio / vendor
                (0x08174, 0xb90d313f, 0x5280024a), (0x08178, 0xb02729e9, 0xb90d312a),
                (0x0817c, 0xb90d353f, 0x5280002a), (0x08180, 0xb02729e9, 0xb90d352a),
                (0x08184, 0xb90d393f, 0xb90d392a), (0x08188, 0xb90d811f, 0x14000076),
                (0x2f3cc, 0x52920228, 0x52920668),      # 基带启动后的 USB 产品号：0x9011 → 0x9033
            ),
            CAPABILITIES: (
                # USB 产品号，同上
                (0x05244, 0x52920228, 0x52920668), (0x08940, 0x52920228, 0x52920668),
                # 固件目录后缀：getFirmwarePathSuffix 的初始化改取接在后面的 "/Mav7Mav8"
                (0x01cc8, 0x90000074, 0x10000054), (0x01ccc, 0x910e1294, 0x14000009),
                (0x01cd0, 0xf9020e74, 0x76614d2f), (0x01cd4, 0x94636f27, 0x76614d37), (0x01cd8, 0x51000408, 0x00000038),
            ),
        },
        values={
            TELEPHONY: {b"_TelephonyCapabilitiesRadio" + name.encode(): value for name, _, value in VALUES if name},
            CAPABILITIES: {f"__ZN12capabilities2bb{name}Ev".encode(): value for _, name, value in VALUES if name},
        },
    )
