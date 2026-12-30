"""N66 的 16：把 D21（所装系统自己的内核，同为 16.7.16）的驱动搬进 J71s 内核的移植配置（REFRACT_PORT）。两份内核同版本，类没有变化。"""
NAME = "d21-carry16"
SPLIT_OLD = True
K12_PATH = "d21-20H392/kernel.raw"
K13_PATH = "j71s-20H392/kernel.raw"
CTOR12 = (0xfffffff0076dfc74, 0xfffffff0076e054c)
CTOR13 = (0xfffffff0076cfea0, 0xfffffff0076d0860)
IOSERVICE_N12 = 168
ORDER = [
    "com.apple.driver.AppleChestnutDisplayPMU",
    "com.apple.driver.ApplePinotLCD",
    "com.apple.driver.AppleBasebandPCI",
    "com.apple.driver.AppleBasebandPCIMAVControl",
    "com.apple.driver.AppleBasebandPCIMAVPDP",
]

SETTLED = {0xfffffff0062fe630: "取的是普通字段，前后同一个对象还读 0xf0 处的 32 位计数"}
MANUAL = {0xfffffff0055a9114: 0xfffffff005979114, 0xfffffff0055a9118: 0xfffffff005979118}       # 相邻的两个只有一条指令的函数，按位置定
