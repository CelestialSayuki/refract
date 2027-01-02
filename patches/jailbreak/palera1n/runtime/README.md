# Rootful runtime identity guard

A tiny ordinary arm64/ARMv8-A iOS12-compatible executable, linked only to native
libSystem using shared Darwin POSIX headers. It runs on the iOS15 system, not the
host. Only the iOS 15 rootful layout uses it.

`build.prepare(work, 'rootful')` builds/signs once and reuses the content-bound
result. Device path: `/usr/libexec/refract-rootful-runtime`.

```
refract-rootful-runtime verify|start|remount --binding FILE --package FILE
```

It checks XNU21.6, root-owned metadata, distinct System/Data UUIDs via
getattrlist, BSD slices/mountpoints via statfs, Data nodev, and no root snapshots
via fs_snapshot_list. `remount` then makes the checked root writable.

Binding fields: `build=19H422`, `layout=system-rootful-v1`, `system_slice`,
`data_slice`, `system_uuid`, `data_uuid`, `runtime_root=/`, `package_fingerprint`,
`amfi_policy=palera1n-trustcache-bypass`. Package file is one fingerprint line.

`parser-test.c` is a host parser-only regression for `binding.h`; it invokes none
of the filesystem/device APIs. JSMN is pinned with its complete MIT notice and
digest in `UPSTREAM.json`.
