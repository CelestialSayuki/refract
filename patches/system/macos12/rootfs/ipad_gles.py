"""iPad 应用（Mac Catalyst）的 OpenGL ES 走 GPU。

/System/iOSSupport 的 libGFXShared 按加速器的 IOGLESBundleName 加载 /System/Library/Extensions/<名>.bundle。iOS 的 AGX 驱动声明的是
AGXGLDriver（iPadOS 的 GLES 驱动），macOS 没有它，EAGLContext 一律建不出来。macOS 自己给 Catalyst 用的是 AppleMetalGLRenderer
（OpenGL ES 跑在 Metal 上），在共享缓存里。这里在 iOSSupport 放一个叫 AGXGLDriver 的空动态库，把 AppleMetalGLRenderer 的符号
原样转出（LC_REEXPORT_DYLIB），不改缓存。dyld 给 Catalyst 程序找 /System/Library 下的库时会先看 /System/iOSSupport。

桌面 OpenGL 是另一份 libGFXShared，读 IOGLBundleName，见 gl_renderer.py。
"""
import subprocess
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

NAME = "AGXGLDriver"
PATH = f"System/iOSSupport/System/Library/Extensions/{NAME}.bundle/Contents/MacOS/{NAME}"
TBD = Path(__file__).with_name("ipad_gles.tbd")


@layer.overlay("macos-ipad-gles", TBD)
def build(ctx, root):
    out = root / PATH
    out.parent.mkdir(parents=True)
    empty = out.with_name("empty.c")
    empty.write_text("int refract_gles_relay;\n")
    subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-ios14.0-macabi", "-isysroot", layer.sdk(), "-dynamiclib",
                    str(empty), f"-Wl,-reexport_library,{TBD}", "-install_name", f"/{PATH}", "-o", str(out)], check=True)
    empty.unlink()
    out.chmod(0o755)
    return [ios_binary.sign(out, identifier="com.refract.gles-relay")]


class IpadGles(layer.Layer):
    id = "rootfs.ipad_gles"
    note = "iPad 应用的 OpenGL ES 走 GPU：AGXGLDriver 转到 macOS 的 AppleMetalGLRenderer"

    build = staticmethod(build)
