"""N66AP 机型参数，来自 15.8.8（19H422）的原机设备树和触控驱动。"""

TOUCH_PANELS = {
    "AppleMultitouchSPI - C1,N66": ("multi-touch,n66", "C1F5C,1"),
    "AppleMultitouchSPI - C1,N66,2": ("multi-touch,n66,2", "C1F5C,2"),
}
TOUCH_KEXT = "AppleMultitouchSPIN66"
DRIVERS = ("AppleD2365PMU", "AppleChestnutDisplayPMU", "ApplePinotLCD", "AppleSN2400Charger")

# 19H422 原机端口顺序。20H392 的 ApplePCIEHostBridge 按 apcie-bridge 匹配。
BRIDGES = ("s3e", "wlan", "baseband-pcie")
WLAN = "wlan-pcie,bcm4350"

IIC = "AppleARMIICDevice"
ARM = "AppleARMIODevice"
# 路径相对于 arm-io。
PCIE_MATCHES = (
    ("apcie", "apcie,s8000", "AppleS8000PCIe", ARM),
    ("nvme-mmu0", "nvme-mmu,s8000", "AppleS800xPCIe", ARM),
    ("dart-apcie0", "dart,s5l8960x", "AppleS5L8960XDART", ARM),
    ("dart-apcie0/mapper-apcie0", "iommu-mapper", "IODARTFamily", "IODARTMapperNub"),
) + tuple((f"apcie/pci-bridge{port}", "apcie-bridge", "AppleS8000PCIe", "IOPCIDevice")
          for port in range(len(BRIDGES)))

# 两路背光必须同时匹配。
MATCHES = (
    ("i2c0/pmu", "pmu,d2255", "AppleD2365PMU", IIC),
    ("i2c0/display-pmu", "display-pmu,chestnut", "AppleChestnutDisplayPMU", IIC),
    ("mipi-dsim/lcd", "lcd,pinot", "ApplePinotLCD", "AppleARMMIPIDSIDevice"),
    ("mipi-dsim", "mipi-dsim-1,synopsys", "AppleSynopsysMIPIDSI", ARM),
    ("disp0", "adbe0,s8000", "AppleH8ADBE0", ARM),
    ("i2c0/lm3539", "backlight,lm3539", "AppleLMBacklight", IIC),
    ("i2c2/lm3539-1", "backlight,lm3539", "AppleLMBacklight", IIC),
    ("i2c1/tigris", "charger,sn2400", "AppleSN2400Charger", IIC),
    ("i2c1/tristar", "tristar,cbtl1610", "AppleTriStar", IIC),
    ("uart5/gas-gauge", "gas-gauge,hdq", "AppleHDQGasGaugeControl", "IOService"),
    ("spi2/multi-touch", "multi-touch,n66,2", "AppleMultitouchSPI", "AppleARMSPIDevice"),
)

LINKS = (
    ("arm-io/mipi-dsim/lcd", "function-lcd_ldo", "arm-io/i2c0/display-pmu", b"dpLE"),
    ("arm-io/spi2/multi-touch", "function-power_ana", "arm-io/i2c0/display-pmu", b"dpLE"),
    ("arm-io/spi2/multi-touch", "function-power_ldo", "arm-io/i2c0/pmu", b"pmuL"),
    ("arm-io/disp0", "function-lcd_enable", "arm-io/mipi-dsim/lcd", b"lcdE"),
    ("backlight", "function-backlight_enable", "arm-io/i2c0/lm3539", b"bklE"),
    ("backlight", "function-backlight_enable1", "arm-io/i2c2/lm3539-1", b"bklE"),
    ("backlight", "function-disp_aap_ctrl", "arm-io/disp0", b"ADPa"),
    ("arm-io/pmgr/soc-tuner", "function-dispidle_ctrl", "arm-io/disp0", b"ADPi"),
    ("arm-io/i2c0/pmu", "function-get_vbus_detect", "arm-io/i2c1/tigris", b"VBUS"),
    ("arm-io/uart5/gas-gauge", "function-battery_swi_request", "arm-io/i2c1/tigris", b"HDQm"),
    ("arm-io/i2c1/tigris", "function-battery_alert", "arm-io/uart5/gas-gauge", b"bALR"),
    ("dock", "function-vbus_voltage", "arm-io/i2c1/tigris", b"adcV"),
    ("charger", "function-set_charger", "arm-io/i2c1/tigris", b"chrg"),
    ("arm-io/apcie/pci-bridge0", "function-dart_force_active", "arm-io/dart-apcie0", b"Fact"),
    ("arm-io/apcie/pci-bridge0", "function-nvme_mmu_force_active", "arm-io/nvme-mmu0", b"Fact"),
    ("arm-io/apcie/pci-bridge0/s3e", "function-pcie_port_control", "arm-io/apcie", b"PrtC"),
)
