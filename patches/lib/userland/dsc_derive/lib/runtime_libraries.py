#!/usr/bin/env python3
"""Turn repaired cache images into standalone iOS13 libraries."""
from pathlib import Path
import struct

from runtime_rebase import uleb
from patches.lib.epitaxy import isa

PAGE = 16384
DYLIB_COMMANDS = {0xc, 0x80000018, 0x8000001f, 0x20, 0x80000023}


def align(value):
    return (value + PAGE - 1) & -PAGE


def cstring(data, start):
    return bytes(data[start:data.find(b'\0', start)])


def commands(data, base=0):
    offset = base + 32
    for _ in range(struct.unpack_from('<I', data, base + 16)[0]):
        kind, size = struct.unpack_from('<II', data, offset)
        yield kind, offset, size
        offset += size


def segments(data, base=0):
    result = []
    for kind, offset, _ in commands(data, base):
        if kind != 0x19:
            continue
        name = bytes(data[offset + 8:offset + 24]).rstrip(b'\0').decode()
        vm, size, file, count = struct.unpack_from('<QQQQ', data, offset + 24)
        sections = []
        for index in range(struct.unpack_from('<I', data, offset + 64)[0]):
            position = offset + 72 + index * 80
            label = bytes(data[position:position + 16]).rstrip(b'\0').decode()
            address, length = struct.unpack_from('<QQ', data, position + 32)
            flags = struct.unpack_from('<I', data, position + 64)[0]
            sections.append({'name': label, 'vm': address, 'size': length,
                             'flags': flags, 'command': position})
        result.append({'name': name, 'vm': vm, 'size': size, 'file': file,
                       'filesize': count, 'command': offset, 'sections': sections})
    return result


def read_uleb(data, offset):
    value, shift = 0, 0
    while True:
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
        shift += 7


def read_sleb(data, offset):
    value, shift = 0, 0
    while True:
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            if byte & 64:
                value -= 1 << shift
            return value, offset


def sleb(value):
    result = bytearray()
    while True:
        byte = value & 127
        value >>= 7
        done = (value == 0 and not byte & 64) or (value == -1 and byte & 64)
        result.append(byte if done else byte | 128)
        if done:
            return result


class Export:
    """导出表的一项：other 是再导出的库序号（flags & 8）或选择函数的偏移（flags & 16）。"""
    __slots__ = "name", "flags", "address", "other", "import_name"

    def __init__(self, name, flags, address, other, import_name):
        self.name, self.flags, self.address, self.other, self.import_name = name, flags, address, other, import_name


def exports(data, start, size):
    """按前缀树的次序列出全部导出。"""
    result, stack = [], [(start, b'')]
    while stack and size:
        offset, name = stack.pop()
        length, offset = read_uleb(data, offset)
        after = offset + length
        if after >= start + size:
            raise ValueError('export trie node outside its stream')
        if length:
            flags, offset = read_uleb(data, offset)
            address, other, import_name = 0, 0, b''
            if flags & 8:
                other, offset = read_uleb(data, offset)
                import_name = cstring(data, offset)
            else:
                address, offset = read_uleb(data, offset)
                if flags & 16:
                    other, offset = read_uleb(data, offset)
            result.append(Export(name, flags, address, other, import_name))
        children, offset = [], after + 1
        for _ in range(data[after]):
            label = cstring(data, offset)
            child, offset = read_uleb(data, offset + len(label) + 1)
            children.append((start + child, name + label))
        stack += reversed(children)
    return result


def bindings(data, start, size):
    return list(records(data, start, size))


def records(data, start, size):
    state = {'ordinal': 0, 'symbol': b'', 'flags': 0, 'type': 1,
             'addend': 0, 'segment': 0, 'offset': 0}
    offset = start
    while offset < start + size:
        byte = data[offset]
        offset += 1
        kind, immediate = byte & 240, byte & 15
        if kind == 0:
            state.update(ordinal=0, symbol=b'', flags=0, type=1, addend=0, segment=0, offset=0)
        elif kind == 0x10:
            state['ordinal'] = immediate
        elif kind == 0x20:
            state['ordinal'], offset = read_uleb(data, offset)
        elif kind == 0x30:
            state['ordinal'] = immediate - 16 if immediate & 8 else immediate
        elif kind == 0x40:
            state['symbol'] = cstring(data, offset)
            state['flags'] = immediate
            offset += len(state['symbol']) + 1
        elif kind == 0x50:
            state['type'] = immediate
        elif kind == 0x60:
            state['addend'], offset = read_sleb(data, offset)
        elif kind == 0x70:
            state['segment'] = immediate
            state['offset'], offset = read_uleb(data, offset)
        elif kind == 0x80:
            delta, offset = read_uleb(data, offset)
            if delta & (1 << 63):
                delta -= 1 << 64
            state['offset'] += delta
        elif kind in (0x90, 0xa0, 0xb0):
            yield dict(state)
            if kind == 0xa0:
                delta, offset = read_uleb(data, offset)
                if delta & (1 << 63):
                    delta -= 1 << 64
            else:
                delta = immediate * 8 if kind == 0xb0 else 0
            state['offset'] += delta + 8
        elif kind == 0xc0:
            count, offset = read_uleb(data, offset)
            skip, offset = read_uleb(data, offset)
            for _ in range(count):
                yield dict(state)
                state['offset'] += skip + 8
        else:
            raise ValueError(f'Unsupported bind opcode {kind:#x}')


def encode_bindings(records, weak=False):
    result = bytearray()
    for record in records:
        ordinal = record['ordinal']
        if not weak:
            if ordinal <= 0:
                result.append(0x30 | (ordinal & 15))
            elif ordinal < 16:
                result.append(0x10 | ordinal)
            else:
                result.append(0x20)
                result.extend(uleb(ordinal))
        result.append(0x40 | record['flags'])
        result.extend(record['symbol'] + b'\0')
        result.append(0x50 | record['type'])
        result.append(0x60)
        result.extend(sleb(record['addend']))
        result.append(0x70 | record['segment'])
        result.extend(uleb(record['offset']))
        result.append(0x90)
    result.append(0)
    return result


def follow_moved(records, root, source_cache, target_cache):
    """依赖库原来自己导出的符号，目标系统搬去了别的库：绑定改指新库，返回要补的依赖路径。"""
    lost = {}
    for record in records:
        if not 0 < record['ordinal'] <= len(root.dependencies):
            continue
        path, name = root.dependencies[record['ordinal'] - 1], record['symbol']
        if (path in source_cache.images and path in target_cache.images
                and name in source_cache.images[path].exports and name not in target_cache.images[path].exports):
            lost.setdefault(name, []).append(record)
    if not lost:
        return []
    homes = {}
    for path, image in target_cache.images.items():
        if found := lost.keys() & image.exports.keys():
            homes[path] = found
    added = []
    while lost and homes:
        path = max(homes, key=lambda item: len(homes[item] & lost.keys()))     # 同名多处时取搬得最全的那个库
        names = homes.pop(path) & lost.keys()
        if not names:
            break
        if path in root.dependencies:
            ordinal = root.dependencies.index(path) + 1
        else:
            added.append(path)
            ordinal = len(root.dependencies) + len(added)
        for name in names:
            for record in lost.pop(name):
                record['ordinal'] = ordinal
    return added


def add_dependencies(data, paths):
    """在加载命令后的空隙里补 LC_LOAD_DYLIB（排在最后，原有序号不变）。"""
    count, size = struct.unpack_from('<II', data, 16)
    room = min(v['vm'] - s['vm'] for s in segments(data) if s['name'] == '__TEXT' for v in s['sections'])
    for path in paths:
        name = path.encode() + b'\0'
        length = 24 + len(name) + (-len(name)) % 8
        if 32 + size + length > room:
            raise ValueError(f'加载命令后面放不下新依赖 {path}')
        struct.pack_into('<6I', data, 32 + size, 0xC, length, 24, 2, 0x10000, 0x10000)
        data[32 + size + 24:32 + size + length] = name.ljust(length - 24, b'\0')
        count, size = count + 1, size + length
    struct.pack_into('<II', data, 16, count, size)


def rebuild(source, destination, source_cache, target_cache, image_path, skip_sections=(), nearest_export=False, numbers=()):
    """skip_sections: [(segment, section)] 不做"像缓存地址就当指针"的扫描（如编在 __data 里的固件）。
    nearest_export: 源/目标 cache 版本不同时，非导出地址按源镜像里最近的前导导出 + 小偏移绑定（目标要有同名导出），
    不再按节内偏移套目标布局（只有同版本 cache 才成立）。
    numbers: 恰好落在缓存地址范围里的普通数值，不当指针。三者默认关闭，旧产物不变。"""
    original = bytearray(Path(source).read_bytes())
    old = segments(original)
    dyld = next(position for kind, position, _ in commands(original) if kind == 0x80000022)
    export_start, export_size = struct.unpack_from('<II', original, dyld + 40)
    export_data = original[export_start:export_start + export_size]
    bind_records, weak_records = [], []
    for field in (16, 32):
        start, size = struct.unpack_from('<II', original, dyld + field)
        bind_records.extend(bindings(original, start, size))
    start, size = struct.unpack_from('<II', original, dyld + 24)
    weak_records = bindings(original, start, size)
    bound = {(r['segment'], r['offset']) for r in bind_records + weak_records}
    root = source_cache.images[image_path]
    string_pool = bytearray()
    string_addresses = {}
    extra = next((s for s in old if s['name'] == '__EXTRA_OBJC'), None)
    if extra is None:          # 无 ObjC 的镜像（如 libLLVM）：抽取结果没有附加段，镜像外字符串无处可放
        extra, extra_index = {'vm': -1, 'size': 0, 'filesize': 0, 'file': 0}, -1
    else:
        extra_index = old.index(extra)
    extra_original_size = extra['filesize']
    additional = []
    unresolved = []
    for index, segment in enumerate(old):
        if segment['name'] in ('__TEXT', '__LINKEDIT'):
            continue
        skipped = [(v['vm'] - segment['vm'], v['vm'] - segment['vm'] + v['size']) for v in segment['sections']
                   if (segment['name'], v['name']) in skip_sections]
        for offset in range(0, segment['filesize'] - 7, 8):
            if any(lo <= offset < hi for lo, hi in skipped):
                continue
            position = segment['file'] + offset
            value = struct.unpack_from('<Q', original, position)[0]
            if value in numbers or (index, offset) in bound or any(s['vm'] <= value < s['vm'] + s['size'] for s in old if s['name'] != '__LINKEDIT'):
                continue
            if text := source_cache.string_at(value):
                if value not in string_addresses:
                    if extra_index < 0:
                        raise ValueError(f"{image_path} 引用镜像外字符串 {value:#x}，但没有 __EXTRA_OBJC 段可放")
                    string_addresses[value] = extra['vm'] + extra_original_size + len(string_pool)
                    string_pool.extend(text)
                struct.pack_into('<Q', original, position, string_addresses[value])
                continue
            location = source_cache.section_at(value)
            if location is None:
                continue
            image, key = location
            matching = [(name, address) for name, address in image.exports.items() if address == value]
            near = None
            if nearest_export and not matching and image.path in target_cache.images:
                below = [(name, address) for name, address in image.exports.items()
                         if address <= value and source_cache.section_at(address) == location]
                if below:
                    name, anchor = max(below, key=lambda row: row[1])
                    if name in target_cache.images[image.path].exports:
                        near = (name, value - anchor)
            if near is not None:
                name, addend = near
            elif nearest_export and not matching:
                unresolved.append((index, offset, value, image.path, key))      # 跨版本不能按节内偏移套
                continue
            elif image.path in target_cache.images:
                target = target_cache.images[image.path]
                if matching:
                    name, _ = matching[0]
                    addend = 0
                else:
                    section = image.sections[key]
                    target_section = target.sections.get(key)
                    if target_section is None or value - section['vm'] >= target_section['size']:
                        unresolved.append((index, offset, value, image.path, key))
                        continue
                    candidates = [(name, address) for name, address in target.exports.items()
                                  if name.startswith(b'_') and address > 0x180000000]
                    name, anchor = candidates[0]
                    addend = target_section['vm'] + value - section['vm'] - anchor
            elif image.exports:
                name, anchor = matching[0] if matching else next(iter(image.exports.items()))
                addend = value - anchor
            else:
                unresolved.append((index, offset, value, image.path, key))
                continue
            ordinal = root.dependencies.index(image.path) + 1 if image.path in root.dependencies else -2
            additional.append({'ordinal': ordinal, 'symbol': name, 'flags': 0, 'type': 1,
                               'addend': addend, 'segment': index, 'offset': offset})
    moved = follow_moved(bind_records, root, source_cache, target_cache)
    bind_records.extend(additional)
    extra_data = original[extra['file']:extra['file'] + extra_original_size] + string_pool
    extra['filesize'] = len(extra_data)
    extra['size'] = align(len(extra_data))
    base = next(s['vm'] for s in old if s['name'] == '__TEXT')
    extra_relative = extra['vm'] - base
    earlier_end = max(s['vm'] - base + s['size'] for s in old
                      if s['name'] not in ('__LINKEDIT', '__EXTRA_OBJC'))
    extra_new_vm = align(earlier_end)
    extra_shift = extra_new_vm - extra_relative if extra_index >= 0 else 0

    def move(address):
        if extra['vm'] <= address < extra['vm'] + extra['size']:
            return address - base + extra_shift
        return address - base

    output, new, rebases = bytearray(), [], []
    for index, segment in enumerate(old):
        relative = move(segment['vm'])
        vm = relative & -PAGE
        prefix = relative - vm
        start = align(len(output))
        output.extend(bytes(start - len(output)))
        payload = extra_data if index == extra_index else original[segment['file']:segment['file'] + segment['filesize']]
        output.extend(bytes(prefix))
        output.extend(payload)
        size = prefix + segment['filesize']
        vm_size = align(prefix + segment['size'])
        protection = struct.unpack_from('<I', original, segment['command'] + 60)[0]
        if protection & 4:
            output.extend(bytes(vm_size - size))
            size = vm_size
        new.append({'vm': vm, 'size': vm_size, 'file': start,
                    'filesize': size, 'prefix': prefix, 'old': segment})
    for index, entry in enumerate(new):
        segment = entry['old']
        command = segment['command']
        struct.pack_into('<QQQQ', output, command + 24, entry['vm'], entry['size'], entry['file'], entry['filesize'])
        for section in segment['sections']:
            position = section['command']
            struct.pack_into('<Q', output, position + 32, move(section['vm']))
            if section['flags'] & 255 not in (1, 0xc, 0x12):
                section_file = entry['file'] + entry['prefix'] + section['vm'] - segment['vm']
                struct.pack_into('<I', output, position + 48, section_file)
            if section['name'] == '__objc_imageinfo':
                position = entry['file'] + entry['prefix'] + section['vm'] - segment['vm'] + 4
                flags = struct.unpack_from('<I', output, position)[0]
                struct.pack_into('<I', output, position, flags & ~8)
        if segment['name'] in ('__TEXT', '__LINKEDIT'):
            continue
        for offset in range(0, segment['filesize'] - 7, 8):
            position = entry['file'] + entry['prefix'] + offset
            value = struct.unpack_from('<Q', output, position)[0]
            low = value & 0x00FFFFFFFFFFFFFF
            if any(s['vm'] <= value < s['vm'] + s['size'] for s in old if s['name'] != '__LINKEDIT'):
                struct.pack_into('<Q', output, position, move(value))
                rebases.append((index, offset + entry['prefix']))
            elif value & 0x8000000000000000 and any(s['vm'] <= low < s['vm'] + s['size'] for s in old if s['name'] != '__LINKEDIT'):
                # Swift _StringObject 等缓存预烤的带标志绝对指针：平移低 56 位、保留高字节并登记 rebase。
                struct.pack_into('<Q', output, position, (value & 0xFF00000000000000) | move(low))
                rebases.append((index, offset + entry['prefix']))
    for record in bind_records + weak_records:
        record['offset'] += new[record['segment']]['prefix']
    rebase_data = bytearray(b'\x11')
    for index, offset in rebases:
        rebase_data.append(0x20 | index)
        rebase_data.extend(uleb(offset))
        rebase_data.append(0x51)
    rebase_data.append(0)

    def file_position(offset):
        if not offset:
            return 0
        ordered = sorted(new, key=lambda entry: entry['old']['name'] != '__LINKEDIT')
        for entry in ordered:
            segment = entry['old']
            if segment['file'] <= offset < segment['file'] + segment['filesize']:
                return entry['file'] + entry['prefix'] + offset - segment['file']
        raise ValueError(f'File offset outside segments: {offset:#x}')

    for kind, position, _ in commands(output):
        fields = []
        if kind == 2:
            fields = [8, 16]
        elif kind == 0xb:
            fields = [32, 40, 48, 56, 64, 72]
        elif kind in (0x1d, 0x1e, 0x26, 0x29, 0x2b, 0x2e, 0x80000033):
            fields = [8]
        elif kind == 0x80000022:
            fields = [40]
        for field in fields:
            value = struct.unpack_from('<I', output, position + field)[0]
            struct.pack_into('<I', output, position + field, file_position(value))
    symtab = next((position for kind, position, _ in commands(output) if kind == 2), None)
    if symtab is not None:
        start, count = struct.unpack_from('<II', output, symtab + 8)
        for index in range(count):
            position = start + index * 16
            value = struct.unpack_from('<Q', output, position + 8)[0]
            if output[position + 4] & 14 == 14 and any(s['vm'] <= value < s['vm'] + s['size'] for s in old):
                struct.pack_into('<Q', output, position + 8, move(value))
    fields = []
    for payload in (rebase_data, encode_bindings(bind_records), encode_bindings(weak_records, True)):
        output.extend(bytes((-len(output)) % 8))
        fields.extend((len(output), len(payload)))
        output.extend(payload)
    struct.pack_into('<8I', output, dyld + 8, *fields, 0, 0)
    output.extend(bytes((-len(output)) % 8))
    struct.pack_into('<II', output, dyld + 40, len(output), len(export_data))
    output.extend(export_data)
    linkedit = next(entry for entry in new if entry['old']['name'] == '__LINKEDIT')
    size = len(output) - linkedit['file']
    struct.pack_into('<Q', output, linkedit['old']['command'] + 32, align(size))
    struct.pack_into('<Q', output, linkedit['old']['command'] + 48, size)
    flags = struct.unpack_from('<I', output, 24)[0]
    struct.pack_into('<I', output, 24, flags & ~0x80000000)
    if extra_shift:
        from compact_libraries import adrps
        for entry in new:
            for section in entry['old']['sections']:
                if section['name'] not in ('__text', '__stubs', '__stub_helper'):
                    continue
                start = entry['file'] + entry['prefix'] + section['vm'] - entry['old']['vm']
                for address, opcode in adrps(output, start, section['size'], section['vm']):
                    target = isa.adr_target(opcode, address)
                    if extra['vm'] <= target < extra['vm'] + extra['size']:
                        struct.pack_into('<I', output, start + address - section['vm'],
                                         isa.set_adr(opcode, address - base, target - base + extra_shift))
    add_dependencies(output, moved)
    Path(destination).write_bytes(output)
    return {'moved_to': moved, 'rebase_slots': len(rebases), 'eager_bindings': len(bind_records),
            'copied_strings': len(string_addresses), 'additional_bindings': len(additional),
            'unresolved': unresolved, 'size': len(output)}
