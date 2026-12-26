import plistlib

from patches.lib.userland import macho_patch


def sign(cache, plist_path):
    """写出缓存并生成分离签名。"""
    with open(plist_path, "wb") as stream:
        plistlib.dump(cache, stream, fmt=plistlib.FMT_BINARY)
    return {"plist": plist_path, "sig": macho_patch.sign_detached(plist_path)}
