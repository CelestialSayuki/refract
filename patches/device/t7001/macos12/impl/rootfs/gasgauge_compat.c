// 电量计插件（iPadOS AppleHDQGasGaugeHID）顶替 libSystem 用：re-export macOS 的 libSystem，
// 补 iOS 独有的 OSThermalNotificationCurrentLevel（macOS 没有，插件 dlopen 失败、没人读电量计）。
// macOS 不发 iOS 的热状态通知，恒报 Normal(0)。
int OSThermalNotificationCurrentLevel(void) { return 0; }
