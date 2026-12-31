"""iPadOS 18.7.13。只供 prepare 读取，不登记到能安装的 PORTS。

iPad7,11 与 iPad7,12 使用同一包。只登记本地文件，未核对 CDN 的长度。
https://ipsw.me/download/iPad7,11/22H401
https://ipsw.me/download/iPad7,12/22H401
"""
SYSTEM = {
    "version": "ios18", "os_version": "18.7.13", "build": "22H401",
    "ipsw": "iPad_10.2_18.7.13_22H401_Restore.ipsw",
    "sha256": "51729aa3cec2225263e78fdba88c7ab6530e85d91478beb48b34731aa2f557b9",
    "prepare_only": True,
}
