"""旧内核是 12 那种合并式的：按当前移植配置把里面的 kext 合成进新内核。纯离线。

    REFRACT_PORT=<配置> python3 -m patches.lib.epitaxy.classes.family_port --input <新内核> --out <输出目录>

没有对应的函数、数据，解不出基类的家族都让构建失败，不留桩。
"""
import argparse
import json
import sys
from pathlib import Path

from patches.lib.epitaxy import relocate, show
from patches.lib.epitaxy.classes import family_spec, infer, prepare
from patches.lib.epitaxy.classes.family_build import FamilyBuilder, verify
from patches.lib.epitaxy.classes.family_spec import superseded
from patches.lib.epitaxy.classes.images import K12, K13, PORT, view


class Later:
    """--input -：底座还在做，路径随后从标准输入来。用到时才读，读不到就是上一步失败了。"""

    path, strip = None, ()

    def __fspath__(self):
        if self.path:
            return self.path
        self.path = sys.stdin.readline().strip()
        if not self.path:
            sys.exit('没有收到底座内核的路径')
        show.base(self.path, self.strip)
        return self.path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=lambda text: Later() if text == '-' else Path(text), required=True)
    parser.add_argument('--stripped', type=Path)                        # 底座剥完、还没扩容的样子，只给画面用
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    with show.stage(args.stripped or (args.input if isinstance(args.input, Path) else None)):
        port(args)


def _aside():
    for kernel, same in ((K12(), PORT.SAME_AS), (K13(), {})):
        view(kernel, same)
    family_spec.prepare()


def port(args):
    relocate.ahead([raw for b in family_spec.members() for _, raw in K12().code(b)])
    digest, (specs, renames, skipped) = prepare.staged(_aside, family_spec.all_specs)
    relocate.settle()
    typing = infer.ahead() if digest else {}
    strip = superseded(specs)                                           # 与合成成员重名的新内核原版（A8 的同类驱动）：剥掉，换成 A7 的
    version, _ = show.label(PORT.K13_PATH)
    for bundle, names in sorted(strip.items()):
        print(f'剥离 {version} 原版 {bundle}（{len(names)} 个同名类）')
    show.plan((bundle for bundle, _ in specs), strip)
    if isinstance(args.input, Later):
        args.input.strip = tuple(strip)
    else:
        show.base(args.input, strip)
    builder = FamilyBuilder(specs, args.out, rename_bundles=renames, input_path=args.input, strip=sorted(strip))
    builder.typing = typing
    if skipped:
        sys.exit('以下家族没能合成：\n  ' + '\n  '.join(f'{k}: {v[:300]}' for k, v in sorted(skipped.items())))
    out = builder.build()
    if digest:
        prepare.finish(builder.typed, digest)
    expected = args.out / 'kernelcache.ported.raw'
    if out != expected:
        out = out.replace(expected)
        builder.out = args.out
    problems = verify(out, builder)
    audit = json.loads((args.out / 'audit.json').read_text())
    audit['skipped'] = skipped
    audit['verify_problems'] = problems
    (args.out / 'audit.json').write_text(json.dumps(audit, indent=2, ensure_ascii=False) + '\n')
    for name, why in skipped.items():
        print(f'跳过 {name}: {why[:200]}')
    if problems:
        print('校验问题：', *problems[:20], sep='\n  ')
        sys.exit(1)
    print(f'A7 kext {len(specs)} 个已合成：{out}')


if __name__ == '__main__':
    main()
