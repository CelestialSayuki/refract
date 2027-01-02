"""N56、N61 的 16：把 tvOS 16.6 内核里没有的驱动从 15.8.8（J96，已加上原机的音频驱动）整批搬进来的移植配置（REFRACT_PORT）。

事实（类型、槽号、对应关系）都照 Air 2 搬到同一个内核的那份，换成 J96 的地址。机型由环境变量 REFRACT_NATIVE 给。
"""
import os

from core import firmware
from patches.device.t7000.kc import native_build
from patches.system.ios16.kc import carry_a8x as air2
from patches.system.ios16.kc.carry_a8x import *                      # noqa: F401,F403
from patches.lib.epitaxy.classes.port import rehome

BOARD = os.environ.get("REFRACT_NATIVE", "n56").split("-")[0]
STOCK = firmware.get("j96-19H422/kernel.raw")
NAME = f"{BOARD}-carry16"
K12_PATH = native_build.donor(BOARD, 15, "com.apple.driver.AppleCS42L67Audio")
KEPT_IN = {}
MOVED_FIELDS, RECEIVER_SEEDS, GROWN_STACK, STRUCT_TYPES, CALL_SEEDS, LOAD_SEEDS = {}, {}, {}, (), {}, {}                              # Air 2 的是它的显示驱动用的
for _at in [at for at, to in air2.FIELD_SEEDS.items() if to == "IOMFBSwapIORequest"]:
    del air2.FIELD_SEEDS[_at]
NATIVE = "d21-20H392/kernel.raw"         # 所装系统自己的内核
ORDER = [
    "com.apple.driver.AppleLMBacklight",
    "com.apple.driver.AppleIPAppender",
    "com.apple.driver.AppleBasebandN61",
    "com.apple.driver.usb.hsic.cellular",
    "com.apple.driver.AppleEmbeddedAudioLibs",
    "com.apple.iokit.AppleARMIISAudio",
    "com.apple.driver.AppleEmbeddedAudio",
    "com.apple.iokit.IOMikeyBusFamily",
    "com.apple.driver.AppleCSEmbeddedAudio",
    "com.apple.driver.AppleCS35L19Amp",
    "com.apple.driver.AppleCS42L67Audio",
    "com.apple.driver.AppleEmbeddedMikeyBus",
    "com.apple.driver.AppleMikeyBusAudio",
    "com.apple.driver.AppleUSBAudio",
    "com.apple.driver.AppleUSBDeviceAudioController",
    "com.apple.driver.AppleUSBMike",
    "com.apple.driver.AppleIDAMInterface",
    "com.apple.driver.AppleUSBEthernetDevice",
    "com.apple.driver.AppleStockholmControl",
    "com.apple.driver.AppleH6CameraInterface",
    "com.apple.driver.AppleHDQGasGaugeControl",
    "com.apple.driver.AppleSPU",
    "com.apple.driver.AppleEmbeddedLightSensor",
    "com.apple.driver.AppleOscar",
    "com.apple.iokit.AppleSEPGenericTransfer",
    "com.apple.iokit.IOBiometricFamily",
    "com.apple.driver.AppleBiometricSensor",
    "com.apple.driver.AppleMesaSEPDriver",
    "com.apple.driver.AppleBiometricServices",
]
MANUAL, SITE_SEEDS, SETTLED = (rehome(table, firmware.get(air2.K12_PATH), STOCK) for table in (air2.MANUAL, air2.SITE_SEEDS, air2.SETTLED))

# 音频驱动里接收者推不出的四处，和搬进 15 时（native.py 的 SITE_SEEDS）是同样几条指令
SITE_SEEDS |= {0xfffffff005a76aa0: "AppleCS42L67Mikey", 0xfffffff005a76d84: "AppleCS42L67Mikey", 0xfffffff005a76ff4: "AppleCS42L67Mikey",
               0xfffffff005a7c214: "AppleCSCodecMikeyBus"}
