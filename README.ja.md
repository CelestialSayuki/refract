<div align="center">

<img src="docs/assets/logo.png" width="160" alt="Refract">

# Refract

**Apple のサポートが終わった古いデバイスで、より新しいシステムを動かす**

Refract の旧名は `n56-patcher` です。

> *A million stories come to an end, and a million stories go on, retold.*
>
> — Arcaea

サポートが終わった日、これらのデバイスの物語はまだ書き終わっていなかった。新しいシステムは古いハードウェアを通り抜ける。光がガラスを通るように、向きを曲げながら、同じ光のままで。

だから、Refract――屈折。

[简体中文](README.md) · [English](README.en.md) · [繁體中文](README.zh-TW.md) · 日本語 · [Français](README.fr.md)

![Host](https://img.shields.io/badge/Host-macOS%20%2F%20Linux-30363D?style=flat-square)
![Language](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)

[ウェブサイト](https://celestialsayuki.com/refract/) · [対応デバイス](#対応デバイス) · [クイックスタート](#クイックスタート) · [開発に参加する](#開発に参加する) · [作者](#作者) · [プロジェクトの支援](#プロジェクトの支援)

</div>

---

Refract は新しい機種向けにリリースされたシステムを古いデバイスへ移植します。iPhone では新しい iOS、iPad では macOS を動かします。同世代チップの donor ファームウェアからカーネルコレクション、DeviceTree、TrustCache、起動イメージを再構築し、足りないドライバとユーザーランドを移植して、元のシステムとは別のボリュームにインストールし、DFU から起動します。元のシステムはそのまま使え、複数のシステムを共存させられます。

各ターゲットは「デバイス × システム」の組み合わせです（例：`n56-ios16`、`j81-macos12`）。デバイス、システム、移植設定は別々に記述されるため、新しいデバイスは自分の設定とパッチを追加するだけで済みます。[コード構成とデバイスの追加](docs/patch-layout.md)（中国語）を参照してください。

> [!WARNING]
> このツールはデバイス上にボリュームを作成し、システムを書き込みます。作業前に必ずバックアップしてください。本プロジェクトは Apple とは無関係で、現状のまま提供されます。利用は自己責任でお願いします。

## 対応デバイス

| デバイス | チップ | 元のシステム | 移植済みシステム | ドキュメント |
| --- | --- | --- | --- | --- |
| iPhone 6 Plus（`n56`） | A8 | iOS 12.5.8 | iOS 13.7、14.8、15.8.8、16.7.16 | [docs/n56](docs/n56/README.md)（中国語） |
| iPhone 6（`n61`） | A8 | iOS 12.5.8 | iOS 13.7、14.8、15.8.8、16.7.16 | [docs/n61](docs/n61/README.md)（中国語） |
| iPhone 6s Plus（`n66`、Samsung 製 A9 のみ） | A9 | iOS 15.8.8 | iOS 16.7.16（実験的；インストール後、元のシステムは起動しなくなる） | [docs/n66](docs/n66/README.md)（中国語） |
| iPad Air 2（`j81`） | A8X | iPadOS 15.8.8 | macOS 12.6；iPadOS 16.7.16、17.7.12（実験的） | [docs/j81](docs/j81/macos12.md)（中国語） |
| iPad Air 2 Wi-Fi + Cellular（`j82`） | A8X | iPadOS 15.8.8 | macOS 12.6（実験的） | [docs/j82](docs/j82/README.md)（中国語） |
| iPad mini 4 Wi-Fi（`j96`）、Cellular（`j97`） | A8 | iPadOS 15.8.8 | macOS 12.6（実験的；`j96` は実機で動作、`j97` は実機未検証） | [docs/j96](docs/j96/README.md)（中国語） |
| iPad Air セルラー版（`j72`） | A7 | iOS 12.5.8 | iPadOS 13.7、14.8、15.8.8、16.7.16、17.7.12 | [docs/j72](docs/j72/README.md)（中国語） |
| iPad Air Wi-Fi（`j71`） | A7 | iOS 12.5.8 | iPadOS 13.7、14.8、15.8.8、16.7.16；17.7.12（実験的） | [docs/j71](docs/j71/README.md)（中国語） |
| iPad mini 2 Wi-Fi（`j85`） | A7 | iOS 12.5.8 | iPadOS 13.7、14.8、15.8.8、16.7.16；macOS 12.6（実験的） | [docs/j85](docs/j85/README.md)（中国語） |
| iPad mini 2 Wi-Fi + Cellular（`j86`） | A7 | iOS 12.5.8 | macOS 12.6（実験的、実機1台でデスクトップの表示と Wi-Fi 経由のインターネット接続を確認） | [docs/j86](docs/j86/README.md)（中国語） |

実験的としていないのは J71、J72、J85 の iPadOS 13.7、14.8、15.8.8、16.7.16 と、J72 の 17.7.12 だけです。それ以外はすべて実験的ターゲットで、`list` 以外の各段階には `--allow-experimental` が必要です。使える機能と使えない機能は各ドキュメントを参照してください。

各システムに必要な IPSW、動作する機能、技術的な結論は各デバイスのドキュメントにあります。

## クイックスタート

### 1. 環境の準備

完全なインストールには iPhoneOS SDK が必要です。macOS では Xcode 付属のものを使い（オフラインのホストビルドだけなら Command Line Tools で足ります）、Linux では `tools/setup.py` がダウンロードします。Python 3.10 以上が必要です。macOS 付属の Python は変更せず、専用の環境を作ることをおすすめします：

```sh
git clone --recursive https://github.com/CelestialSayuki/refract.git
cd refract
tools/bootstrap.sh
source .venv/bin/activate
```

ソースは揃っていて Intel / ARM のツールアーキテクチャだけ直したい場合は `tools/bootstrap.sh --host-only` を使います。`python tools/host/doctor.py --target n56-ios15` でホスト環境を確認できます。sudo を使うときは、システムの Python に戻らないよう `.venv/bin/python` を明示してください。

Linux（Ubuntu / Debian）では、先にシステムパッケージをインストールします：

```sh
sudo apt install p7zip-full libusb-1.0-0-dev libssl-dev xxd usbmuxd libimobiledevice-utils usbutils libattr1-dev libbz2-dev zlib1g-dev clang lld llvm cmake libarchive-tools zstd
```

Linux では `tools/setup.py` が GitHub Releases から iPhoneOS 16.5 SDK をダウンロードします。git の `url.*.insteadOf` は参照しません。回線が遅い場合は `https_proxy` を設定するか、[iPhoneOS16.5.sdk.tar.xz](https://github.com/theos/sdks/releases/download/master-146e41f/iPhoneOS16.5.sdk.tar.xz) を手動でダウンロードし、SHA-256（[tools/host/fetch_ios_sdk.py](tools/host/fetch_ios_sdk.py) を参照）を確認して `tools/bin/` に展開してください。`tools/bin/iPhoneOS16.5.sdk/` がすでにあれば再ダウンロードしません。

`tools/setup.py` は `donors/`（checkra1n のユーザーランド、apfs ツールなど）を生成し、gaster をソースからビルドします。足りない donor と IPSW からの派生入力は `refract.py init` が補います（`all` は自動で先に実行します）。初回ビルドでは iBSS・iBEC の復号のためにデバイスを DFU にしておく必要があります。

checkra1n のダウンロードで `CERTIFICATE_VERIFY_FAILED` が出る場合は、python.org 版 Python にルート証明書が入っていません。スクリプトは自動でシステム証明書か `curl` に切り替えます。Python フォルダの `Install Certificates.command` を実行するか、0.12.4 の DMG を手動でダウンロードして `CHECKRA1N_DMG=/path/checkra1n.dmg python3 tools/setup.py` でオフライン実行することもできます。

### 2. IPSW のダウンロード

デバイスのドキュメントにある IPSW を Apple からダウンロードし、ファイル名を変えずに `ipsw/` に置きます。rootfs が初めて必要になったとき、DMG は `ipsw/cache/` に展開され、以降は再利用されます。

### 3. インストールと起動

デバイスを DFU にし、パーティションを識別してから、システムを新規作成してインストールします：

```sh
.venv/bin/python refract.py slots identify
.venv/bin/python refract.py all --system new:16
# 以降の起動：
.venv/bin/python refract.py boot --system 16
# 脱獄セーフモード（今回の起動では rc.d と脱獄 LaunchDaemons を読み込まない）：
.venv/bin/python refract.py boot --system 16 --safe-mode
# ローカル Web UI：
.venv/bin/python gui.py
```

macOS では `sudo` は一切不要です。Linux でシステムを書き込む段階だけ、コマンドの前に `sudo` を付けてください。

`devices/` にデバイスが 1 台だけならそれが自動で選ばれます。複数ある場合は `--device <デバイス>` で指定します。

```mermaid
flowchart LR
  A["足りなければ iBSS・iBEC を復号"] --> B["ramdisk に入る"] --> C["IM4M を再取得"] --> D["インストール"] --> E["ビルド"] --> F["起動"]
```

> [!IMPORTANT]
> - 初めて起動チェーンを送るとき、Refract は iBEC から NVRAM にランダムなマーカー `refract-id` を書き込みます。復元するとこれが消えるため、次に起動チェーンを送ったときにそのデバイスの以前の記録を `state/<デバイス>/stale/` に移して新しく始めます。`extract-im4m`、スナップショット、インストールをやり直してください。IM4M が変わると起動バンドルは自動で再署名されます。
> - 複数システムのパーティション、起動、donor スナップショットは [docs/volumes.md](docs/volumes.md)（中国語）を参照してください。
> - Web UI は简体中文、English、繁體中文、日本語、Français に対応し、上部バーで切り替えられます。コンソールのログはコマンドラインから来るため中国語のままです。

### ローカルディレクトリ

以下のディレクトリは Git の無視対象です：

| ディレクトリ | 内容 |
| --- | --- |
| `ipsw/` | 自分でダウンロードした IPSW。派生入力はビルドで `ipsw/cache/derived/` に自動生成されます |
| `donors/` | `tools/setup.py` が生成するファームウェア入力 |
| `state/<デバイス>/<ECID>/<マーカー>/` | このデバイスの直近の復元以降の状態：IM4M、システムとパーティションの記録、donor スナップショット、LLB バックアップ |
| `build/` | ビルド結果 |

## 開発に参加する

新しいデバイス、新しいシステム、修正の貢献を歓迎します。まず [CONTRIBUTING.md](CONTRIBUTING.md) をお読みください。コード構成は [docs/patch-layout.md](docs/patch-layout.md)、上流ツールは [tools/UPSTREAM.md](tools/UPSTREAM.md) にあります。

## 作者

**CelestialSayuki（Celestial紗雪）** · [GitHub](https://github.com/CelestialSayuki) · [X](https://x.com/CelestialSayuki) · [Telegram](https://t.me/CelestialSayuki) · [Bilibili](https://space.bilibili.com/514518697) · [Email](mailto:CelestialSayuki@qq.com) · [infodrop.cn](https://infodrop.cn)

## プロジェクトの支援

このプロジェクトが役に立ったら、[ご支援](DONATE.md)いただけると嬉しいです 🥺

正直に言うと、新しいシステムを少しずつ動かすために、このプロジェクトは AI のトークンをこれまでに **3,000 ドル分以上の枠** 使っています……。時間の節約になったなら、コーヒー一杯分でも本当に励みになります 🥺🙏

## Star の推移

<a href="https://star-history.com/#CelestialSayuki/refract&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=CelestialSayuki/refract&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=CelestialSayuki/refract&type=Date" alt="Star History">
  </picture>
</a>

## ライセンス

本プロジェクトは [GPL-3.0](LICENSE) でライセンスされています。`tools/checkra1n-kpf/` は各ファイルの冒頭にあるとおり上流 PongoOS の MIT ライセンスを維持し、submodule はそれぞれの上流のライセンスに従います。リポジトリに Apple のファームウェアは含まれず、IPSW は本ライセンスの対象外です。
