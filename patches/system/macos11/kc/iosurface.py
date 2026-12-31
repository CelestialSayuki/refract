"""服务名、类名按 macOS 改，见 system/macos12/kc/iosurface.py。"""
from patches.system.macos12.kc import iosurface


class Iosurface(iosurface.Iosurface):
    id = "kc.iosurface"
