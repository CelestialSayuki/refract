"""rootful bootstrap 归档成员的路径规则（15、16 共用）。"""
from pathlib import PurePosixPath


def relative(name):
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or '\\' in name or any(ord(c)<32 for c in name):
        raise ValueError('unsafe rootful archive path: '+name)
    normalized = path.as_posix()
    if normalized == '.': return None
    if path.parts[:2] == ('var', 'jb') or path.parts[:3] == ('private', 'var', 'jb'):
        raise ValueError('rootless payload supplied to rootful')
    if path.parts[0] in ('etc', 'var'):
        path = PurePosixPath('private') / path
        normalized = path.as_posix()
    if path.parts[0] not in ('usr','bin','sbin','binpack','Library','Applications','private','lib',
                             '.refract-bootstrap','.procursus_strapped','prep_bootstrap.sh','boot','mnt'):
        raise ValueError('unexpected rootful archive namespace: '+name)
    if path.parts[:2] == ('usr','lib') and path.name.startswith(('libSystem.','libobjc.')):
        raise ValueError('rootful must preserve native J96 libSystem/libobjc')
    return normalized


def storage(path):
    """落在哪个卷和卷内路径：/private/var 是 Data，其余在 System。"""
    if path == 'private/var': return 'data', None
    if path.startswith('private/var/'): return 'data', path[len('private/var/'):]
    return 'system', path
