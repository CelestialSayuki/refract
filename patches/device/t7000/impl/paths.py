"""Local firmware inputs and per-build outputs shared by implementation scripts."""
import os
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
DONORS = Path(os.environ.get('REFRACT_DONORS', ROOT / 'donors'))
DERIVED = Path(os.environ.get('REFRACT_DERIVED', ROOT / 'ipsw/cache/derived'))
WORK = Path(os.environ.get('REFRACT_WORK', ROOT / 'build'))
INPUT = Path(os.environ['REFRACT_INPUT']) if 'REFRACT_INPUT' in os.environ else WORK / 'kc.mt.raw'
OUTPUT = Path(os.environ.get('REFRACT_OUTPUT', WORK))
# 原机板名（n56 / n61）：由 core.impl.run_impl 按目标的原机设置，脚本里的 NATIVE_KERNEL 常量就是该板的原机内核
NATIVE_BOARD = os.environ.get('REFRACT_NATIVE_BOARD', 'n56')
NATIVE_KERNEL = DERIVED / f'extracted/{NATIVE_BOARD}ap_ios12/kernelcache.release.iphone7.decompressed'
N66 = DERIVED / 'extracted/n66ap_ios13/kernelcache.release.n66.decompressed'
