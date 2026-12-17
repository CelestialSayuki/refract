"""从原机 IPSW 按 BuildManifest（本机 DeviceClass）取启动组件。"""
import os
import plistlib
import shutil
import zipfile


def member(ctx, component):
    with zipfile.ZipFile(ctx.ipsw_input(ctx.native)) as archive:
        manifest = plistlib.loads(archive.read("BuildManifest.plist"))
    model = ctx.t["device"]["model"]
    identity = next(i for i in manifest["BuildIdentities"] if i["Info"].get("DeviceClass") == model)
    return identity["Manifest"][component]["Info"]["Path"]


def extract(ctx, component, dest):
    if not os.path.exists(dest):
        with zipfile.ZipFile(ctx.ipsw_input(ctx.native)) as archive, \
                archive.open(member(ctx, component)) as source, open(dest, "wb") as out:
            shutil.copyfileobj(source, out, 8 << 20)
    return dest
