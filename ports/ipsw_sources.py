"""devices/、ports/ 用到的 IPSW 的官方下载地址、sha256 和大小（字节），按文件名查，所有设备共用。

出处（2026-12-24 核对）：
  - 地址：全部在 Apple 的 CDN（updates.cdn-apple.com）上，由 ipsw.me 的索引查到；
  - sha256 与大小：对上面的地址发 HEAD 请求，取 Apple 回应里的 x-amz-meta-digest-sha256 和 Content-Length，
    其中 iOS、tvOS 的和 ipsw.me 登记的一致；
  - 13.7 的三个文件 Apple 没有回 sha256，用的是 ipsw.me 登记的值，只有大小和 Apple 的一致。
核对命令：curl -sI <地址> | grep -iE 'digest-sha256|content-length'
"""

_BASE = "https://updates.cdn-apple.com/"

_FILES = (
    ("2026WinterFCS/fullrestores/047-28560/F34191C2-8CF5-4B8F-BCFB-2BDEEC68D668/iPhone_5.5_12.5.8_16H88_Restore.ipsw",
     "2fffa7ea14ff3ebbac6db8e3589a31f387a45b9ef2f2387767a529f62c122b74", 3185161646),
    ("2026WinterFCS/fullrestores/047-28352/B80B4A86-C206-4C4F-8D35-65579694AEE9/iPhone_4.7_12.5.8_16H88_Restore.ipsw",
     "2f6f749bbfa9555cd0fa878258f34696863ebd661e0ecbf773cb37df1ac0862c", 3032495130),
    ("2021FallFCS/fullrestores/071-98082/ACD0236B-A5B2-4BA2-B3A3-C7039AAD5B7B/iPhone_5.5_14.8_18H17_Restore.ipsw",
     "34b2943496c5644e8693cbe997e195c17a8d22e3bcb4fe8e6e1fb76431dbcf95", 4953903327),
    ("2021FallFCS/fullrestores/071-97932/2C2C8127-289D-44D6-93D6-2BA03D0D6E0D/iPhone_4.7_14.8_18H17_Restore.ipsw",
     "64c16cfecb80802b55c1962cd609accfcd85437e3843b87851ac53a0d2ea9ef1", 4741257792),
    ("2021FallFCS/fullrestores/071-97866/760EE24E-7B8E-4380-93BE-26628B1A7290/iPad_64bit_TouchID_14.8_18H17_Restore.ipsw",
     "bda505ec28fd659f7069ee0edcea2aa03276a2b7ad06ae447812abb0c676e168", 4569797879),
    ("2025FallFCS/fullrestores/122-77536/9EE30DC1-EC4B-47CE-A002-24CD6B18947D/iPhone_5.5_15.8.8_19H422_Restore.ipsw",
     "bfa590392f10d4b4c7600921f8c3158e861bd2680d9e188351f478b54406332b", 5427724348),
    ("2024WinterFCS/fullrestores/052-42383/71F733E8-BF13-40AE-B19C-5F49F4389B97/iPhone_4.7_15.8.2_19H384_Restore.ipsw",
     "f0c4643c6ee1dec91302369a12a9bdbc4e23654a0cfef949e5d0ed35c114446f", 5268389665),
    ("2025FallFCS/fullrestores/122-77510/5D4563BF-445C-4D8D-AF56-0BAC336265F3/iPhone_4.7_15.8.8_19H422_Restore.ipsw",
     "906751cb5d10ebe666b3873496e5bd1c3ede0cabd26f3a4e10812602855a6ffd", 5270350276),
    ("2025FallFCS/fullrestores/122-77369/9704B32E-FACF-4595-93E4-E35EDD25E793/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw",
     "4de5c8c453328205b1e741faae218ee0f7848993334ff77f690c5a64a765a623", 5046203202),
    ("2023SummerFCS/fullrestores/042-18272/3CE91CB7-2332-42B7-AEF8-37478A767E90/AppleTV5,3_16.6_20M73_Restore.ipsw",
     "dc1bac6533e61f92cf98a2b29507088d385d823e9764ab0bffc7a02b08b6cdc4", 3887550686),
    ("2025FallFCS/fullrestores/122-76738/B6C604B4-548E-401F-BBFF-916E3FFDF235/iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw",
     "b3882291a92ecf8763239a026813b3bafae66b7e317dee67011d90c202ccafef", 6158048697),
    ("2025FallFCS/fullrestores/122-77002/0281BFC6-38ED-485A-A8BE-8871861174B1/iPhone_4.7_P3_16.7.16_20H392_Restore.ipsw",
     "601cb23e740dacf8b61271fe02ffd5b3c146b518abb5a6e6b286e5f0475fe43b", 6035280776),
    ("2022FallFCS/fullrestores/012-40537/0EC7C669-13E9-49FB-BD64-9EECC1D174B2/UniversalMac_12.6_21G115_Restore.ipsw",
     "5113f8d3c77fd725ea6357ced5764bc57183d2d388492c58c46ff2729d0658e5", 14081739387),
    # 以下四个 2026-12-25 补登，同样和本地文件核对过
    ("2026WinterFCS/fullrestores/047-28446/9ED122D9-755C-403E-B95E-7C36998B9838/iPad_64bit_12.5.8_16H88_Restore.ipsw",
     "8d0c6a232e720246d8b699bfe2240833560221e8a4bf10fcb707b73be412b5f3", 2963007018),
    ("2024SummerFCS/fullrestores/062-52542/B6A7E948-76E4-4BD2-8A8C-77C80DADAB3C/AppleTV5,3_17.6.1_21M80_Restore.ipsw",
     "70bbedb79fe5c61a4beacf6346131f4979944bf097143cb786246df847b3066d", 4424225091),
    ("2025FallFCS/fullrestores/122-76992/9EE008D2-2E68-4D3D-8FAB-DB1DFA658F99/iPad_64bit_TouchID_ASTC_16.7.16_20H392_Restore.ipsw",
     "bf9b558a13c77f0a9ff27198b5b2af5b9a39aed92149458bb1b712ccefd4593c", 5586732779),
    ("2025SpringFCS/fullrestores/142-81490/56AE3A7E-FF33-449E-A895-28A179483909/iPad_64bit_TouchID_ASTC_17.7.12_21H472_Restore.ipsw",
     "9fe2adcca605cebca352a469e6a29027329caa8a77f3c47064df5f6f6e333534", 6850502398),
    ("2021FallFCS/fullrestores/071-97388/C361BF5E-0E01-47E5-8D30-5990BC3C9E29/UniversalMac_11.6_20G165_Restore.ipsw",
     "9bc6b9e0d42bb892ee139a8d88fc5e8ce2931d57743d8e3ed1ce45aa5da8add6", 13957005940),
    # 以下三个的 sha256 只有 ipsw.me 登记的值
    ("2020SummerFCS/fullrestores/001-42162/0ACFD374-5041-458F-843F-1D07FEA9170D/iPhone_5.5_13.7_17H35_Restore.ipsw",
     "6e01a87a88559ca4858e36b63befb677d4d6a7286ce6133bfd6a112deee16016", 3978714893),
    ("2020SummerFCS/fullrestores/001-42024/73041E63-F21C-4688-8BF2-3F8FD1C4A34E/iPhone_4.7_13.7_17H35_Restore.ipsw",
     "fda7542da3ad72e843bdb67835c10a3d6fcec7449d355b24c608b58367f4287e", 3793569556),
    ("2020SummerFCS/fullrestores/001-42206/3E6BC243-4DF0-49DB-95C8-2ECAD2174796/iPad_64bit_TouchID_13.7_17H35_Restore.ipsw",
     "a99f42f2c99b599b3b9357b2d45813dfe909604a78d6fc66c3d8b5f478f4f9d1", 3694602857),
)

SOURCES = {path.rsplit("/", 1)[1]: {"url": _BASE + path, "sha256": sha256, "size": size}
           for path, sha256, size in _FILES}

# 机型 → 所在 IPSW 的文件名前缀（mac 的各机型共用一份，随便取一台 M1 的）
FAMILY = {"n56": "iPhone_5.5", "n66": "iPhone_5.5", "n61": "iPhone_4.7", "n71": "iPhone_4.7", "d21": "iPhone_5.5_P3",
          **dict.fromkeys(("j71", "j72", "j85", "j86"), "iPad_64bit"),
          **dict.fromkeys(("j81", "j82", "j96", "j97"), "iPad_64bit_TouchID"),
          **dict.fromkeys(("j71s", "j71b"), "iPad_64bit_TouchID_ASTC"), "j42d": "AppleTV5,3", "j274": "UniversalMac"}


def ipsw_for(board, build):
    """某机型某版本的 IPSW 文件名。"""
    return next(name for name in SOURCES if name.rsplit("_", 3)[0] == FAMILY[board] and name.rsplit("_", 3)[2] == build)
