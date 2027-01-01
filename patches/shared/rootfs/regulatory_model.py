"""iPhone 的认证图按型号分几张，图上印着型号。移植过来的系统认不出型号时用 A，所以把本机型号那张换到 A 上。
型号在 ramdisk 上用原生 MobileGestalt 读（regulatory_model.c）。"""
from pathlib import Path

from core import log
from core.iosbuild import build_macho
from core.tools import run
from patches.lib.model import device_model, hw
from patches.shared.rootfs.model_files import IMAGES


def reader(ctx):
    output = Path(ctx.wk("regulatory-model/reader"))
    build_macho(Path(__file__).with_suffix(".c"), output, optimize="-Os", frameworks=("CoreFoundation",))
    run(["codesign", "-s", "-", "-f", "--digest-algorithm=sha256", str(output)])
    return str(output)


def select(ctx, mount):
    """按本机型号换图，返回 (型号, 用的哪张)。读不到或没登记就保留 A，不为一张图中断安装。"""
    session, name, images = ctx.ssh, device_model(ctx), hw(ctx)["regulatory"]
    helper = mount + "/.refract-regulatory-model"
    session.deploy_path(reader(ctx), helper, uid=0, gid=0)
    session.sh(f'chmod 755 "{helper}"')
    model = session.sh(f'"{helper}"; rm -f "{helper}"', check=False).decode().strip()
    variant = images["variants"].get(model)
    if variant is None:
        log.warn(f"{name} 的型号 {model or '（读不到）'} 没登记，认证图保留默认的 A")
    elif variant != "A":
        prefix = f"{mount}/{IMAGES}/RegulatoryInfo-{name}AP-"
        for suffix in images["suffixes"]:
            session.sh(f'cp -p "{prefix}{variant}{suffix}" "{prefix}A{suffix}"')
    return model, variant or "A"
