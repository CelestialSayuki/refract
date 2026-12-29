# iPad mini 4 Wi-Fi（J96）

设备 `j96`：J96AP / iPad5,1，A8（T7000，2 核），2 GB 内存。原机系统 iPadOS 15.8.8（19H422）。蜂窝版见 [J97](../j97/README.md)。

**状态：macOS 12.6 已在一台 32 GB 的 J96 上启动三次，都能进桌面使用（实验性）。** 试过什么、没试过什么见 [macos12.md](macos12.md)。

`ipsw/` 里的两份包与 [J81 的 macOS 12.6 移植](../j81/macos12.md) 相同：iPad mini 4 和 iPad Air 2 在同一份 iPadOS IPSW 里。

> iPhone 6 / 6 Plus 也是 A8，CPID 同为 `0x7000`。进 DFU 之后先看 `irecovery -q` 的 `MODEL`（`j96ap`）和 `BDID`（`0x08`；J97 是 `0x0a`），
> 不要只看 CPID；操作时只连这一台。
