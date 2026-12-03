"""tvOS 16.6 20M73 (xnu-8796) AppleSEPKeyStore SKS contract (unslid addresses).

The modern SKS encoders of 20M73 are instruction-equal to 19H422 (XNU21), apart
from GOT/data offsets and log line ids (94-98% exact by instruction). The 15
modern->v0 wrappers (sep_rpc.S) therefore apply at the same hook sites. Only
the entries listed here were located; everything else is TODO.
"""
from types import MappingProxyType

BUILD = "20M73"

# Native SKS request operations (RPC names keep the historical encoder names).
RPC_OPERATIONS = MappingProxyType(dict(file_op=9, file_wrap=15, file_unwrap=16,
                                     media_create=49, media_unwrap=50, sks61_cookie=61))

# Modern encoder entries: hook sites, replaced by a B into sks_rpc.S wrappers.
MODERN = MappingProxyType(dict(
    media_create_v1=0xfffffff006699d5c, media_unwrap_v1=0xfffffff00669a1b8,
    file_op_v1=0xfffffff006695e38, file_op_v2=0xfffffff006696068,
    file_unwrap_v2=0xfffffff006696afc, file_wrap_v3=0xfffffff00669688c,
    sks61_v1=0xfffffff00669a714))

# Native 12-compatible v0 bodies. None = not present in 20M73.
V0 = MappingProxyType(dict(media_create=0xfffffff006699b04, media_unwrap=0xfffffff006699fc4,
                           file_op=None, file_wrap=None, file_unwrap=None, sks61=None))

# 20M73 removed the file v0 bodies; sks_rpc copies 19H422's into the cave. (start, end) in the J96 kernel.
V0_DONOR = MappingProxyType(dict(file_op=(0xfffffff0065f966c, 0xfffffff0065f9898),
                                 file_wrap=(0xfffffff0065fa2ec, 0xfffffff0065fa4bc),
                                 sks61=(0xfffffff0065ffa6c, 0xfffffff0065ffbd0),
                                 file_unwrap=(0xfffffff0065fa8d8, 0xfffffff0065fab9c)))
# Same-op 19H422 / 20M73 bodies aligned by their external references (branch / adrp targets, in order)
# to map every external address of the donor v0 bodies.
ALIGN = (((0xfffffff0065f9898, 0xfffffff0065f9ac8), (0xfffffff006695e38, 0xfffffff006696068)),   # file_op v1
         ((0xfffffff0065f9ac8, 0xfffffff0065f9da0), (0xfffffff006696068, 0xfffffff006696340)),   # file_op v2
         ((0xfffffff0065fae6c, 0xfffffff0065fb200), (0xfffffff006696afc, 0xfffffff006696edc)),    # file_unwrap v2
         ((0xfffffff0065fa6a8, 0xfffffff0065fa8d8), (0xfffffff00669688c, 0xfffffff006696afc)),   # file_wrap v2 / merged
         ((0xfffffff0065ffbd0, 0xfffffff0065ffd4c), (0xfffffff00669a714, 0xfffffff00669a890)))   # SKS61 v1

# First 16 stock bytes of each hook site in the 20M73 input, checked before any write.
STOCK = MappingProxyType({
    "media_create_v1": bytes.fromhex("ff0304d1fc6f0aa9fa670ba9f85f0ca9"),
    "media_unwrap_v1": bytes.fromhex("ff4304d1fc6f0ba9fa670ca9f85f0da9"),
    "file_op_v1": bytes.fromhex("ffc305d1fc6f11a9fa6712a9f85f13a9"),
    "file_op_v2": bytes.fromhex("ff0306d1fc6f12a9fa6713a9f85f14a9"),
    "file_unwrap_v2": bytes.fromhex("ff8306d1fc6f14a9fa6715a9f85f16a9"),
    "file_wrap_v3": bytes.fromhex("ff4307d1fc6f17a9fa6718a9f85f19a9"),
    "sks61_v1": bytes.fromhex("ff8303d1fa6709a9f85f0aa9f6570ba9"),
})

# Command comparison: 12 SEP (native12 v0, from the iOS 12 N56 AKS) vs 19H422 vs 20M73.
COMMANDS = (
    ("9 file_op", "v0 body", "v1 0x65f9898 + v2 0x65f9ac8; attr pair must be empty",
     "v1 0x6695e38 (96%) + v2 0x6696068 (94%); v0 not located", "translation written, v0 TODO"),
    ("15 file_wrap", "v0 body", "v1 0x65fa4bc + v2 0x65fa6a8; rewrap flags 0x1c -> 0xc",
     "v1/v2 not located (code restructured); opcode 0xf present", "TODO"),
    ("16 file_unwrap (new_key)", "v0 body", "v1 0x65fab9c + v2 0x65fae6c; flags must be 0x1c, send 0xc; out3/out5 zeroed",
     "v2 0x6696afc (98%), flag check unchanged; v1 and v0 not located", "translation written, v0 TODO"),
    ("49 media_create", "v0 body", "v1 0x65fe704; selector -1, policy 0 only",
     "v1 0x6699d5c (97%), v0 0x6699b04 (97%)", "installable"),
    ("50 media_unwrap", "v0 body", "v1 0x65feb60; selector -1, policy 0 only",
     "v1 0x669a1b8 (96%), v0 0x6699fc4 (96%)", "installable"),
    ("61 SKS61 cookie", "v0 only; empty cookie", "v0 0x65ffa6c + v1 0x65ffbd0 (empty-cookie bridge)",
     "v1 candidate 0x669a3c4 (92%), unconfirmed; v0 not located", "TODO"),
    ("34 osko (UIK)", "not supported (-12)", "SKS34 via rootfs activation bridge",
     "not checked", "TODO"),
)

PENDING = (
    "osko/UIK (SKS34): handled in userland by rootfs/activation.py (SEA reference keys), as on 15",
    "tvOS 16 KC has no AppleSSE kext: the SSE transport is not ported (see sep_contract.py)",
    "no on-device validation; static instruction/readback only",
)
