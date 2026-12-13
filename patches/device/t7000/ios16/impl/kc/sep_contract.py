"""tvOS 16.6 20M73 (xnu-8796.143.1) <-> N56 SEP contract (unslid addresses).

Ported: endpoint publication, SKS init and mailbox wake, credential transport.
Not ported: RPC (SKS v0 wrappers) and SSE (no AppleSSE kext in tvOS 16).
SKS/manager field offsets follow the 15 values, +8 where 20M73 code shows it.
"""
from types import MappingProxyType

BUILD = "20M73"
ENDPOINTS = MappingProxyType(dict(log=1, arts=2, artr=3, sbio=8, scrd=10, sse=12, sks=0x12))
SERVICES = ("log", "artr", "arts", "scrd", "sse")
SERVICE_TAGS = MappingProxyType(dict(log=0x6c6f6720, artr=0x61727472,
                                   arts=0x61727473, scrd=0x73637264,
                                   sse=0x73736520, sbio=0x7362696f))
REQUEST_VERSION = 0
SKS_BUFFER_SIZE = 0x4000
SKS_ALIGNMENT = 0x1000
CREDENTIAL_REQUEST = 1
APP_BUFFER_SIZE = 0x1000
SERVICE_RECORD_SIZE = 12

# 20M73 offsets: SKS fields 0x138..0x158 moved +8, MANAGER_STATE 0xcc->0xd4,
# MANAGER_WAKE 0x168->0x170, MANAGER_PAGE_SIZE 0x17c->0x184, ACM fields +8.
FIELDS = MappingProxyType(dict(
    sks_input=0x148, sks_output=0x150, sks_endpoint=0x158, sks_reply=0x160,
    manager_transport=0x88, manager_state=0xd4, manager_wake=0x170,
    manager_page_size=0x184,
    transport_mmio=0x100, mailbox_status=0x1008, mailbox_send=0x1010,
    credential_endpoint=0x138, credential_input=0x140, credential_output=0x148,
))
# Vtable slots matched in the 20M73 bodies (sks_init, callback, ACM buffers).
VTABLE = MappingProxyType(dict(manager_endpoint=0x550, manager_allocate=0x558,
    manager_register=0x490, sks_workloop=0x378, workloop_add=0xa0,
    endpoint_start=0xb0, endpoint_input=0x100, endpoint_output=0x108))
SKS_INIT = 0xfffffff00668a0a4
# Native SKS callback: same body as 19H422, +0x10 frame and a stack-protector check.
SKS_CALLBACK = 0xfffffff00668a480
CALLS = MappingProxyType(dict(sks_enabled=0xfffffff006689e7c,
    sks_manager=0xfffffff006689f9c, sks_protocol=0xfffffff00668a644,
    sks_input_bind_failed=0xfffffff0066ad048,
    sks_output_bind_failed=0xfffffff0066ad01c,
    sep_assert_wait=0xfffffff00667b8d0, sep_thread_block=0xfffffff00667bb94,
    sep_thread_wakeup=0xfffffff00667bbdc, sep_service_factory=0xfffffff006647224))
HOOKS = MappingProxyType(dict(sep_legacy_wake=0xfffffff006661a94,
    sep_legacy_irq=0xfffffff00665fbe0, sep_legacy_services=0xfffffff00665f6f0))
# _IOLog import stub in AppleSEPManager (GOT slot resolves to _IOLog).
LOG = 0xfffffff00667b528


def service_record(name, page_shift):
    """Native SEPService descriptor: fourcc, endpoint, in min/max, out min/max."""
    import struct
    if page_shift not in (12, 14):
        raise ValueError("SEP descriptor page shift must be 12 or 14")
    pages = 4 if page_shift == 12 else 1
    limits = {"log": (0, 0, 0, pages), "arts": (pages,) * 4,
              "artr": (pages,) * 4, "scrd": (1,) * 4, "sse": (1,) * 4,
              "sbio": (0, 0x4b if page_shift == 12 else 0x13,
                       0, 0x4b if page_shift == 12 else 0x13)}
    return struct.pack("<IB4B3x", SERVICE_TAGS[name], ENDPOINTS[name], *limits[name])


def interface():
    """JSON-friendly constants."""
    return dict(api_version=1, build=BUILD, addresses="unslid 20M73 only",
        endpoints=dict(ENDPOINTS), services=list(SERVICES), reserved_services=["sbio"],
        fields=dict(FIELDS), vtable=dict(VTABLE), request_version=REQUEST_VERSION,
        service_record_size=SERVICE_RECORD_SIZE, sks_buffer_size=SKS_BUFFER_SIZE,
        alignment=SKS_ALIGNMENT, credential_request=CREDENTIAL_REQUEST,
        app_buffer_size=APP_BUFFER_SIZE, calls={name: hex(a) for name, a in CALLS.items()},
        hooks={name: hex(a) for name, a in HOOKS.items()}, log=hex(LOG),
        sks_callback=hex(SKS_CALLBACK), mailbox_message_size=8)
