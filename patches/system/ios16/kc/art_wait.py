"""ARTStorage 等 SEP 加载不超时（N56 实测会超过 15 秒）。"""
from patches.shared.kc import art_wait


class ArtWait(art_wait.ArtWait):
    id = "kc.art_wait"
    site = 0xfffffff006665234
