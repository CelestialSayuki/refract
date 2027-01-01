"""iPad Apps.app：把没有加密的 iPad 应用（.ipa、.deb）装进“应用程序”，源码在 rootfs/ipad_installer。

内核是 iPadOS 的，iPad 应用的代码能直接跑；LaunchServices 不肯打开 iOS 平台的应用，所以转成 Mac Catalyst（同一套 UIKit）再签名，
做法见 convert.m 文件头。加密的应用（App Store 下载的）不解密，提示装不了。原生 AppKit，关窗即退出，不常驻。
"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("ipad_installer")
APP = "System/Applications/iPad Apps.app"
APP_ID = "com.refract.ipadapps"
TYPES = [("com.refract.ipa", "iPad App", ["ipa", "tipa"]), ("com.refract.deb", "Debian Package", ["deb"])]


def languages():
    return ["en", *sorted(p.stem for p in (SRC / "strings").glob("*.strings"))]


def info():
    return dict(
        CFBundleIdentifier=APP_ID, CFBundleName="iPad Apps", CFBundleExecutable="iPadApps", CFBundlePackageType="APPL",
        CFBundleShortVersionString="1.0", CFBundleVersion="1", CFBundleInfoDictionaryVersion="6.0", CFBundleDevelopmentRegion="en",
        CFBundleLocalizations=languages(), LSMinimumSystemVersion="12.0", NSHighResolutionCapable=True, NSPrincipalClass="NSApplication",
        LSApplicationCategoryType="public.app-category.utilities",
        CFBundleDocumentTypes=[dict(CFBundleTypeName=name, CFBundleTypeRole="Viewer", LSHandlerRank="Default", LSItemContentTypes=[uti])
                               for uti, name, _ in TYPES],
        UTImportedTypeDeclarations=[dict(UTTypeIdentifier=uti, UTTypeDescription=name, UTTypeConformsTo=["public.data", "public.archive"],
                                         UTTypeTagSpecification={"public.filename-extension": extensions}) for uti, name, extensions in TYPES])


@layer.overlay("macos-ipad-apps")
def build(ctx, root):
    contents = root / APP / "Contents"
    resources = contents / "Resources"
    resources.mkdir(parents=True)
    layer.compile([SRC / "main.m", SRC / "convert.m"], contents / "MacOS/iPadApps", "-Os", "-fobjc-arc", "-Wall", "-Wno-deprecated-declarations",
                  frameworks=("Cocoa", "CoreServices", "ImageIO", "UniformTypeIdentifiers"))
    (contents / "Info.plist").write_bytes(plistlib.dumps(info()))
    for lang in languages():
        (resources / f"{lang}.lproj").mkdir()
        source = SRC / f"strings/{lang}.strings"        # 英文没有表：键本身就是文字
        (resources / f"{lang}.lproj/Localizable.strings").write_text(source.read_text() if source.exists() else "")
    return [ios_binary.sign(root / APP, identifier=APP_ID)]


class IpadApps(layer.Layer):
    id = "rootfs.ipad_apps"
    note = "iPad Apps.app：把没有加密的 iPad 应用（.ipa、.deb）转成 Mac Catalyst 装进“应用程序”，按需运行"

    build = staticmethod(build)
