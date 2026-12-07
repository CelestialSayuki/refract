"""Run repository implementations with this build's firmware and output paths."""
import os
from pathlib import Path
import sys

from .context import REPO
from .tools import run
import refract_deps


def run_impl(ctx, script, args=(), inp=None, output_dir=None):
    # 目标的补丁组各有 impl/；同名脚本取后面的组（系统组盖过共享组）
    roots = [Path(REPO) / 'patches' / group / 'impl' for group in ctx.t['patch_groups']]
    root = next(base for base in reversed(roots) if (base / script).is_file())
    ctx.ensure_derived()
    env = os.environ.copy()
    env.update(REFRACT_DONORS=ctx.source_root, REFRACT_DERIVED=ctx.derived_root, REFRACT_WORK=ctx.work)
    env['PYTHONPATH'] = os.pathsep.join([
        REPO, str(refract_deps.PYDEPS),
        *(str(base / sub) for base in roots
          for sub in ('', 'common', 'dt', 'kc/sn2400', 'kc/vibration', 'kc/audio')),
    ])
    if inp is not None:
        env['REFRACT_INPUT'] = str(inp)
    if output_dir is not None:
        env['REFRACT_OUTPUT'] = str(output_dir)
    result = run([sys.executable, str(root / script), *map(str, args)], env=env)
    return result


def transform(ctx, script, inp, name, directory_args=False, extra=()):
    output_dir = ctx.wk(name)
    if directory_args:
        out = str(Path(output_dir) / ('kernelcache.' + name + '.raw'))
        args = ['--input', inp, '--out', output_dir, *extra]
    else:
        out = ctx.wk('kc.' + name + '.raw')
        args = [inp, out, *extra]
    run_impl(ctx, script, args, inp=inp, output_dir=output_dir)
    if not Path(out).is_file():
        raise FileNotFoundError(out)
    return out
