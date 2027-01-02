<div align="center">

<img src="docs/assets/logo.png" width="160" alt="Refract">

# Refract

**讓 Apple 已停止支援的舊裝置跑上更新的系統**

Refract 原名 `n56-patcher`。

> *A million stories come to an end, and a million stories go on, retold.*
>
> — Arcaea

停止支援的那天，這些裝置的故事並沒有寫完。新的系統穿過舊的硬體，像光穿過玻璃，方向偏折了，仍是同一束光。

所以叫它 Refract，折射。

[简体中文](README.md) · [English](README.en.md) · 繁體中文 · [日本語](README.ja.md) · [Français](README.fr.md)

![Host](https://img.shields.io/badge/Host-macOS%20%2F%20Linux-30363D?style=flat-square)
![Language](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)

[網站](https://celestialsayuki.com/refract/) · [支援的裝置](#支援的裝置) · [快速開始](#快速開始) · [參與開發](#參與開發) · [作者](#作者) · [支持專案](#支持專案)

</div>

---

Refract 把為新機型發布的系統移植到舊裝置上：iPhone 上的新版 iOS，也包括在 iPad 上執行的 macOS。從同代晶片的 donor 韌體重建核心集合、裝置樹、TrustCache 和開機映像，把缺少的驅動與使用者態元件移植過來，裝在原機系統旁邊的獨立卷上，經 DFU 開機。原機系統保留可用，多個系統可以並存。

每個目標是「裝置 × 系統」，例如 `n56-ios16`、`j81-macos12`。裝置、系統與移植設定分開描述，新裝置只需加自己的設定和補丁，見[程式結構與新增裝置](docs/patch-layout.md)（簡體中文）。

> [!WARNING]
> 本工具會在裝置上建立卷並寫入系統，操作前請自行備份。本專案與 Apple 無關，按現狀提供，風險由使用者自行承擔。

## 支援的裝置

| 裝置 | 晶片 | 原機系統 | 已移植系統 | 文件 |
| --- | --- | --- | --- | --- |
| iPhone 6 Plus（`n56`） | A8 | iOS 12.5.8 | iOS 13.7、14.8、15.8.8、16.7.16 | [docs/n56](docs/n56/README.md)（簡體中文） |
| iPhone 6（`n61`） | A8 | iOS 12.5.8 | iOS 13.7、14.8、15.8.8、16.7.16 | [docs/n61](docs/n61/README.md)（簡體中文） |
| iPhone 6s Plus（`n66`，僅三星 A9） | A9 | iOS 15.8.8 | iOS 16.7.16（實驗性；安裝後原機系統無法開機） | [docs/n66](docs/n66/README.md)（簡體中文） |
| iPad Air 2（`j81`） | A8X | iPadOS 15.8.8 | macOS 12.6；iPadOS 16.7.16、17.7.12（實驗性） | [docs/j81](docs/j81/macos12.md)（簡體中文） |
| iPad Air 2 行動網路版（`j82`） | A8X | iPadOS 15.8.8 | macOS 12.6（實驗性） | [docs/j82](docs/j82/README.md)（簡體中文） |
| iPad mini 4 Wi-Fi（`j96`）、行動網路版（`j97`） | A8 | iPadOS 15.8.8 | macOS 12.6（實驗性；`j96` 已上機，`j97` 未上機） | [docs/j96](docs/j96/README.md)（簡體中文） |
| iPad Air 行動網路版（`j72`） | A7 | iOS 12.5.8 | iPadOS 13.7、14.8、15.8.8、16.7.16、17.7.12 | [docs/j72](docs/j72/README.md)（簡體中文） |
| iPad Air Wi-Fi（`j71`） | A7 | iOS 12.5.8 | iPadOS 13.7、14.8、15.8.8、16.7.16；17.7.12（實驗性） | [docs/j71](docs/j71/README.md)（簡體中文） |
| iPad mini 2 Wi-Fi（`j85`） | A7 | iOS 12.5.8 | iPadOS 13.7、14.8、15.8.8、16.7.16；macOS 12.6（實驗性） | [docs/j85](docs/j85/README.md)（簡體中文） |
| iPad mini 2 行動網路版（`j86`） | A7 | iOS 12.5.8 | macOS 12.6（實驗性，已在一台裝置上驗證桌面和 Wi-Fi 上網） | [docs/j86](docs/j86/README.md)（簡體中文） |

目前不標實驗性的只有 J71、J72、J85 的 iPadOS 13.7、14.8、15.8.8、16.7.16，以及 J72 的 17.7.12。其他目標都是實驗性的：除 `list` 外各階段要加 `--allow-experimental`，可用與不可用的功能見各自文件。

每台裝置各系統所需的 IPSW、可用功能和技術結論都在它的文件裡。

## 快速開始

### 1. 準備環境

完整安裝流程需要 iPhoneOS SDK：macOS 上用 Xcode 內建的（只做離線主機建置時，Command Line Tools 即可），Linux 上由 `tools/setup.py` 下載。專案需要 Python 3.10+，建議建立獨立環境，不修改 macOS 內建 Python：

```sh
git clone --recursive https://github.com/CelestialSayuki/refract.git
cd refract
tools/bootstrap.sh
source .venv/bin/activate
```

已有原始碼、只需修正 Intel / ARM 工具架構時，使用 `tools/bootstrap.sh --host-only`。可執行 `python tools/host/doctor.py --target n56-ios15` 檢查主機環境。使用 sudo 時請明確指定 `.venv/bin/python`，避免退回系統 Python。

Linux（Ubuntu / Debian）上還需先安裝系統套件：

```sh
sudo apt install p7zip-full libusb-1.0-0-dev libssl-dev xxd usbmuxd libimobiledevice-utils usbutils libattr1-dev libbz2-dev zlib1g-dev clang lld llvm cmake libarchive-tools zstd
```

Linux 上 `tools/setup.py` 會從 GitHub Releases 下載 iPhoneOS 16.5 SDK。它不讀 git 的 `url.*.insteadOf`；網路慢時設定 `https_proxy`，或手動下載 [iPhoneOS16.5.sdk.tar.xz](https://github.com/theos/sdks/releases/download/master-146e41f/iPhoneOS16.5.sdk.tar.xz)，核對 SHA-256（見 [tools/host/fetch_ios_sdk.py](tools/host/fetch_ios_sdk.py)）後解壓到 `tools/bin/`。`tools/bin/iPhoneOS16.5.sdk/` 已存在就不再下載。

`tools/setup.py` 會產生 `donors/`（checkra1n 使用者態、apfs 工具等）並從原始碼建置 gaster；之後缺少的 donor 和 IPSW 衍生輸入由 `refract.py init` 補齊（`all` 會自動先執行）。首次建置需裝置處於 DFU，用於解密 iBSS、iBEC。

下載 checkra1n 時若出現 `CERTIFICATE_VERIFY_FAILED`，是 python.org 版 Python 沒裝根憑證：腳本會自動改用系統憑證或 `curl`；也可執行 Python 目錄下的 `Install Certificates.command`，或手動下載 0.12.4 DMG 後用 `CHECKRA1N_DMG=/path/checkra1n.dmg python3 tools/setup.py` 離線完成。

### 2. 下載 IPSW

依裝置文件的清單從 Apple 下載 IPSW，檔名不變，放入 `ipsw/`。首次需要 rootfs 時，流程會把 DMG 解出到 `ipsw/cache/`，之後直接重用。

### 3. 安裝與開機

裝置進入 DFU，識別分割區後新建並安裝一個系統：

```sh
.venv/bin/python refract.py slots identify
.venv/bin/python refract.py all --system new:16
# 之後開機：
.venv/bin/python refract.py boot --system 16
# 越獄安全模式（本次開機不跑 rc.d、不載入越獄常駐程式）：
.venv/bin/python refract.py boot --system 16 --safe-mode
# 本機網頁介面：
.venv/bin/python gui.py
```

macOS 上全程不需要 `sudo`；Linux 上寫入系統的階段要在命令前加 `sudo`。

`devices/` 下只有一台裝置時自動選它；有多台時用 `--device <裝置>` 指定。

```mermaid
flowchart LR
  A["缺檔時解密 iBSS、iBEC"] --> B["進 ramdisk"] --> C["重新擷取 IM4M"] --> D["安裝"] --> E["建置"] --> F["開機"]
```

> [!IMPORTANT]
> - 第一次送開機鏈時，Refract 在 iBEC 裡往 NVRAM 寫一個隨機標記 `refract-id`。刷機會清掉它，下次送開機鏈時 Refract 發現標記沒了，就把這台裝置以前的記錄移到 `state/<裝置>/stale/`，重新開一份，需要重新 `extract-im4m`、快照、安裝。IM4M 一換，開機包會自動重簽。
> - 多系統分割區、開機和 donor 快照見 [docs/volumes.md](docs/volumes.md)（簡體中文）。
> - 網頁介面支援简体中文、English、繁體中文、日本語、Français，在頂欄切換；主控台日誌來自命令列，保持簡體中文。

### 本機目錄

以下目錄已加入 Git 忽略規則：

| 目錄 | 內容 |
| --- | --- |
| `ipsw/` | 自行下載的 IPSW；衍生輸入由建置自動產生到 `ipsw/cache/derived/` |
| `donors/` | `tools/setup.py` 產生的韌體輸入 |
| `state/<裝置>/<ECID>/<標記>/` | 這台裝置這次刷機後的狀態：IM4M、系統與分割區記錄、donor 快照、LLB 備份 |
| `build/` | 建置結果 |

## 參與開發

歡迎貢獻新裝置、新系統和修正，請先讀 [CONTRIBUTING.md](CONTRIBUTING.md)。程式結構見 [docs/patch-layout.md](docs/patch-layout.md)，上游工具見 [tools/UPSTREAM.md](tools/UPSTREAM.md)。

## 作者

**CelestialSayuki（Celestial紗雪）** · [GitHub](https://github.com/CelestialSayuki) · [X](https://x.com/CelestialSayuki) · [Telegram](https://t.me/CelestialSayuki) · [Bilibili](https://space.bilibili.com/514518697) · [Email](mailto:CelestialSayuki@qq.com) · [infodrop.cn](https://infodrop.cn)

## 支持專案

如果這個專案幫到了你，歡迎[贊助支持](DONATE.md) 🥺

說句心裡話：為了把新系統一點一點跑起來，這個專案到現在光 AI 就用掉了 **3000 多美元額度** 的 token……如果它幫你省了時間，請我喝杯奶茶也好，一塊兩塊都是莫大的鼓勵 🥺🙏

## Star 走勢

<a href="https://star-history.com/#CelestialSayuki/refract&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=CelestialSayuki/refract&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=CelestialSayuki/refract&type=Date" alt="Star History">
  </picture>
</a>

## 授權條款

本專案以 [GPL-3.0](LICENSE) 授權。`tools/checkra1n-kpf/` 保留上游 PongoOS 的 MIT 授權，見各檔案開頭；submodule 遵循各自上游的授權。儲存庫不包含 Apple 韌體，IPSW 不在本授權範圍內。
