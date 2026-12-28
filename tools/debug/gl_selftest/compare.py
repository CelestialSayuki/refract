#!/usr/bin/env python3
"""用本机（Mac）的软件渲染当参考，核对从 iPad 取回的 GL 自检图片：compare.py <图片目录> [gl_selftest]

iPad 上 macOS 12.6 的软件渲染器自己会画错（三角形中间顶点以上的部分），gl_selftest 在 iPad 上报的"不通过"不能直接算在 GPU 头上。
"""
import os
import re
import subprocess
import sys
import tempfile

W, H, TOLERANCE = 241, 251, 12
HEADER = 4 + 4 + 128 + 1024                              # struct result 里像素之前的部分


def allowances():
    """每个用例允许的差异（%），与 gl_selftest.c 的用例表同一份。"""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "gl_selftest.c"), encoding="utf-8") as f:
        return {name: float(value) for name, value in re.findall(r'^    \{"(\w+)", case_\w+, [^,]+, ([\d.]+), "', f.read(), re.M)}


def reference(tool, name):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "result")
        subprocess.run([tool, "--child", name, "cpu", "3", path], check=False)
        if not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            data = f.read()
    if int.from_bytes(data[4:8], "little") != 1:
        return None
    pixels = data[HEADER:]
    rows = [pixels[y * W * 4:(y + 1) * W * 4] for y in range(H - 1, -1, -1)]       # GL 原点在左下，PPM 在左上
    return b"".join(row[x:x + 3] for row in rows for x in range(0, W * 4, 4))


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return f.read()[-W * H * 3:]


def difference(a, b):
    bad = sum(max(abs(a[i + c] - b[i + c]) for c in range(3)) > TOLERANCE for i in range(0, W * H * 3, 3))
    return 100.0 * bad / (W * H)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    folder = sys.argv[1]
    tool = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else
                           os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../build/gl_selftest"))
    failed, allowed = 0, allowances()
    names = sorted({f.rsplit("-", 1)[0] for f in os.listdir(folder) if f.endswith(("-gpu.ppm", "-cpu.ppm"))})
    for name in names:
        want = reference(tool, name)
        if want is None:
            print(f"{name:22s} 本机画不出参考图，跳过")
            continue
        line, ok = f"{name:22s}", True
        for kind, label in (("gpu", "GPU"), ("cpu", "软件渲染")):
            got = load(os.path.join(folder, f"{name}-{kind}.ppm"))
            value = None if got is None else difference(got, want)
            good = value is not None and value <= allowed.get(name, 1.0)
            line += f" {label} " + ("没有图片    " if value is None else f"{'对' if good else '错'} {value:6.2f}%  ")
            ok &= good or kind != "gpu"
        failed += not ok
        print(line)
    print(f"GPU 画错或没画出来：{failed} / {len(names)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
