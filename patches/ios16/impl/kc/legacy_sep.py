"""tvOS 16.6 (20M73) SEP bridge: endpoint publication and credential transport. Offline only.

Port of patches/ios15/impl/kc/legacy_sep.py (19H422 J96). RPC, SSE and the
Data/transfer leaves are not ported yet; they are listed in PENDING.
"""
import copy
import hashlib
import json
from pathlib import Path

from patches.shared.impl.common.macho import Kernel
from . import sep_credential, sep_endpoint
from .sep_contract import interface
from .sep_verify import verify

PENDING = [
    "RPC (sep_rpc): not ported, and it is the main gap. Boot logs (28-51) show 'AppleSEPKeyStore failed to negotiate, defaulting to v1', so modern v1/v2 media/file wrappers reach SEP 12, which only takes v0. Wrappers media/file_op_v1/file_op_v2/file_unwrap_v2 match 19H422 (0.97-1.0), but v0 file_op/file_wrap/file_unwrap, file_wrap_v1/v2 and newkey v0 outputs were restructured (similarity < 0.5)",
    "SSE (sep_sse): no AppleSSE kext in the tvOS 16 KC; endpoint 12 is still published, with no client",
    "sks_input/output_alloc_failed log fragments: not located; left as NOP placeholders",
    "Data control, transfer and encrypted Data keybag (sep_data, sep_transfer): not ported",
    "credential response path (command_response body): only its call target is pinned",
    "SKS bind-failed labels fall through into sep_legacy_wake after the call, but the native bind-failed handlers end in a noreturn panic tail call (0xfffffff0066ad7e4), so the fall-through is unreachable",
    "on-device: boot logs show SKS init, five service records, SEP/OS alive and mailbox wake (result=0); RPC, Data and credential responses are not validated",
]


def build(input_path, output_dir):
    """Patch a tvOS 16.6 KC at input_path; write kc.sep-ios16.raw under output_dir."""
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    report = dict(stage="sep-ios16", input_sha256=hashlib.sha256(kernel.data).hexdigest(),
                  interface=interface(), encrypted_ready=False, pending=list(PENDING))
    current = copy.copy(kernel)
    data, report["endpoint"] = sep_endpoint.adapt(current, work)
    current = copy.copy(current)
    current.data = bytes(data)
    data, report["credential"] = sep_credential.adapt(current)
    current = copy.copy(current)
    current.data = bytes(data)
    report["verification"] = verify(kernel, current, report, work)
    report["output_sha256"] = hashlib.sha256(current.data).hexdigest()
    output = work / "kc.sep-ios16.raw"
    output.write_bytes(current.data)
    report["output_kernel"] = str(output)
    (work / "sep-ios16.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    return report
