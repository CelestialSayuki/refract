"""ARTStorage 等 SEP 加载不超时（J85 单卷安装时实测会超过 15 秒）。"""
from patches.shared.kc import art_wait


class ArtWait(art_wait.ArtWait):
    id = "kc.art_wait"
    feature = "macos"
    site = 0xfffffff006325e10          # J96 15.8.8 的地址
