# J96 / J97 · macOS 12.6（实验性）

iPad mini 4 上的 macOS 12.6（21G115）。做法和 [J81](../j81/macos12.md) 完全一样：原机 iPadOS 15.8.8 的内核 + macOS 12.6 用户态，
补丁也是同一份（`patches/system/macos12`）。这里只写和 iPad Air 2 不同的地方、在 J96 上试过什么、还有什么没试。J97 从来没有上过机。

## 和 iPad Air 2 的差别

两台在同一份 IPSW 里，系统镜像、恢复 ramdisk、开机 logo 是同一份；内核（`ipad5` / `ipad5b`）、iBSS/iBEC、设备树、SEP 固件不同。

| | iPad Air 2（J81） | iPad mini 4（J96） |
| --- | --- | --- |
| CPU | A8X，3 核 | A8，2 核 |
| GPU | GXA6850，8 核；`AGXG4G`、`AGXMetalA8X` | GX6450，4 核；`AGXG4P`、`AGXMetalA8` |
| 显示驱动 | `AppleH7GADBE0`，eDP | `AppleH7ADBE0`，MIPI DSI |
| 背光 | `AppleARMBacklight` | 同左，另有 LP8559 使能芯片 |
| 喇叭功放 | MAX98721 ×2，出厂增益 0x16 | 同左，其余配置字节和保护参数不同 |
| 触摸 | `multi-touch,j82`，固件 C1F15,2 | `multi-touch,j96`，固件 C1F14,4；驱动类相同 |
| 蓝牙 | `uart3` | `uart1`，节点其余属性相同 |
| PMU、codec、充电、Touch ID、Oscar | d2207、cs42l81、k48、mesa、M8 | 相同（接的总线不同） |

## 内核

两个内核的本体（`__TEXT_EXEC`、`__DATA_CONST`、`__DATA` 等）逐字节相同；共有的 209 个 kext 的 LC_UUID 和各段大小都相同，只是排的位置不同。
只有 GPU、显示、触摸配置、电源管理等几个 kext 是各芯片自己的。所以：

- 补丁里的地址只按 Air 2 的内核写，构建时由 `patches/lib/kernel/same_build.py` 按“哪个 kext、哪一段、段内偏移”换算，是精确的；
- GPU 和显示驱动里的几个地址由 `patches/device/t7000/macos12/kc/moved.py` 给出（同一份源码各编一次，入口起 80 条指令全部对得上且唯一）；
- 每处照旧核对原指令。离线把 J81 和 J96 打完补丁的内核逐字比过：除了放代码的空闲区位置不同，改动一一对应。

iBEC 的两个补丁（TZ0 大小、横屏）按指令特征找，J96 上各找到两处；找不到时 `build` 报错停下。

iBoot64Patcher `-n` 在 J96 的 iBEC 上把 setenv 的白名单函数（`0x1d00`）找成了前面的 `0x17d8`，`refract-id` 写不进 NVRAM，
启动停在“写入设备标记失败”。`core/ibootpatch.py` 的 `fix_nvram_unlock` 在它之后纠正，只在正好是这种情况时动手。

## 内存

iPadOS 内核在可用页低于内存的 5% 时按档位杀进程，不看交换区。J96 上开着 YouTube（后台还有测试和 Spotlight）时一秒内杀了 223 个后台服务，交换区只用了约 160 MB；
launchservicesd 也被杀，菜单栏整条消失。两处改动：

- `dt.memory_thresholds`（开关 `kernel_low_jetsam`，2 GB 的 iPad5,x 默认开）：水位线降到 2%；
- `rootfs.jetsam`：launchservicesd、pboard 等拿不回状态的进程抬到 18 档。

同一个测试（以 60 MB/s 写满 900 MB，再保持 8 秒），改前后各跑一次，开机时长不同（改前 36 分钟，改后 3 分钟）：

| | 改前 | 改后 |
| --- | --- | --- |
| 被杀的服务 | 214 | 0 |
| 最长一次停顿 | 7.12 秒 | 0.06 秒 |

改后再加到 4 个进程各写 800 MB、间隔 14 秒启动（只跑了一次）：交换区用到 2.5 GB，被杀的服务 1 个（geod），最长停顿 0.76 秒，没有卡死。没有压到交换区用尽。

## 上机结果（J96）

2026-12-29，一台 32 GB 的 J96，装在 s6 / s7；测试时保留原机的 iPadOS 15.8.8，最后才清空。

- 启动三次，三次都进桌面；第三次是清空 iPadOS（`slots format`）之后，macOS 的数据还在。
- 使用者看过：画面、触摸、声音、Wi-Fi、网页视频正常；旋转、摄像头、蓝牙、亮度、按键、屏幕键盘、屏幕四角都试过，没发现问题（没有逐项记录）。
- 睡眠：插着电睡了一次，108 秒，唤醒正常。
- GPU：4 核，Metal 计算 759 亿次运算/秒，没有 GPU 恢复（`recoveryCount` 0）；OpenGL 自测 36 项全过。
- 插电满载 20 分钟（两个 CPU 核加 Metal 计算）：GPU 从 750 亿到 748 亿次运算/秒，没有明显降速（40 次读数在 686～754 亿之间）；电池从 26.4 °C 升到 31.1 °C，芯片温度和 CPU 频率没有测。没有 GPU 恢复、崩溃或重启，没有服务被杀。
- H.264 硬件编解码可用：1080p 编码 119 帧/秒，解码 151～155 帧/秒。HEVC 硬件不支持（-12906）。
- 49 个 App 各打开约 7 秒，没有崩溃。这只说明能打开，不说明里面的功能都正常。

## 已知问题

- **保留 iPadOS 时，装完以后 iPadOS 不能直接开机，会反复重启**：容器里有两个 System、两个 Data 角色。在 ramdisk 里把 macOS 两个卷的 role 清成 0
  （数据不动），iPadOS 15.8.8 就能启动（上机）；回 macOS 前要写回 `0x1`、`0x40`。现在没有切换的命令。
- Touch ID：在设置助理里录入会失败（SEP 返回 0x101），进桌面后在系统偏好设置里录入正常。清空 iPadOS 并手动开启 `kbtoken` 后，锁屏可以用指纹解锁；双系统默认不开。
- 有时开机后菜单栏的 Wi-Fi 图标一直像在连接，其实已经连上，点一下恢复。图标还在动时 `queryWiFiUIState` 已经是 `0x20000`（已连接），看起来是控制中心没有刷新显示；为什么没刷新还没找到。
- 32 GB 的机型保留 iPadOS 时，装完只剩约 5 GB；清空 iPadOS 后有 14 GB。
- 没有持续温控（和 J81 相同），机身更小，长时间满载要留意温度。

## 没有验证的

- J97 整机：只离线构建过设备树和内核。
- 长时间睡眠、用电池睡眠；充电没有细测。
- 显示：`kc.adbe_digital_modes` 写死 1536×2048、60 Hz，画面正常，没有读过面板实际值。
- GPU：驱动垫片（`agx_shim.c`）里“硬件不支持什么”的清单是在 A8X 上逐项测出来的，A8 按相同处理，没有逐项重测。
- 睡眠时 `bootstate.c` 清的 PMGR 寄存器（`0x20e029000`）：睡一次没有问题，位的含义没有在 A8 上核对。

## 使用

```sh
.venv/bin/python refract.py --device j96 init --allow-experimental
.venv/bin/python refract.py --device j96 ramdisk --allow-experimental
.venv/bin/python refract.py --device j96 slots --allow-experimental identify
.venv/bin/python refract.py --device j96 slots new macos12 --slices 6/7
.venv/bin/python refract.py --device j96 slots --allow-experimental install macos12
# 重新进入 DFU 后：
.venv/bin/python refract.py --device j96 slots --allow-experimental boot macos12
```

`--slices` 用 `identify` 显示的空号（J97 多一个基带卷，一般是 7/8）。安装前照 [J81 文档](../j81/macos12.md) 的警告操作。
