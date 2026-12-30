"""File-aware dyld cache edits and per-sidecar CodeDirectory page hashes.

Builds small deployment plans; never copies/patches the readonly source caches.
Call plan_edits once with the combined edits when multiple features share pages.
Apple CMS/seal is not recreated: resulting cdhashes require TrustCache integration.
"""
from bisect import bisect_right
import hashlib
import struct
from pathlib import Path

from core import log

from core.dyld_cache import DyldCache

CACHE = 'System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64'
HASHES = {1: ('sha1', 20), 2: ('sha256', 32), 3: ('sha256', 20), 4: ('sha384', 48)}


def _read(stream, offset, size):
    if offset < 0 or size < 0:
        raise ValueError('negative cache file range')
    stream.seek(offset)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(f'truncated cache range {offset:#x}+{size:#x}')
    return data


def _directories(stream):
    sig, sig_size = struct.unpack('<QQ', _read(stream, 0x28, 16))
    magic, length, count = struct.unpack('>III', _read(stream, sig, 12))
    if magic != 0xFADE0CC0 or not 12 <= length <= sig_size or count > (length - 12) // 8:
        raise ValueError('invalid dyld cache signature SuperBlob')
    found = []
    for index in range(count):
        _, offset = struct.unpack('>II', _read(stream, sig + 12 + index * 8, 8))
        if offset < 12 + count * 8 or offset + 8 > length:
            raise ValueError('invalid signature blob offset')
        blob_magic, blob_size = struct.unpack('>II', _read(stream, sig + offset, 8))
        if blob_size < 8 or offset + blob_size > length:
            raise ValueError('invalid signature blob length')
        if blob_magic != 0xFADE0C02:
            continue
        blob = _read(stream, sig + offset, blob_size)
        if blob_size < 44:
            raise ValueError('truncated CodeDirectory')
        version, flags, hash_off, ident, special, slots, limit = struct.unpack_from('>7I', blob, 8)
        hash_size, hash_type, _, shift = struct.unpack_from('>4B', blob, 36)
        if hash_type not in HASHES or hash_size != HASHES[hash_type][1] or not 9 <= shift <= 20:
            raise ValueError('unsupported CodeDirectory hash/page size')
        if version >= 0x20100 and blob_size >= 48 and struct.unpack_from('>I', blob, 44)[0]:
            raise ValueError('scattered CodeDirectory is unsupported')
        if version >= 0x20300:
            if blob_size < 64:
                raise ValueError('truncated CodeDirectory codeLimit64')
            limit64 = struct.unpack_from('>Q', blob, 56)[0]
            limit = limit64 or limit
        page_size = 1 << shift
        if (limit > sig or slots != (limit + page_size - 1) // page_size
                or hash_off < special * hash_size or hash_off + slots * hash_size > blob_size):
            raise ValueError('invalid CodeDirectory coverage/hash slots')
        found.append(dict(offset=sig + offset, blob=blob, hash_offset=hash_off,
                          hash_size=hash_size, hash_type=hash_type, page_size=page_size,
                          code_limit=limit))
    if not found:
        raise ValueError('no CodeDirectory in dyld cache signature')
    return found


def _digest(data, kind):
    name, size = HASHES[kind]
    return hashlib.new(name, data).digest()[:size]


PC_RELATIVE = ((0x1F000000, 0x10000000, 0x9F00001F), (0x7C000000, 0x14000000, 0xFC000000))   # adr/adrp、b/bl：(掩码, 值, 与地址无关的位)


def _same_code(old, new):
    """逐字节相同，或只有 adrp、b/bl 的目标不同。"""
    if old == new:
        return True
    if len(old) % 4:
        return False
    for a, b in zip(struct.iter_unpack('<I', old), struct.iter_unpack('<I', new)):
        keep = next((keep for mask, value, keep in PC_RELATIVE if a[0] & mask == value), 0xFFFFFFFF)
        if (a[0] ^ b[0]) & keep:
            return False
    return True


def _displacement(origin, target, address):
    """address 从 origin 挪到 target 的位移；落在节后空隙里的跟着前一节走。"""
    at = bisect_right(origin.starts, address) - 1
    if at < 0:
        raise ValueError(f'{address:#x} 不在任何库里，没法换算')
    start, end, path, key = origin.ranges[at]
    other = target.images[path].sections[key]
    if other['size'] != end - start:
        raise ValueError(f'{path} 的 {key} 在两份缓存里大小不同')
    moved = other['vm'] - start
    if address >= end and moved % 0x1000:
        raise ValueError(f'{address:#x} 在节后空隙里，位移不是整页，没法换算')
    return moved


def _retarget(address, moved, before, actual, after, displacement):
    """after 里没改的指令取目标缓存的；新写的 adrp、b/bl 按目标库的新位置重新编码。"""
    if before == actual and not moved or len(after) % 4 or address % 4:
        return after
    result = bytearray(after)
    for at in range(0, len(after), 4):
        old, now, new = (struct.unpack_from('<I', data, at)[0] for data in (before, actual, after))
        pc = address + at
        if new == old:
            new = now
        elif new & 0x9F000000 == 0x90000000:                      # adrp
            delta = (new >> 5 & 0x7FFFF) << 2 | new >> 29 & 3
            page = (pc & ~0xFFF) + ((delta ^ 1 << 20) - (1 << 20) << 12)
            shift = displacement(page)
            if shift % 0x1000:
                raise ValueError(f'{pc:#x} 的 adrp 目标位移不是整页')
            delta = (page + shift >> 12) - (pc + moved >> 12)
            new = new & 0x9F00001F | (delta & 3) << 29 | (delta >> 2 & 0x7FFFF) << 5
        elif new & 0x7C000000 == 0x14000000:                      # b / bl
            delta = ((new & 0x3FFFFFF ^ 1 << 25) - (1 << 25)) * 4
            delta += displacement(pc + delta) - moved
            new = new & 0xFC000000 | delta >> 2 & 0x3FFFFFF
        struct.pack_into('<I', result, at, new)
    return bytes(result)


def relocate(edits, origin_root, root):
    """按 origin_root 那份缓存写的改动换算到同版本另一机型的缓存：库的内容相同，只是排的位置不同。"""
    if Path(origin_root).resolve() == Path(root).resolve():
        return tuple(edits)
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    result = []
    with CacheIndex(Path(origin_root) / CACHE) as origin, CacheIndex(Path(root) / CACHE) as target:
        def displacement(address):
            return _displacement(origin, target, address)

        for address, before, after in edits:
            before, after = (bytes.fromhex(x) if isinstance(x, str) else bytes(x) for x in (before, after))
            if origin.read(address, len(before)) != before:
                raise ValueError(f'stock bytes mismatch at {address:#x}')
            moved = displacement(address)
            actual = target.read(address + moved, len(before))
            if not _same_code(before, actual):
                raise ValueError(f'两份缓存里不一样：{address:#x} / {address + moved:#x}')
            if origin.section_at(address) is None and target.section_at(address + moved + len(before) - 1):
                raise ValueError(f'{address:#x} 的空隙在目标缓存里被占用')
            code = origin.section_at(address)
            executable = code is not None and code[1][1] == '__text'
            result.append((address + moved, actual,
                           _retarget(address, moved, before, actual, after, displacement) if executable else after))
    return tuple(result)


def plan_userland(ctx, edits, *, owner, located=()):
    """地址按 J96 的缓存写的改动，打到目标实际用的用户态上；located 已经是目标的地址。"""
    root = ctx.mount_userland()
    if ctx.t["userland"] != "j96":
        edits = relocate(edits, ctx.mount_rootfs("j96"), root)
    return plan_edits(root, [*edits, *located], owner=owner)


def plan_edits(source_root, edits, *, owner='ios15-cache'):
    """edits=(VM address, before bytes, same-length after bytes), across sidecars."""
    root = Path(source_root).resolve()
    files = {}
    with DyldCache(root / CACHE) as cache:
        for address, before, after in edits:
            address = int(address, 0) if isinstance(address, str) else address
            before = bytes.fromhex(before) if isinstance(before, str) else bytes(before)
            after = bytes.fromhex(after) if isinstance(after, str) else bytes(after)
            if not before or len(before) != len(after):
                raise ValueError('cache edit must be nonempty and same-length')
            if cache.read(address, len(before)) != before:
                raise ValueError(f'{owner}: stock bytes mismatch at {address:#x}')
            if before == after:
                continue
            cursor = 0
            while cursor < len(before):
                location = cache.locate(address + cursor)
                count = min(location.available, len(before) - cursor)
                file = files.setdefault(location.path, dict(
                    path=location.path.relative_to(root).as_posix(),
                    uuid=cache._files[location.path].uuid.hex(), code_edits=[]))
                file['code_edits'].append(dict(va=hex(address + cursor), offset=location.offset,
                    before=before[cursor:cursor + count].hex(), after=after[cursor:cursor + count].hex()))
                cursor += count
    result = dict(schema_version=1, owner=owner, files=[], trustcache_entries=[])
    for path, file in sorted(files.items()):
        code = sorted(file['code_edits'], key=lambda e: e['offset'])
        for previous, following in zip(code, code[1:]):
            if previous['offset'] + len(bytes.fromhex(previous['before'])) > following['offset']:
                raise ValueError('overlapping cache code edits; combine them before planning')
        hash_edits, directories = [], []
        with path.open('rb') as stream:
            for directory in _directories(stream):
                blob = bytearray(directory['blob'])
                pages = {}
                for edit in code:
                    before, after = bytes.fromhex(edit['before']), bytes.fromhex(edit['after'])
                    offset, cursor = edit['offset'], 0
                    if offset + len(before) > directory['code_limit']:
                        raise ValueError('cache edit lies outside signed code coverage')
                    while cursor < len(before):
                        pos = offset + cursor
                        page = pos // directory['page_size']
                        count = min(len(before) - cursor, directory['page_size'] - pos % directory['page_size'])
                        pages.setdefault(page, []).append((pos, before[cursor:cursor + count], after[cursor:cursor + count]))
                        cursor += count
                for page, chunks in sorted(pages.items()):
                    start = page * directory['page_size']
                    size = min(directory['page_size'], directory['code_limit'] - start)
                    old = _read(stream, start, size)
                    slot = directory['hash_offset'] + page * directory['hash_size']
                    original_hash = bytes(blob[slot:slot + directory['hash_size']])
                    if _digest(old, directory['hash_type']) != original_hash:
                        raise ValueError(f'{path.name}: source page/hash mismatch at {start:#x}')
                    updated = bytearray(old)
                    for offset, before, after in chunks:
                        inside = offset - start
                        if updated[inside:inside + len(before)] != before:
                            raise ValueError('overlapping or inconsistent cache page edit')
                        updated[inside:inside + len(before)] = after
                    new_hash = _digest(updated, directory['hash_type'])
                    hash_edits.append(dict(offset=directory['offset'] + slot,
                                           before=original_hash.hex(), after=new_hash.hex()))
                    blob[slot:slot + directory['hash_size']] = new_hash
                original_cdhash = hashlib.new(HASHES[directory['hash_type']][0], directory['blob']).digest()[:20].hex()
                cdhash = hashlib.new(HASHES[directory['hash_type']][0], blob).digest()[:20].hex()
                directories.append(dict(offset=directory['offset'], hash_type=directory['hash_type'],
                    page_size=directory['page_size'], original_cdhash=original_cdhash, cdhash=cdhash))
                result['trustcache_entries'].append(dict(path=file['path'], cdhash=cdhash,
                                                         hash_type=directory['hash_type'], flags=0))
        file['code_edits'], file['hash_edits'], file['directories'] = code, hash_edits, directories
        result['files'].append(file)
    return result


def apply_edits(session, mount, plan):
    """Preflight every range before any write; same-plan retry is idempotent.

    Plans computed separately on the same page must not be applied independently:
    combine their VA edits first so page hashes/cdhashes describe the final bytes.
    """
    paths, writes, checked = {}, [], 0
    total = sum(len(file['code_edits']) + len(file['hash_edits']) for file in plan['files'])
    for file in plan['files']:
        relative = Path(file['path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('invalid cache deployment path')
        target = str(Path(mount) / relative)
        paths[file['path']] = target
        if session.read_range(target, 0x58, 16).hex() != file['uuid']:
            raise ValueError(f'{target}: UUID mismatch')
        for edit in file['code_edits']:
            before, after = bytes.fromhex(edit['before']), bytes.fromhex(edit['after'])
            current = session.read_range(target, edit['offset'], len(before))
            if current not in (before, after):
                raise ValueError(f'{target}+{edit["offset"]:#x}: unexpected bytes; combine overlapping feature plans')
            if current != after:
                writes.append((target, edit['offset'], after))
            checked += 1
            log.progress('核对系统缓存', checked, total, unit='处', scale=0)
        # 页 cdhash 是该页代码的确定函数。代码已被上面的 code_edits 逐字节校验并写到 after，
        # 所以 cdhash 无条件写成 after：重部署到上一轮已改过的缓存时，槽里是上一轮的 cdhash
        # （既非本轮 before 也非 after），但代码一致，哈希就必须等于 after。不校验当前值。
        for edit in file['hash_edits']:
            after = bytes.fromhex(edit['after'])
            if session.read_range(target, edit['offset'], len(after)) != after:
                writes.append((target, edit['offset'], after))
            checked += 1
            log.progress('核对系统缓存', checked, total, unit='处', scale=0)
    for done, (target, offset, after) in enumerate(writes, 1):
        session.write_range(target, offset, after)
        if session.read_range(target, offset, len(after)) != after:
            raise ValueError(f'{target}+{offset:#x}: cache edit readback mismatch')
        log.progress('改写系统缓存', done, len(writes), unit='处', scale=0)
    return dict(files=len(paths), writes=len(writes), trustcache_entries=plan['trustcache_entries'])


def patch_words(paths, sites):
    """paths：改写后的缓存主文件与子文件；按各自映射表把 VA 换成文件偏移。已打过的跳过。
    返回 [(文件, 偏移)]（这次实际改动的位置）。"""
    changed = []
    for va, old, new in sites:
        for path in paths:
            with open(path, "r+b") as f:
                head = f.read(0x20)
                moff, mcnt = struct.unpack_from("<II", head, 0x10)
                f.seek(moff)
                maps = [struct.unpack("<QQQII", f.read(32)) for _ in range(mcnt)]
                hit = next(((a, fo) for a, size, fo, _, _ in maps if a <= va < a + size), None)
                if hit is None:
                    continue
                off = hit[1] + va - hit[0]
                f.seek(off)
                word = struct.unpack("<I", f.read(4))[0]
                if word == new:
                    break
                if word != old:
                    raise ValueError(f"{va:#x} 原指令不符（缓存版本不对）")
                f.seek(off)
                f.write(struct.pack("<I", new))
                changed.append((path, off))
                break
        else:
            raise ValueError(f"{va:#x} 不在缓存映射里")
    return changed
