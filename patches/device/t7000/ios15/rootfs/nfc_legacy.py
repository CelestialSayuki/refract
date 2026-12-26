"""N56 NFC：19H422 加载协议栈第 9 步遇到不支持的 field-coalescing 属性后继续。

PN548_API.dylib 的 _NFDriverSetFieldCoalescingInterval：CORE_SET_CONFIG 被旧固件拒绝时，
12 和 14 都只记日志继续，19H422 改成返回 1，load-stack 在第 9 步中止（换 N66 镜像也一样）。
把失败分支的 mov w20,#1 改成 mov w20,#0：日志照记，返回成功。
"""
from pathlib import Path
import json

from core.patch import Patch
from patches.lib.userland.dyld_cache import plan_userland, apply_edits

PATCH_ID = "rootfs.nfc_legacy"
EDITS = ((0x1D808B18C, bytes.fromhex("34008052"), bytes.fromhex("14008052")),)


def plan(ctx):
    backend = plan_userland(ctx, EDITS, owner=PATCH_ID)
    return backend, {"patch_id": PATCH_ID, "edits": [hex(EDITS[0][0])]}


class NfcLegacy(Patch):
    id = PATCH_ID
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    checkpoint_version = "step9-tolerance-v1"
    note = "N56 NFC 旧固件：19H422 Step 9 field-coalescing 拒绝后继续加载"

    def prepare(self, ctx):
        cached = getattr(ctx, "_ios15_nfc_legacy_report", None)
        if cached is not None:
            return cached
        backend, report = plan(ctx)
        manifest = Path(ctx.wk("nfc/nfc-step9-plan.json"))
        manifest.parent.mkdir(parents=True, exist_ok=True)
        report.update(backend_plan=backend, trustcache_entries=backend["trustcache_entries"],
                      manifest=str(manifest))
        manifest.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        ctx._ios15_nfc_legacy_report = report
        ctx.patch_reports[self.id] = report
        return report

    def signing_inputs(self, ctx):
        report = self.prepare(ctx)
        return {"paths": [], "cache_plans": [report["backend_plan"]]}

    def apply(self, ctx, art=None):
        report = self.prepare(ctx)
        session = ctx.ssh
        session.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        result = apply_edits(session, "/mnt6", report["backend_plan"])
        session.sync()
        report.update(status="applied-verified", backend_result=result,
                      trustcache_entries=result["trustcache_entries"])
        Path(report["manifest"]).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
