#!/usr/bin/env python3
"""Read-only Mac/Python/tool audit, usable even with the system Python 3.9."""
import argparse
import json
from pathlib import Path
import platform
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import refract_deps
from core.context import load_target
from core.host import MIN_PYTHON, host_arch, macho_arches, tool_issue, architecture_issue


def probe(command, env=None):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30, env=env)
        return result.returncode, (result.stdout + result.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def audit(target):
    checks = []

    def add(name, status, detail, **extra):
        checks.append(dict(name=name, status=status, detail=detail, **extra))

    linux = platform.system() == "Linux"
    add("host", "ok" if platform.system() in ("Darwin", "Linux") else "error",
        f"{platform.system()} {platform.release()} / {host_arch()}")
    add("python", "ok" if sys.version_info >= MIN_PYTHON else "error",
        f"{platform.python_version()} / {sys.executable} (requires 3.10+)")
    if linux:
        if target.get("name", "").endswith("-ios16"):
            code, output = probe([str(REPO / "tools/xcrun"), "--sdk", "iphoneos", "--show-sdk-path"])
            add("iphoneos-sdk", "error" if code else "ok", output)
        else:
            add("iphoneos-sdk", "ok", "Linux 构建不需要 Apple SDK")
    else:
        for sdk in ("macosx", "iphoneos"):
            code, output = probe(["xcrun", "--sdk", sdk, "--show-sdk-path"])
            add(sdk + "-sdk", ("warn" if sdk == "iphoneos" else "error") if code else "ok", output)

    tools = dict(target["tools"])
    # setup.py installs both helpers on each platform: repack is in the target
    # tool list, while parse is needed by the offline IPSW input extractor.
    tools["devicetree-parse"] = "tools/devicetree-parse/devicetree-parse"
    tools["kpf-test"] = ("tools/checkra1n-kpf/checkra1n/kpf-test/kpf-test.linux" if linux
                         else "tools/checkra1n-kpf/checkra1n/kpf-test/kpf-test.macos")
    for key, candidates in tools.items():
        candidates = candidates if isinstance(candidates, (list, tuple)) else [candidates]
        problems = []
        for candidate in candidates:
            path = REPO / candidate
            issue = tool_issue(path)
            if key == "kpf-test":
                issue = issue or architecture_issue(path)
            if issue is None:
                add(key, "ok", "/".join(macho_arches(path)) or "script", path=str(path))
                break
            problems.append(f"{candidate}: {issue}")
        else:
            add(key, "error", "; ".join(problems))

    imports = ("capstone", "progressbar", "typing_extensions")
    script = ("import importlib; "
              f"modules = [importlib.import_module(n) for n in {imports!r}]; "
              "import capstone; "
              "md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN); "
              "assert next(md.disasm(bytes.fromhex('1f2003d5'), 0)).mnemonic == 'nop'; "
              "print('\\n'.join(m.__name__ + ': ' + str(m.__file__) for m in modules))")
    pydeps = refract_deps.PYDEPS
    env = refract_deps.probe_env()
    code, output = probe([sys.executable, "-c", script], env=env)
    add("python-imports", "error" if code else "ok", output)
    marker = refract_deps.read_marker()
    if marker is None:
        add("pydeps-host", "warn" if pydeps.is_dir() else "error",
            "依赖目录没有宿主标记；请运行 tools/setup.py 为当前 OS/Python 重装")
    elif marker != refract_deps.signature():
        add("pydeps-host", "warn",
            f"依赖标记 {marker.get('system')}/{marker.get('machine')}/py{marker.get('python')} "
            f"与当前 {refract_deps.signature()} 不符；请运行 tools/setup.py")
    else:
        add("pydeps-host", "ok", f"{pydeps} 对应当前宿主")
    if pydeps.is_dir():
        code, output = probe([sys.executable, "-S", "-c", script], env=env)
        add("legacy-pydeps", "error" if code else "ok", output)
        library = pydeps / "capstone" / "lib" / refract_deps.native_library()
        if not library.is_file():
            add("capstone-native", "error",
                f"缺少 {library.name}（{platform.system()} 需要此库）；运行 tools/setup.py 重装依赖")
        else:
            issue = architecture_issue(library)
            add("capstone-native", "error" if issue else "ok",
                issue or "/".join(macho_arches(library)) or library.name, path=str(library))
    else:
        add("legacy-pydeps", "error", "tools/bin/pydeps 不存在；运行 tools/setup.py 安装当前宿主依赖")
    return dict(target=target["name"], checks=checks,
                ok=not any(item["status"] == "error" for item in checks))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default="n56-ios15")
    parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    args = parser.parse_args(argv)
    report = audit(load_target(args.target))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        for item in report["checks"]:
            print(f"[{item['status'].upper()}] {item['name']}: {item['detail']}")
        print("\n环境可用" if report["ok"] else "\n修复入口：tools/bootstrap.sh --host-only")
        if platform.system() == "Linux":
            print("Linux 使用 apfs-fuse / ldid，不需要 Xcode；iOS 16 另需 tools/fetch_ios_sdk.sh 取 iPhoneOS SDK，"
                  "安装前先跑 tools/linux_ios16_check.py --firmware。")
        else:
            print("iPhoneOS SDK 仅设备端辅助程序需要；宿主构建不需要完整 Xcode。")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
