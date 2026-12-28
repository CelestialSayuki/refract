"""分段预链接内核里的 kext：符号和地址归属（KC）、它引用了哪些外部地址（imports）、这些地址在新内核里是哪儿（Resolver）。只读。"""
from bisect import bisect_right
from collections import Counter, defaultdict
from copy import copy
from functools import cached_property
import struct

import numpy as np

from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy import isa

KERNEL = "kernel"
EXEC = 4
CODE_TIERS = (0x100, 0x80, 0x40, 0x20, 0x10)


class KC:
    """A Kernel plus symbol identity and an address -> owner map."""

    def __init__(self, path, base=None):
        """base：同一个内核搬进新 kext 之前的 KC，内核自己的符号表没变，沿用。"""
        self.k = path if isinstance(path, Kernel) else Kernel(path)
        if base:
            self.name_to_addr, self.addr_to_names, self._sorted_syms = base.name_to_addr, base.addr_to_names, base._sorted_syms
        else:
            self.name_to_addr, self.addr_to_names = self._symtab()
            self._sorted_syms = sorted(self.addr_to_names)
        self._slots = None

    def patched(self, data):
        """只改了代码字节的副本：plist、段、符号都沿用。"""
        kc, k = copy(self), copy(self.k)
        k.data, kc.k = data, k
        return kc

    # symbols -----------------------------------------------------------
    def _symtab(self):
        name_to_addr, addr_to_names = {}, defaultdict(list)
        for cmd, raw in self.k.commands():
            if cmd != 2:
                continue
            symoff, nsyms, stroff, strsize = struct.unpack_from("<IIII", raw, 8)
            strings = self.k.data[stroff:stroff + strsize]
            for i in range(nsyms):
                strx, ntype, nsect, _, value = struct.unpack_from(
                    "<IBBHQ", self.k.data, symoff + 16 * i)
                if ntype & 0xe0 or (ntype & 0x0e) != 0x0e or not value:
                    continue  # stab / undefined / absolute
                name = strings[strx:strings.index(b"\0", strx)].decode()
                name_to_addr.setdefault(name, value)
                addr_to_names[value].append(name)
        return name_to_addr, dict(addr_to_names)

    def names_at(self, va):
        return self.addr_to_names.get(va, [])

    def symbol_containing(self, va, window=0x4000):
        """Nearest preceding exported symbol (+offset) - data/vtable interior pointers."""
        i = bisect_right(self._sorted_syms, va) - 1
        if i < 0 or va - self._sorted_syms[i] > window:
            return None
        base = self._sorted_syms[i]
        return self.addr_to_names[base][0], va - base

    # owners ------------------------------------------------------------
    @cached_property
    def _owners(self):
        spans = []
        for s in self.k.segs:
            if s["vs"] and not s["name"].startswith(("__PRELINK", "__PLK", "__LINKINFO")):
                spans.append((s["vm"], s["vm"] + s["vs"], KERNEL, s["name"], s["prot"]))
        for bundle, info in self.k.kexts.items():
            if "_PrelinkExecutableLoadAddr" not in info or "_PrelinkInterfaceUUID" in info:
                continue
            for s in self.k.ksegments(bundle):
                if s["vs"]:
                    spans.append((s["vm"], s["vm"] + s["vs"], bundle, s["name"], s["prot"]))
        spans.sort()
        self._span_starts = [s[0] for s in spans]
        return spans

    def owner(self, va):
        """(owner, segment, prot) with owner = 'kernel' or a bundle id; None if unmapped."""
        owners = self._owners
        i = bisect_right(self._span_starts, va) - 1
        if i >= 0 and va < owners[i][1]:
            return owners[i][2:]
        return None

    @staticmethod
    def is_code(segment, prot):
        # kext __TEXT headers carry initprot r-x too; only *_EXEC / __KLD hold code
        return bool(prot & EXEC) and segment != "__TEXT"

    def exec_ranges(self, owner):
        return [(lo, hi) for lo, hi, o, seg, prot in self._owners
                if o == owner and self.is_code(seg, prot)]

    def slots(self):
        """升序的指针槽数组。"""
        if self._slots is None:
            self._slots = np.sort(self.k.slot_array(), kind="stable")      # 前后几次搬运各追加一段，本来就大致有序
        return self._slots


# ---------------------------------------------------------------- imports

def ldst_shift(y):
    """ldr/str (unsigned offset) 的 imm12 缩放位移：128 位 SIMD（V=1, size=0, opc 高位=1）是 4，其余 = size。"""
    if (y >> 26) & 1 and not (y >> 30) & 3 and (y >> 23) & 1:
        return 4
    return (y >> 30) & 3


def _own_ranges(kc, bundle):
    return [(s["vm"], s["vm"] + s["vs"], s) for s in kc.k.ksegments(bundle) if s["vs"]]


def _section_of(own, va):
    for lo, hi, seg in own:
        if lo <= va < hi:
            for sec in seg["sections"]:
                if sec["addr"] <= va < sec["addr"] + max(sec["size"], 1):
                    return seg["name"] + "," + sec["name"]
            return seg["name"]
    return None


def imports(kc, bundle):
    """All kext-external references, grouped by external donor address.

    Returns dict(address -> dict(kind, owner, segment, refs=[(site, section)], ...)) plus
    a summary under key None-free ``stats``.  Reference kinds:
      slot   8-byte pointer in the kext's KASLR slot table (GOT, vtable slots, data)
      branch direct b/bl leaving the kext's own segments
      adrp   adrp+add/ldr/str pair addressing outside the kext
    """
    own = _own_ranges(kc, bundle)

    def inside(va):
        return any(lo <= va < hi for lo, hi, _ in own)

    ext = {}

    def note(target, kind, site, section):
        e = ext.setdefault(target, dict(address=target, kinds=Counter(), refs=[]))
        e["kinds"][kind] += 1
        e["refs"].append((kind, site, section))

    slots = kc.slots()
    stats = Counter()
    for lo, hi, seg in own:
        for site in slots[slice(*np.searchsorted(slots, np.array([lo, hi], np.uint64)))].tolist():
            ptr = struct.unpack("<Q", kc.k.read(site, 8))[0]
            if inside(ptr):
                stats["slot_internal"] += 1
            else:
                stats["slot_external"] += 1
                note(ptr, "slot", site, _section_of(own, site))
    for lo, hi, seg in own:
        if not KC.is_code(seg["name"], seg["prot"]):
            continue
        stubs = [(sec["addr"], sec["addr"] + sec["size"]) for sec in seg["sections"]
                 if sec["name"].endswith("stubs")]
        words = np.frombuffer(kc.k.read(lo, seg["fs"] & ~3), dtype="<u4")
        for idx, target in zip(*(x.tolist() for x in isa.branches(words, lo))):
            site = lo + 4 * idx
            if inside(target):
                stats["branch_internal"] += 1
            else:
                stats["branch_external"] += 1
                note(target, "branch", site, _section_of(own, site))
        # adrp + add/ldr/str through the same register (nearby window)
        for idx, page in zip(*(x.tolist() for x in isa.adrps(words, lo))):
            site, rd = lo + 4 * idx, int(words[idx]) & 31
            target = None
            for j in range(idx + 1, min(idx + 6, len(words))):
                y = int(words[j])
                if (y >> 5) & 31 == rd and (y & 0x7f800000) in (0x11000000, 0x51000000):
                    off = ((y >> 10) & 0xfff) << (12 if (y >> 22) & 1 else 0)
                    target = page + off if (y & 0x40000000) == 0 else page - off
                    break
                if (y >> 5) & 31 == rd and (y & 0x3b000000) == 0x39000000:
                    target = page + (((y >> 10) & 0xfff) << ldst_shift(y))
                    break
                if y & 31 == rd and (y & 0x1f000000) != 0x08000000:
                    break
            if target is None:
                stats["adrp_unpaired"] += 1
            elif inside(target):
                stats["adrp_internal"] += 1
            else:
                stats["adrp_external"] += 1
                note(target, "adrp", site, _section_of(own, site))
    # stubs live in the kext (internal bl targets); their GOT slot is the real import
    return ext, dict(stats)


# ---------------------------------------------------------------- masking

def mask_words(words, loose=False):
    """Zero position-dependent fields of a uint32 array (vectorised).

    strict: pc-relative branches/adrp/literal loads + add/ldr/str immediates fed by
            an adrp within the previous 4 instructions (page offsets differ per build).
    loose : additionally every add/sub immediate and ld/st unsigned offset.
    """
    w = words.astype("<u4").copy()
    out = w.copy()
    out[(w >> 26) == 0b000101] &= np.uint32(0xfc000000)          # b
    out[(w >> 26) == 0b100101] &= np.uint32(0xfc000000)          # bl
    page = (w & 0x9f000000) == 0x90000000                        # adrp
    isr = (w & 0x9f000000) == 0x10000000                         # adr
    out[page | isr] &= ~np.uint32((3 << 29) | (0x7ffff << 5))
    cond = (w & 0xff000010) == 0x54000000
    out[cond] &= ~np.uint32(0x7ffff << 5)
    cb = (w & 0x7e000000) == 0x34000000
    out[cb] &= ~np.uint32(0x7ffff << 5)
    tb = (w & 0x7e000000) == 0x36000000
    out[tb] &= ~np.uint32(0x3fff << 5)
    lit = (w & 0x3b000000) == 0x18000000
    out[lit] &= ~np.uint32(0x7ffff << 5)
    addimm = (w & 0x7f800000) == 0x11000000
    lduimm = (w & 0x3b000000) == 0x39000000
    cand = addimm | lduimm
    rd_adrp = w & 31
    rn = (w >> 5) & 31
    fed = np.zeros(len(w), dtype=bool)
    for k in range(1, 5):
        fed[k:] |= page[:-k] & (rd_adrp[:-k] == rn[k:]) & cand[k:]
    sel = cand if loose else fed
    out[sel] &= ~np.uint32(0xfff << 10)
    return out


def _function_length(raw):
    for i in range(0, len(raw) - 3, 4):
        w = struct.unpack_from("<I", raw, i)[0]
        if w in (0xd65f03c0, 0xd65f0fff) or (w & 0xfffffc1f) == 0xd61f0000 or (w >> 26) == 0b000101:
            return i + 4  # ret / br / unconditional b ends the first block
    return len(raw)


class CodeIndex:
    """Masked executable bytes of one owner in one KC, searchable by signature."""

    def __init__(self, kc, owner):
        self.kc, self.owner = kc, owner
        self.chunks = []
        for lo, hi in kc.exec_ranges(owner):
            raw = kc.k.read(lo, hi - lo)
            raw = raw[:len(raw) & ~3]
            words = np.frombuffer(raw, dtype="<u4")
            self.chunks.append((lo, mask_words(words).tobytes(),
                                mask_words(words, loose=True).tobytes()))

    def find(self, sig, loose):
        hits = []
        for lo, strict, lax in self.chunks:
            blob = lax if loose else strict
            start = 0
            while True:
                i = blob.find(sig, start)
                if i < 0:
                    break
                if i % 4 == 0:
                    hits.append(lo + i)
                start = i + 1
        return hits


# ---------------------------------------------------------------- xrefs

class RefIndex:
    """adrp+add / adrp+ldr/str / b / bl references inside one owner's code.

    by_site[site] = target ; by_target[target] = [site, ...].  ``site`` is the adrp (or the
    b/bl) address; only the first add/ldr/str that consumes the adrp register is followed.
    """

    def __init__(self, kc, owner):
        self.by_site, self.by_target = {}, defaultdict(list)
        for lo, hi in kc.exec_ranges(owner):
            raw = kc.k.read(lo, hi - lo)
            words = np.frombuffer(raw[:len(raw) & ~3], dtype="<u4")
            for idx, target in zip(*(x.tolist() for x in isa.branches(words, lo))):
                self._add(lo + 4 * idx, target)
            for idx, page in zip(*(x.tolist() for x in isa.adrps(words, lo))):
                site, rd = lo + 4 * idx, int(words[idx]) & 31
                for j in range(idx + 1, min(idx + 6, len(words))):
                    y = int(words[j])
                    if (y >> 5) & 31 == rd and (y & 0x7f800000) == 0x11000000:
                        self._add(site, page + (((y >> 10) & 0xfff) << (12 if (y >> 22) & 1 else 0)))
                        break
                    if (y >> 5) & 31 == rd and (y & 0x3b000000) == 0x39000000:
                        self._add(site, page + (((y >> 10) & 0xfff) << ldst_shift(y)))
                        break
                    if y & 31 == rd and (y & 0x1f000000) != 0x08000000:
                        break

    def _add(self, site, target):
        self.by_site[site] = target
        self.by_target[target].append(site)


# ---------------------------------------------------------------- resolver

class Resolver:
    """Map donor addresses outside a kext to the target KC.

    Order of evidence (``method`` in the result):
      symbol       exact exported-symbol identity (LC_SYMTAB of both KCs)
      symbol+off   data pointer inside an exported symbol (vtable / metaclass interior)
      code-sig     masked bytes of the function, searched only in the *same owner*
                   (kernel, or the same bundle id in the target); unique hit required
      xref         a code site in the owner that references the address (adrp+add, bl) is
                   located in the target by a masked window; the target instruction there
                   is decoded (works for unnamed data and byte-identical tiny functions)
    ``target is None`` means unresolved; ``note`` says why.
    """

    def __init__(self, donor, target):
        self.d, self.t = donor, target
        self._index, self._refs, self._memo = {}, {}, {}

    def index(self, owner):
        if owner not in self._index:
            self._index[owner] = (CodeIndex(self.t, owner)
                                  if owner == KERNEL or owner in self.t.k.kexts else None)
        return self._index[owner]

    def refs(self, kc, owner):
        key = (id(kc), owner)
        if key not in self._refs:
            self._refs[key] = RefIndex(kc, owner)
        return self._refs[key]

    def resolve(self, va):
        if va not in self._memo:
            self._memo[va] = self._resolve(va)
        return dict(self._memo[va])

    def _resolve(self, va):
        own = self.d.owner(va)
        if own is None:
            return dict(method="none", target=None, note="address is not mapped by any donor image")
        owner, segment, prot = own
        if owner != KERNEL and owner not in self.t.k.kexts:
            return dict(method="none", target=None, owner=owner, segment=segment,
                        note="owning kext is absent from the target KC")
        base = dict(owner=owner, segment=segment, code=KC.is_code(segment, prot))
        names = self.d.names_at(va)
        for name in names:
            if name in self.t.name_to_addr:
                return dict(base, method="symbol", target=self.t.name_to_addr[name], name=name)
        if not base["code"]:
            hit = self.d.symbol_containing(va)
            if hit and hit[0] in self.t.name_to_addr:
                return dict(base, method="symbol+off", target=self.t.name_to_addr[hit[0]] + hit[1],
                            name="%s+%#x" % hit)
        result = self._by_code(va, base) if base["code"] else dict(base, method="none", target=None)
        if result["target"] is None:
            x = self._by_xref(va, base)
            if x["target"] is not None:
                return x
            if result["method"] == "none":
                result = dict(result, note=x.get("note") or result.get("note"))
        if names and result["target"] is None:
            result["note"] = "symbol %s absent in target; %s" % (names[0], result.get("note") or "")
        return result

    # masked bytes ------------------------------------------------------
    def _by_code(self, va, base):
        index = self.index(base["owner"])
        if index is None:
            return dict(base, method="none", target=None, note="no target code for owner")
        raw = self.d.k.read(va, min(0x100, self._room(va)))
        span = _function_length(raw)
        words = np.frombuffer(raw[:len(raw) & ~3], dtype="<u4")
        ambiguous = None
        for loose in (False, True):
            masked = mask_words(words, loose=loose).tobytes()
            for size in CODE_TIERS:
                size = min(size, max(span, 8), len(masked))
                hits = index.find(masked[:size], loose)
                if len(hits) == 1:
                    return dict(base, method="code-sig" + ("-loose" if loose else ""),
                                target=hits[0], sig_bytes=size,
                                note=None if size >= 0x24 else "short signature: verify")
                if len(hits) > 1:
                    ambiguous = ambiguous or dict(base, method="ambiguous", target=None, sig_bytes=size,
                                                  candidates=hits, count=len(hits),
                                                  note="%d identical masked candidates" % len(hits))
                    break
        return ambiguous or dict(base, method="none", target=None, note="no signature match")

    def _room(self, va):
        for s in self.d.k.segs:
            if s["vm"] <= va < s["vm"] + s["fs"]:
                return s["vm"] + s["fs"] - va
        return 0x100

    # xref transfer -----------------------------------------------------
    def _by_xref(self, va, base, half=(0x30, 0x60, 0xc0)):
        owner = base["owner"]
        index = self.index(owner)
        if index is None:
            return dict(base, method="none", target=None, note="no target code for owner")
        d_refs, t_refs = self.refs(self.d, owner), self.refs(self.t, owner)
        sites = d_refs.by_target.get(va, [])
        if not sites:
            return dict(base, method="none", target=None, note="no code xref in owner")
        votes = Counter()
        for site in sites[:12]:
            lo_hi = next(((lo, hi) for lo, hi in self.d.exec_ranges(owner) if lo <= site < hi), None)
            for h in half:
                start, end = max(lo_hi[0], site - h), min(lo_hi[1], site + h + 4)
                raw = self.d.k.read(start, end - start)
                sig = mask_words(np.frombuffer(raw, dtype="<u4"), loose=True).tobytes()
                hits = index.find(sig, True)
                if len(hits) == 1:
                    t = t_refs.by_site.get(hits[0] + (site - start))
                    if t is not None:
                        votes[t] += 1
                    break
                if not hits:
                    continue
        if not votes:
            return dict(base, method="none", target=None, note="xref windows not unique in target")
        (best, n), = votes.most_common(1)
        if len(votes) > 1:
            return dict(base, method="ambiguous", target=None, candidates=sorted(votes),
                        note="xref votes disagree %s" % dict(votes))
        return dict(base, method="xref", target=best, votes=n)
