"""Install only a verified live System15, without adopting stock SSV snapshots.

Read-only preflight: never clears APFS feature bits, renames/deletes snapshots,
creates volumes, or executes a device operation on import/plan construction.
"""
import hashlib
import json
from pathlib import Path
import struct
import uuid

from core.apfs import Apfs, BS, FS_FLAGS_OFF, NAME_OFF, APFS_FS_UNENCRYPTED
from core.patch import select

INCOMPATIBLE_FEATURES_OFF = 0x38
APFS_INCOMPAT_SEALED_VOLUME = 0x20
NUM_SNAPSHOTS_OFF = 0xD8
VOLUME_UUID_OFF = 0xF0
REQUIRED_KC = {'kc.boot_volumes', 'kc.palera1n', 'kc.ssv_livefs'}


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def plan(ctx):
    policy = ctx.t.get('system_policy', {})
    from core.jailbreak_mode import selected_mode
    mode = selected_mode(ctx.t) or 'rootless'
    if ctx.t.get('version') != 'ios15' or policy.get('mode') != 'livefs':
        raise ValueError('System15 install needs the explicit livefs system policy')
    return dict(build=ctx.t['build'], system_mode='unsealed-livefs',
                transfer='J96 rootfs laid out as a local APFS image and inverted, or file-level copy; no snapshot import',
                stock_ssv='required by XNU21; bypass rootvp authentication + sealed-livefs fallback',
                required_kc=sorted(REQUIRED_KC), snapshots_created=False,
                snapshots_renamed=False, snapshots_deleted=False,
                system_root_after_boot='read-write' if mode == 'rootful' else 'read-only', jailbreak_layout=mode,
                system_slice=ctx.t['mounts']['system_b'], data_slice=ctx.t['mounts']['data_b'],
                data_protection=ctx.t.get('data_protection', 'none'),
                preboot_assumption='legacy synthetic firmware/ticket directory is not a physical Preboot volume',
                uuid_binding='APFS System/Data UUIDs are independent of the boot-manifest/IM4M digest',
                ready=False, device_access=False)


def inspect_volume(block, slice_no, *, require_live_system=False):
    if len(block) != BS or block[32:36] != b'APSB':
        raise ValueError('invalid APFS volume superblock')
    if struct.unpack_from('<Q', block)[0] != Apfs.fletcher64(block):
        raise ValueError('APFS volume checksum mismatch; no install writes allowed')
    incompatible = struct.unpack_from('<Q', block, INCOMPATIBLE_FEATURES_OFF)[0]
    snapshots = struct.unpack_from('<Q', block, NUM_SNAPSHOTS_OFF)[0]
    flags = struct.unpack_from('<Q', block, FS_FLAGS_OFF)[0]
    uuid = block[VOLUME_UUID_OFF:VOLUME_UUID_OFF + 16].hex()
    if uuid == '0' * 32:
        raise ValueError('APFS volume UUID is absent')
    result = dict(slice=slice_no, uuid=uuid,
                  name=block[NAME_OFF:NAME_OFF + 256].split(b'\0')[0].decode(),
                  sealed=bool(incompatible & APFS_INCOMPAT_SEALED_VOLUME),
                  snapshot_count=snapshots, unencrypted=bool(flags & APFS_FS_UNENCRYPTED))
    if require_live_system:
        if result['sealed'] or snapshots:
            raise ValueError('System15 must be unsealed and snapshot-free; refusing to alter an existing seal/snapshot')
        if not result['unencrypted']:
            raise ValueError('System15 live root must be unencrypted (Data protection is independent)')
    return result


def require_selection(ctx):
    selection = select(ctx.t)
    selected = {p.id for p in selection['kc']}
    if not REQUIRED_KC.issubset(selected):
        raise ValueError('install requires palera1n + ssv KC features; current selection lacks ' +
                         ', '.join(sorted(REQUIRED_KC - selected)))
    if not ctx.t.get('full_trustcache') or not ctx.t.get('trustcache_builder'):
        raise ValueError('System15 install requires the actual combined iOS15 TrustCache')
    return selection


def bind_rootless(ctx, infos):
    """Derive the binding from verified actual volumes, never an offline UUID template."""
    root = Path(ctx.wk('rootless-runtime'))
    root.mkdir(parents=True, exist_ok=True)
    mapping = dict(system_slice=infos['system']['slice'], data_slice=infos['data']['slice'],
        runtime_data_mount='/private/var', explicit_slices=True,
        system_unsealed=not infos['system']['sealed'], apfs_num_snapshots=infos['system']['snapshot_count'],
        system_fs_type='ro', data_fs_type='rw', data_nodev=True,
        evidence='actual checksummed APFS volume superblocks')
    evidence = root / 'mapping-evidence.json'
    evidence.write_text(json.dumps(mapping, indent=2) + '\n')
    value = dict(schema=1, build='19H422', layout='data-private-preboot-v1',
        system_slice=infos['system']['slice'], data_slice=infos['data']['slice'],
        system_uuid=str(uuid.UUID(hex=infos['system']['uuid'])).upper(),
        data_uuid=str(uuid.UUID(hex=infos['data']['uuid'])).upper(),
        association_kind='apfs-system-volume-uuid', runtime_data_mount='/private/var',
        mapping_evidence=dict(path=str(evidence), sha256=_sha(evidence)),
        amfi_policy='palera1n-trustcache-bypass',
        installation_authority='selected verified System15/Data15 install; no extra approval token')
    ctx.rootless_binding = value
    (root / 'install-binding.json').write_text(json.dumps(value, indent=2) + '\n')
    return value


def before_system_write(ctx):
    policy = plan(ctx)
    require_selection(ctx)
    chosen = getattr(ctx, '_ios15_selected_volumes', None)
    if chosen is None or any(chosen[k][0] != ctx.t['mounts'][k + '_b'] for k in ('system', 'data')):
        volumes = {v[0]: v for v in Apfs(ctx).volumes()}
        chosen = {k: volumes[ctx.t['mounts'][k + '_b']] for k in ('system', 'data')}
    infos = {k: inspect_volume(chosen[k][2], chosen[k][0], require_live_system=k == 'system')
             for k in ('system', 'data')}
    if infos['system']['uuid'] == infos['data']['uuid']:
        raise ValueError('independent System15/Data15 identity is unsafe')
    prior = getattr(ctx, '_ios15_volume_identity', None)
    identities = {k: dict(slice=v['slice'], uuid=v['uuid']) for k, v in infos.items()}
    if prior is not None and prior != identities:
        raise ValueError('selected APFS UUIDs changed after layout resolution')
    ctx._ios15_volume_identity = identities
    if 'rootless' in ctx.t.get('features', ()):
        bind_rootless(ctx, infos)
    if 'rootful' in ctx.t.get('features', ()):
        from patches.jailbreak.palera1n.ios15.rootfs.rootful_bootstrap.package import LAYOUT, validate_binding
        value = dict(schema=1, build='19H422', layout=LAYOUT, runtime_root='/',
            system_slice=infos['system']['slice'], data_slice=infos['data']['slice'],
            system_uuid=str(uuid.UUID(hex=infos['system']['uuid'])).upper(),
            data_uuid=str(uuid.UUID(hex=infos['data']['uuid'])).upper(),
            amfi_policy='palera1n-trustcache-bypass',
            installation_authority='actual checksummed selected System15/Data15')
        ctx.rootful_binding = validate_binding(value)
        Path(ctx.wk('rootful-binding.json')).write_text(json.dumps(value, indent=2)+'\n')
    report = dict(policy, volumes=infos, preflight_passed=True,
                  device_access='read-only APFS superblock facts', ready=False)
    Path(ctx.wk('system-policy.json')).write_text(json.dumps(report, indent=2) + '\n')
    ctx.patch_reports['rootfs.system_policy'] = report
    return report


# ---- core 的钩子（systems/ios15.py 的 hooks 指向本文件，core 按名字调用；before_system_write 在上面）
INSTALL_STAGES = ("rootfs", "patch-rootfs", "install", "all")


def before_stage(ctx, stage):
    if stage in INSTALL_STAGES:
        require_selection(ctx)


def volumes_selected(ctx, system, data):
    ctx._ios15_selected_volumes = {"system": system, "data": data}


def save_layout(ctx, layout):
    if getattr(ctx, "_ios15_volume_identity", None):
        layout["volume_identity"] = ctx._ios15_volume_identity


def restore_layout(ctx, layout):
    ctx._ios15_volume_identity = layout.get("volume_identity")
