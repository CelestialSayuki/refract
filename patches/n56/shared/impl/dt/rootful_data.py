"""Explicit rootful live System15 RW; Data15 keeps its native mount options."""
from patches.n56.shared.impl.dt.dt_patch import add_prop, find_node_by_path


def configure(tree, system, data):
    if min(system, data) < 4 or system == data:
        raise ValueError('rootful preserves native System12/Data12/baseband slices')
    fstab = find_node_by_path(tree['device-tree'], ['filesystems', 'fstab'])
    entries = [e for e in fstab if isinstance(e, list) and any(
        isinstance(p, dict) and p.get('name') == 'vol.fs_name' and p.get('value') == 'System' for p in e)]
    if len(entries) != 1:
        raise ValueError('rootful requires exactly one System fstab entry')
    entry = entries[0]
    props = {p['name']: p for p in entry if isinstance(p, dict)}
    if props.get('vol.fs_spec', {}).get('value') != f'/dev/disk0s1s{system}':
        raise ValueError('rootful System must follow explicit volume binding')
    add_prop(entry, 'vol.fs_type', 'rw', 3, 3)
    before = props.get('vol.fs_mntopts', {}).get('value', '') or ''
    after = ','.join(t for t in before.split(',') if t and t not in ('ro', 'nosuid'))
    add_prop(entry, 'vol.fs_mntopts', after, len(after.encode()) + 1, 3)
    return dict(system=f'/dev/disk0s1s{system}', data=f'/dev/disk0s1s{data}',
                system_mountopts_before=before, system_mountopts_after=after,
                system_readonly=False, root_remount_owner='kc.palera1n',
                storage='selected System15 /usr,/Library,/Applications', jailbreak_layout='rootful',
                native_volumes_modified=False)
