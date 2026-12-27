# iPhone 6s（N71m）

设备 `n71m`：N71mAP / iPhone8,1，A9（S8003）。原机系统 iOS 15.8.8（19H422），macOS 12.6 装在原机分区（s1–s7）之外的独立 APFS 卷上，原机 iOS 保留可启动。

默认从 iOS 15.8.8（19H422）内核重建 KC，同时生成 iBSS、iBEC、DeviceTree、TrustCache 启动镜像。设备专属补丁位于 `patches/device/n71m/macos12/`。

## 共同准备

```text
ipsw/iPhone_4.7_15.8.8_19H422_Restore.ipsw   # 提供内核、DT、启动链与固件
```

SSH ramdisk 需在 DFU 下准备（使用 iOS 15.8.8）：

```sh
cd tools/SSHRD_Script && ./sshrd.sh 15.8.8
```

## macOS 12.6

目标 `n71m-macos12`：借用 iOS 15.8.8（19H422）内核与启动链，用户态为 macOS 12.6（21G115）。采用独立单卷方案（不写入原机 s1–s7，不设 APFS 卷组角色），`ipsw/` 中另外放入：

```text
ipsw/UniversalMac_12.6_21G115_Restore.ipsw   # macOS 12.6 用户态
```

构建与启动：

```sh
.venv/bin/python refract.py --device n71m build --system macos12-1
.venv/bin/python refract.py --device n71m boot --system macos12-1
```

| 当前状态 | 说明 |
| --- | --- |
| 已实机验证 | DFU 启动至 Setup Assistant 与 macOS 桌面、管理员账户创建与登录、横屏显示（`refract-rotate`）、Metal/AGX 用户态叠加层、触摸输入、本机芯片识别（`Apple A9`）、Wi-Fi 联网、SEP 等待跳过与 LSE/SHA-512 模拟 |
| 限制与待完善 | 单卷无加密（不支持 FileVault / 硬件 SEP Data 加密）、SEP 尚未拉起导致 Touch ID 不可用且自动休眠触发 `AppleSEPManager` panic（需关闭自动休眠规避）；蓝牙、音频、相机尚未验证 |

详细硬件规格、补丁要点与已知限制见 [macos12.md](macos12.md)。
