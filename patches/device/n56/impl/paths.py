"""Local firmware inputs and per-build outputs shared by implementation scripts."""
import os
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
DONORS = Path(os.environ.get('REFRACT_DONORS', ROOT / 'donors'))
DERIVED = Path(os.environ.get('REFRACT_DERIVED', ROOT / 'ipsw/cache/derived'))
WORK = Path(os.environ.get('REFRACT_WORK', ROOT / 'build'))
INPUT = Path(os.environ['REFRACT_INPUT']) if 'REFRACT_INPUT' in os.environ else WORK / 'kc.mt.raw'
OUTPUT = Path(os.environ.get('REFRACT_OUTPUT', WORK))
N56 = DERIVED / 'extracted/n56ap_ios12/kernelcache.release.iphone7.decompressed'
N66 = DERIVED / 'extracted/n66ap_ios13/kernelcache.release.n66.decompressed'
