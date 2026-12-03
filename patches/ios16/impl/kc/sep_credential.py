"""20M73 ACM: SCRD request 1 and legacy 4K app buffers (wire format as 15)."""
import struct

from .sep_contract import APP_BUFFER_SIZE, CREDENTIAL_REQUEST, ENDPOINTS
from .sep_support import branch, check_profile

POINTS = (
    # csinc w1,w8,wzr,ne picks request 3/1 on 20M73; N56 SEP only takes 1.
    ("command_request_code", 0xfffffff006aec9fc, 0x1a9f1501, 0x52800021),
    ("recv_buffer_size", 0xfffffff006aef014, 0x52880002, 0x52820002),
    ("send_buffer_size", 0xfffffff006aef06c, 0x52880002, 0x52820002),
)
SEND_COMMAND_CALL = 0xfffffff006aeca1c
SEND_COMMAND = 0xfffffff006aecd3c


def adapt(kernel):
    checked = check_profile(kernel, "credential")
    if kernel.read(SEND_COMMAND_CALL, 4) != struct.pack("<I", branch(SEND_COMMAND_CALL, SEND_COMMAND, True)):
        raise ValueError("20M73 ACM sendSEPCommand call mismatch")
    data = bytearray(kernel.data)
    for name, address, before, after in POINTS:
        at = kernel.offset(address, 4)
        if struct.unpack_from("<I", data, at)[0] != before:
            raise ValueError(f"20M73 ACM instruction mismatch: {name}")
        struct.pack_into("<I", data, at, after)
    return data, dict(endpoint=ENDPOINTS["scrd"], service="sep-endpoint,scrd",
        request_code=CREDENTIAL_REQUEST, response_payload=False, buffer_size=APP_BUFFER_SIZE,
        points={name: hex(address) for name, address, _, _ in POINTS}, checked=checked)
