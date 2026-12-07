"""tvOS 16.6 (20M73) SEP bridge: endpoint publication and credential transport.

Port of patches/device/n56/ios15/impl/kc/legacy_sep.py (19H422 J96). The SKS RPC and Data controls are
separate steps (sks_rpc, sks_data); the tvOS 16 KC has no AppleSSE kext, so endpoint 12 has no client.
"""
import copy
import hashlib
import json
from pathlib import Path

from patches.device.n56.impl.common.macho import Kernel
from . import sep_credential, sep_endpoint
from .sep_contract import interface
from .sep_verify import verify



def build(input_path, output_dir):
    """Patch a tvOS 16.6 KC at input_path; write kc.sep-ios16.raw under output_dir."""
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    report = dict(stage="sep-ios16", input_sha256=hashlib.sha256(kernel.data).hexdigest(),
                  interface=interface())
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
