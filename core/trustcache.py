"""TrustCache：从 donor IPSW 提取 + 往 launchd 签名缓存加 daemon 后扩展 TC。

两件事（都是「可选提取 trustcache」的落点）：
  2. build_launchd_cache(): iOS13 launchd 只运行签名缓存 mrm.plist 里列出的 daemon，
     launchd_cache_loader 校验其分离签名并要求 cdhash 在 trust cache 中。
     往 mrm.plist 加 daemon → 重新 ad-hoc 签名 → 把新 cdhash 插进静态 TC（v1，22字节/条，按 cdhash 排序）。

移植自 boot_ios13.sh 的 IPSW 提取逻辑 + launchd_cache.py。
"""
import importlib
import os
import plistlib
import re
import struct
import subprocess

from . import img4, log


class TrustCache:
    def __init__(self, ctx):
        self.ctx = ctx

    def build_launchd_cache(self, daemon_dir, out_dir=None):
        """加 daemon 到 mrm.plist 并产出 {mrm.plist, mrm.plist.sig, trustcache.raw}。

        需要 donors['launchd_orig']（证据源里的 mrm.plist.orig）与 donors['trustcache']（原始静态 TC）。
        """
        out_dir = out_dir or self.ctx.wk("launchd_cache")
        os.makedirs(out_dir, exist_ok=True)
        orig_plist = self.ctx.donor("launchd_orig")

        plist = os.path.join(out_dir, "mrm.plist")
        raw = os.path.join(out_dir, "trustcache.raw")

        # 1. 构建缓存
        cache = plistlib.load(open(orig_plist, "rb"))
        daemons = cache["LaunchDaemons"]
        for name in sorted(os.listdir(daemon_dir)):
            if not name.endswith(".plist"):
                continue
            key = "/System/Library/LaunchDaemons/" + name
            daemons[key] = plistlib.load(open(os.path.join(daemon_dir, name), "rb"))
            log.log(f"  + {key}")
        with open(plist, "wb") as f:
            plistlib.dump(cache, f, fmt=plistlib.FMT_BINARY)

        # 2. ad-hoc 分离签名（sha1+sha256，和原版一致）
        from patches.lib.userland import macho_patch
        sig = macho_patch.sign_detached(plist)
        cdhash = self._cdhash(plist, sig)
        log.log(f"  新缓存 cdhash(sha256): {cdhash.hex()}")

        # 3. 插入静态 TC
        with open(self.ctx.donor("trustcache"), "rb") as stream:
            merged = self.merge(img4.extract(stream.read()), {cdhash: self.HASH_SHA256})
        with open(raw, "wb") as stream:
            stream.write(merged)
        log.log(f"  TrustCache: {(len(merged) - 24) // 22} 条")
        return {"plist": plist, "sig": sig, "raw": raw}

    @staticmethod
    def _entries(data):
        version, = struct.unpack_from("<I", data, 0)
        count, = struct.unpack_from("<I", data, 20)
        if version != 1 or len(data) != 24 + count * 22:
            log.die("TrustCache v1 布局错误")
        return data[:20], {data[24 + i * 22:44 + i * 22]: data[24 + i * 22:46 + i * 22]
                           for i in range(count)}

    @staticmethod
    def merge(stock, hashes):
        """原版 TrustCache（v1）加上 {cdhash: 哈希类型}，按 cdhash 排序；已有的条目改成给定类型。"""
        header, entries = TrustCache._entries(stock)
        entries.update((digest, digest + bytes([kind, 0])) for digest, kind in hashes.items())
        return header + struct.pack("<I", len(entries)) + b"".join(entries[key] for key in sorted(entries))

    @staticmethod
    def keep(new, old):
        """new 加上 old 里有、new 里没有的条目，返回 (合并结果, 加了几条)。两份版本要相同（v1 每条 22 字节，v2 24 字节）。"""
        tables = []
        for data in (new, old):
            version, count = struct.unpack_from("<I", data, 0)[0], struct.unpack_from("<I", data, 20)[0]
            size = {1: 22, 2: 24}.get(version)
            if size is None or len(data) != 24 + count * size or version != new[0]:
                log.die("TrustCache 布局错误")
            tables.append({data[i:i + 20]: data[i:i + size] for i in range(24, len(data), size)})
        entries = {**tables[1], **tables[0]}
        return (new[:20] + struct.pack("<I", len(entries)) + b"".join(entries[key] for key in sorted(entries)),
                len(entries) - len(tables[0]))

    @staticmethod
    def _cdhash(path, detached=None):
        command = ["codesign", "-d", "-vvvv"]
        if detached:
            command += ["--detached", detached]
        command.append(path)
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode:
            log.die(f"无法读取 cdhash: {path}\n{result.stderr}")
        match = re.search(r"CandidateCDHash sha256=([0-9a-f]{40})", result.stderr)
        if match is None:
            log.die(f"codesign 未输出 sha256 cdhash: {path}")
        return bytes.fromhex(match.group(1))

    HASH_SHA1 = 1
    HASH_SHA256 = 2

    @staticmethod
    def _cdhash_any(path):
        """(cdhash, 哈希类型)：优先 sha256；只有 sha1 CodeDirectory 的第三方二进制
        （Cydia 底包里的旧工具）取 sha1 cdhash，TrustCache 条目的类型字节写 1。"""
        result = subprocess.run(["codesign", "-d", "-vvvv", path], capture_output=True, text=True)
        if result.returncode:
            log.die(f"无法读取 cdhash: {path}\n{result.stderr}")
        for name, kind in (("sha256", TrustCache.HASH_SHA256), ("sha1", TrustCache.HASH_SHA1)):
            match = re.search(rf"CandidateCDHash {name}=([0-9a-f]{{40}})", result.stderr)
            if match:
                return bytes.fromhex(match.group(1)), kind
        log.die(f"codesign 未输出 cdhash: {path}")

    def build_full(self):
        builder = importlib.import_module(self.ctx.t["trustcache_builder"])
        return builder.build(self.ctx)
