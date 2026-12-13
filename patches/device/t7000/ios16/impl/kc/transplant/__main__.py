"""Generic kext transplant analysis (donor KC -> tvOS 16.6 J42d KC). Offline only.

    python3 -m patches.device.t7000.ios16.impl.kc.transplant --donor KC --bundle ID [--target KC]
"""
import argparse
import json
from pathlib import Path

from .core import KC, analyze, capacity

REPO = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
TARGET = REPO / "ipsw/cache/derived/ios16-20M73/j42d/kernel.raw"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--donor", type=Path)
    p.add_argument("--bundle")
    p.add_argument("--target", type=Path, default=TARGET)
    p.add_argument("--cache", type=Path, default=Path("/tmp/transplant-cache"))
    p.add_argument("--json", type=Path)
    p.add_argument("--capacity", action="store_true")
    p.add_argument("--verbose", "-v", action="store_true")
    a = p.parse_args()
    if a.capacity:
        for name, row in capacity(KC(a.target, a.cache)).items():
            print(name, row)
    if not a.donor:
        return
    report = analyze(a.donor, a.target, a.bundle, a.cache)
    print(a.bundle, "stats", report["stats"])
    print("external targets:", report["summary"])
    for r in report["rows"]:
        if a.verbose or r["method"] in ("none", "ambiguous"):
            print("  %#x %-12s %-28s %s %s" % (
                r["address"], r["method"], r.get("owner", "?"), r.get("name") or r["donor_names"][:1],
                r.get("note") or ""))
    if a.json:
        a.json.write_text(json.dumps(report, indent=1, default=hex))


if __name__ == "__main__":
    main()
