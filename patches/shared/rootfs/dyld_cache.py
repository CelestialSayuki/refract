"""共享缓存的改动：各步骤用 cache_edits 给出，在这里合成一份写进去（几个步骤会改到同一页，页哈希要一起算）。"""
from core.patch import Patch, select
from patches.lib.userland.dsc_derive.toolchain import setup
from patches.lib.userland.dyld_cache import CACHE, apply_edits, plan_userland


def plan(ctx):
    if not hasattr(ctx, "_dyld_cache_plan"):
        setup()
        from patches.lib.userland.dsc_derive.cache import CacheIndex
        with CacheIndex(f"{ctx.mount_rootfs('j96')}/{CACHE}") as cache:
            edits = [edit for step in select(ctx.t)["rootfs"] for edit in step.cache_edits(ctx, cache)]
        with CacheIndex(f"{ctx.mount_userland()}/{CACHE}") as cache:
            located = [edit for step in select(ctx.t)["rootfs"] for edit in step.located_edits(ctx, cache)]
        ctx._dyld_cache_plan = plan_userland(ctx, edits, owner=DyldCache.id, located=located)
    return ctx._dyld_cache_plan


class DyldCache(Patch):
    id = "rootfs.dyld_cache"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14", "ios15")
    requires = ("rootfs.base_stream",)
    resumable = False            # 别的步骤改了内容也要重写；已经写好的位置只核对，很快
    note = "写入各步骤对共享缓存的改动"

    def signing_inputs(self, ctx):
        return {"entries": [(bytes.fromhex(entry["cdhash"]), entry["hash_type"]) for entry in plan(ctx)["trustcache_entries"]]}

    def apply(self, ctx, art=None):
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        apply_edits(ctx.ssh, "/mnt6", plan(ctx))
        ctx.ssh.sync()
