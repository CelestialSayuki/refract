"""tvOS 16.6 20M73 (xnu-8796) AppleSEPKeyStore SKS contract (unslid addresses).

The modern SKS encoders of 20M73 are instruction-equal to 19H422 (XNU21), apart
from GOT/data offsets and log line ids (94-98% exact by instruction). The 15
modern->v0 wrappers (sep_rpc.S) therefore apply at the same hook sites.
"""
from types import MappingProxyType

BUILD = "20M73"

# Native SKS request operations (RPC names keep the historical encoder names).
RPC_OPERATIONS = MappingProxyType(dict(file_op=9, file_wrap=15, file_unwrap=16, backup_rewrap=31,
                                     media_create=49, media_unwrap=50, sks61_cookie=61))

# Modern encoder entries: hook sites, replaced by a B into sks_rpc.S wrappers.
MODERN = MappingProxyType(dict(
    media_create_v1=0xfffffff006699d5c, media_unwrap_v1=0xfffffff00669a1b8,
    file_op_v1=0xfffffff006695e38, file_op_v2=0xfffffff006696068,
    file_unwrap_v2=0xfffffff006696afc, file_wrap_v3=0xfffffff00669688c,
    sks61_v1=0xfffffff00669a714, backup_rewrap_v1=0xfffffff006698388))

# Native 12-compatible v0 bodies. None = not present in 20M73.
V0 = MappingProxyType(dict(media_create=0xfffffff006699b04, media_unwrap=0xfffffff006699fc4,
                           file_op=None, file_wrap=None, file_unwrap=None, sks61=None,
                           backup_rewrap=0xfffffff0066981f0))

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
    "backup_rewrap_v1": bytes.fromhex("ffc304d1fc6f0da9fa670ea9f85f0fa9"),
})


