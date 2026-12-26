"""iOS 15 rootless 安装包内容（上游 bootstrap + 离线包 + 本机 SSH 配置），上游包下载见 palera1n_upstream。"""
from copy import copy
import hashlib
import io
import re
from pathlib import Path, PurePosixPath
import shutil
import tarfile
from patches.lib.jailbreak.palera1n_upstream import macho
from patches.lib.jailbreak.palera1n_upstream.dependencies import audit, paragraphs
from patches.lib.jailbreak.palera1n_upstream.artifacts import (
    DOWNLOADS, _archive, _zstd, ar_members, profile, relative, sha, write_json)


def package_assets(out, public_key=None, runtime=None):
    """Keep full filesystem in a tar, avoiding case-insensitive host terminfo damage."""
    spec, zstd = profile(), _zstd(out)
    signing = out / 'signing'
    if signing.exists(): shutil.rmtree(signing)
    signing.mkdir(exist_ok=True)
    records, index, cases, collisions, controls, licenses, scripts = [], {}, {}, [], [], [], {}
    payload = out / 'bootstrap.payload.pending.tar'
    status = None
    with tarfile.open(payload, 'w', format=tarfile.PAX_FORMAT) as target:
        def emit(member, stream, origin):
            nonlocal status
            rel = relative(member.name)
            if rel is None:
                if not member.isdir(): raise ValueError('non-directory bootstrap prefix')
                return
            if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                raise ValueError('unsupported special tar node: ' + member.name)
            if rel in index:
                raise ValueError('duplicate payload path: ' + rel)
            key = rel.casefold()
            if key in cases and cases[key] != rel:
                collisions.append([cases[key], rel])
            cases[key] = rel
            item = copy(member)
            item.name = rel
            item.pax_headers = {}  # names have just been normalized/validated
            row = dict(path=rel, mode=member.mode, uid=member.uid, gid=member.gid,
                       type=member.type.decode(), origin=origin)
            data = stream.read() if stream is not None else None
            if member.islnk():
                item.linkname = relative(member.linkname)
                if item.linkname is None: raise ValueError('invalid tar hardlink')
                row['link'] = item.linkname
            elif member.issym():
                if '\x00' in member.linkname: raise ValueError('invalid symlink')
                row['link'] = member.linkname
            if data is not None:
                row['sha256'] = hashlib.sha256(data).hexdigest()
                if data[:4] in macho.MAGICS:
                    selected, facts = macho.inspect(data)
                    if selected != data:
                        # Deb bytes remain immutable; reject rather than change dpkg-managed seals/md5.
                        raise ValueError('multiarch payload requires explicit slice packaging: ' + rel)
                    dest = signing / 'var/jb' / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
                    dest.chmod(member.mode & 0o777)
                    records.append(dict(path=str(dest), runtime_path='/var/jb/' + rel,
                                        sha256=row['sha256'], origin=origin, **facts))
                if rel.startswith('Applications/') and '.app/' in rel:
                    # Preserve resource/Info seals around app Mach-O for the public TC verifier.
                    bundle_file = signing / 'var/jb' / rel
                    bundle_file.parent.mkdir(parents=True, exist_ok=True)
                    bundle_file.write_bytes(data); bundle_file.chmod(member.mode & 0o777)
                if rel == 'Library/dpkg/status': status = data.decode()
                if '/copyright' in rel or rel.endswith('/LICENSE'):
                    licenses.append(dict(path=rel, sha256=row['sha256']))
                if rel.endswith('prep_bootstrap.sh') or '/dpkg/info/' in rel and rel.endswith(('.postinst', '.extrainst_')):
                    scripts[rel] = data.decode(errors='replace')
            item.size = len(data) if data is not None else 0
            target.addfile(item, io.BytesIO(data) if data is not None else None)
            index[rel] = row

        base = spec['artifacts']['bootstrap']
        source = DOWNLOADS / base['filename']
        if sha(source) != base['sha256']: raise ValueError('untrusted bootstrap bytes')
        with source.open('rb') as f, zstd.ZstdDecompressor().stream_reader(f) as src, tarfile.open(fileobj=src, mode='r|') as t:
            for member in t:
                emit(member, t.extractfile(member) if member.isfile() else None, 'bootstrap')
        for name, rec in spec['artifacts'].items():
            if not name.startswith('deb_'): continue
            path = DOWNLOADS / rec['filename']
            if sha(path) != rec['sha256']: raise ValueError('untrusted poststrap Debian package')
            source_sha256 = rec['sha256']
            if name == 'deb_sileo':
                from patches.lib.jailbreak.palera1n_upstream import sileo
                path, sealed = sileo.prepare(out, rec, zstd)
                write_json(out / 'sileo-seal.json', sealed)
            ar = ar_members(path)
            c = next(v for k, v in ar.items() if k.startswith('control.tar'))
            d = next(v for k, v in ar.items() if k.startswith('data.tar'))
            with _archive(c, zstd) as t:
                member = next(m for m in t if PurePosixPath(m.name).name == 'control')
                control = paragraphs(t.extractfile(member).read().decode())[0]
            controls.append(dict(control, Status='plan only not-installed', archive=str(path),
                                 archive_sha256=sha(path), source_sha256=source_sha256))
            with _archive(d, zstd) as t:
                for member in t:
                    # Debian data archive prefix directories may repeat, payload files must not.
                    rel = relative(member.name)
                    if rel in index and member.isdir(): continue
                    emit(member, t.extractfile(member) if member.isfile() else None, name)
            # Original .debs are kept for genuine on-device dpkg -i, not invented installed status.
            member = tarfile.TarInfo('var/jb/.refract/offline-debs/' + path.name)
            member.mode = 0o600; member.uid = member.gid = 0; member.size = path.stat().st_size
            with path.open('rb') as f: emit(member, f, name + '-archive')

        # Rootless-only filesystem adapter: the real sudo library is in libexec,
        # but nine stock tools have only /var/jb/usr/lib as LC_RPATH. No binary rewriting.
        sudo_target = 'usr/libexec/sudo/libsudo_util.0.dylib'
        if sudo_target not in index: raise ValueError('missing genuine sudo utility library')
        link = tarfile.TarInfo('var/jb/usr/lib/libsudo_util.0.dylib')
        link.type = tarfile.SYMTYPE; link.linkname = '../libexec/sudo/libsudo_util.0.dylib'
        link.mode = 0o777; link.uid = link.gid = 0
        emit(link, None, 'refract-rootless-rpath-link')
        # Preserve upstream prep, derive a separate no-SSH entry script by one audited omission.
        original = scripts.get('prep_bootstrap.sh', '')
        ssh_line = '/var/jb/Library/dpkg/info/openssh-server.extrainst_ install '
        if original.splitlines().count(ssh_line) != 1:
            raise ValueError('upstream SSH prep changed; audit before deriving no-SSH script')
        derived = original.replace(ssh_line + '\n', '# refract: SSH startup deferred until real dpkg/account/hostkey configuration completes\n').encode()
        script = tarfile.TarInfo('var/jb/.refract/prep-bootstrap-deferred-ssh.sh')
        script.mode = 0o755; script.uid = script.gid = 0; script.size = len(derived)
        emit(script, io.BytesIO(derived), 'refract-deferred-ssh-derivation')
        write_json(out / 'rootless-adaptations.json', dict(
            added_symlink={link.name: link.linkname},
            deferred_ssh_prep=dict(original_sha256=hashlib.sha256(original.encode()).hexdigest(),
                            derived_sha256=hashlib.sha256(derived).hexdigest(),
                            omitted_exact_line=ssh_line), binary_modifications=False))
        notice = spec['artifacts'].get('notice_sileo')
        if notice:
            path = DOWNLOADS / notice['filename']
            if sha(path) != notice['sha256']: raise ValueError('Sileo license notice changed')
            member = tarfile.TarInfo('var/jb/.refract/licenses/Sileo-LICENSE')
            member.mode = 0o644; member.uid = member.gid = 0; member.size = path.stat().st_size
            with path.open('rb') as src: emit(member, src, 'Sileo-BSD-4-Clause-notice')
        if runtime is not None:
            path = Path(runtime['path'])
            if sha(path) != runtime['sha256']: raise ValueError('main runtime helper source changed')
            member = tarfile.TarInfo('var/jb/usr/libexec/refract-rootless-runtime')
            member.mode = 0o755; member.uid = member.gid = 0; member.size = path.stat().st_size
            with path.open('rb') as src: emit(member, src, 'main-rootless-runtime')
        from patches.system.ios15.impl.rootfs.rootless_bootstrap import ssh
        ssh_files, ssh_report = ssh.material(out, public_key)
        for name, (raw, mode) in ssh_files.items():
            member = tarfile.TarInfo('var/jb/' + name)
            member.mode = mode; member.uid = member.gid = 0; member.size = len(raw)
            emit(member, io.BytesIO(raw), 'refract-actual-ssh-setup')
    if status is None: raise ValueError('complete bootstrap must contain real dpkg status')
    # Check hierarchy before any device extraction: tar must not write through symlink parents.
    for rel in index:
        for parent in PurePosixPath(rel).parents:
            if str(parent) in index and index[str(parent)]['type'] in ('1', '2'):
                raise ValueError('tar member traverses link parent: ' + rel)
    combined_status = status + '\n\n' + '\n\n'.join('\n'.join(k + ': ' + v for k, v in c.items()
                                  if k not in ('archive', 'archive_sha256', 'source_sha256')) for c in controls)
    closure = audit(combined_status)
    closure['original_status'] = audit(status)
    closure['planned_debs'] = controls
    closure['all_debs_installed'] = False
    missing = closure['unresolved']
    closure['non_firmware_unresolved'] = [r for r in missing if not re.match(r'^firmware(?:\s|\()', r['dependency'])]
    for needed in ('bin/sh', 'usr/bin/dpkg', 'usr/bin/apt', 'usr/libexec/firmware', 'prep_bootstrap.sh'):
        if needed not in index: raise ValueError('incomplete bootstrap, missing ' + needed)
    payload.replace(out / 'bootstrap.payload.tar')
    write_json(out / 'payload-index.json', list(index.values()))
    write_json(out / 'bootstrap-scripts-audit.json', scripts)
    write_json(out / 'dependency-audit.json', closure)
    write_json(out / 'payload-license-index.json', licenses)
    return dict(payload=str(out / 'bootstrap.payload.tar'), signing=records, index=index,
                dependencies=closure, case_collisions=collisions, license_files=licenses)
