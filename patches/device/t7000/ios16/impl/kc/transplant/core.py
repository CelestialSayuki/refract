"""Offline kext-transplant analysis for the tvOS 16.6 J42d kernelcache.

Pure analysis; never writes a kernelcache and never touches a device.

Three questions are answered for a donor kext (any classic split prelinked KC):

  imports()   which pointers/branches leave the kext (GOT, vtable inheritance,
              data pointers into the kernel/other kexts, direct b/bl, adrp refs)
  Resolver    where does each external donor address live in the target KC
              (exact symbol identity -> masked function bytes in the same owner)
  capacity()  how much zero padding the target offers per prelink host

Donor/target may be fat-wrapped single-arch Mach-O (img4 -o output of iPhone
KCs); a thin copy is cached next to ``cache_dir``.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
import re
import struct
import tempfile

import numpy as np

from patches.lib.kernel import Kernel

KERNEL = "kernel"
EXEC = 4
CODE_TIERS = (0x100, 0x80, 0x40, 0x20, 0x10)


# ---------------------------------------------------------------- loading

def open_kernel(path, cache_dir=None):
    """Kernel() that accepts a one-arch fat wrapper (writes a thin copy once)."""
    path = Path(path)
    with path.open("rb") as stream:
        head = stream.read(0x20)
    if head[:4] != b"\xca\xfe\xba\xbe":
        return Kernel(path)
    arches = struct.unpack(">I", head[4:8])[0]
    if arches != 1:
        raise ValueError("fat KC with several architectures")
    cputype, _, offset, size, _ = struct.unpack(">iiIII", head[8:28])
    cache = Path(cache_dir or tempfile.gettempdir())
    cache.mkdir(parents=True, exist_ok=True)
    thin = cache / (path.stem + ".thin")
    if not thin.exists() or thin.stat().st_size != size:
        thin.write_bytes(path.read_bytes()[offset:offset + size])
    return Kernel(thin)


class KC:
    """A Kernel plus symbol identity and an address -> owner map."""

    def __init__(self, path, cache_dir=None):
        self.k = path if isinstance(path, Kernel) else open_kernel(path, cache_dir)
        self.name_to_addr, self.addr_to_names = self._symtab()
        self._sorted_syms = sorted(self.addr_to_names)
        self._owners = self._owner_map()
        self._slots = None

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
    def _owner_map(self):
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
        i = bisect_right(self._span_starts, va) - 1
        if i >= 0 and va < self._owners[i][1]:
            return self._owners[i][2:]
        return None

    @staticmethod
    def is_code(segment, prot):
        # kext __TEXT headers carry initprot r-x too; only *_EXEC / __KLD hold code
        return bool(prot & EXEC) and segment != "__TEXT"

    def exec_ranges(self, owner):
        return [(lo, hi) for lo, hi, o, seg, prot in self._owners
                if o == owner and self.is_code(seg, prot)]

    def slots(self):
        if self._slots is None:
            self._slots = sorted(self.k.slide_slots())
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
        for i in range(bisect_right(slots, lo - 1), len(slots)):
            site = slots[i]
            if site >= hi:
                break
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
        pcs = lo + 4 * np.arange(len(words), dtype=np.uint64)
        is_b = ((words & 0x7c000000) == 0x14000000)
        for idx in np.nonzero(is_b)[0]:
            w = int(words[idx])
            imm = w & 0x3ffffff
            imm -= (1 << 26) if imm >> 25 else 0
            site = int(pcs[idx])
            target = (site + imm * 4) & ((1 << 64) - 1)
            if inside(target):
                stats["branch_internal"] += 1
            else:
                stats["branch_external"] += 1
                note(target, "branch", site, _section_of(own, site))
        # adrp + add/ldr/str through the same register (nearby window)
        adrp = np.nonzero((words & 0x9f000000) == 0x90000000)[0]
        for idx in adrp:
            w = int(words[idx])
            immv = (((w >> 5) & 0x7ffff) << 2) | ((w >> 29) & 3)
            immv -= (1 << 21) if immv >> 20 else 0
            site = int(pcs[idx])
            page = ((site & ~0xfff) + (immv << 12)) & ((1 << 64) - 1)
            rd = w & 31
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
    isa = (w & 0x9f000000) == 0x90000000                         # adrp
    isr = (w & 0x9f000000) == 0x10000000                         # adr
    out[isa | isr] &= ~np.uint32((3 << 29) | (0x7ffff << 5))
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
        fed[k:] |= isa[:-k] & (rd_adrp[:-k] == rn[k:]) & cand[k:]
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
        mask = (1 << 64) - 1
        for lo, hi in kc.exec_ranges(owner):
            raw = kc.k.read(lo, hi - lo)
            words = np.frombuffer(raw[:len(raw) & ~3], dtype="<u4")
            for idx in np.nonzero((words & 0x7c000000) == 0x14000000)[0]:
                w = int(words[idx])
                imm = w & 0x3ffffff
                imm -= (1 << 26) if imm >> 25 else 0
                site = lo + 4 * int(idx)
                self._add(site, (site + imm * 4) & mask)
            for idx in np.nonzero((words & 0x9f000000) == 0x90000000)[0]:
                w = int(words[idx])
                immv = (((w >> 5) & 0x7ffff) << 2) | ((w >> 29) & 3)
                immv -= (1 << 21) if immv >> 20 else 0
                site = lo + 4 * int(idx)
                page = ((site & ~0xfff) + (immv << 12)) & mask
                rd = w & 31
                for j in range(int(idx) + 1, min(int(idx) + 6, len(words))):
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
      anchor       ambiguous code-sig candidates narrowed by monotone anchors of the owner
    ``target is None`` means unresolved; ``note`` says why.
    """

    def __init__(self, donor, target):
        self.d, self.t = donor, target
        self._index, self._refs = {}, {}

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

    # anchors -----------------------------------------------------------
    def narrow(self, rows):
        """Pick among identical-bytes candidates using resolved neighbours of the same owner.

        Anchors are resolved code addresses (donor -> target); candidates must lie between
        the target images of the bracketing anchors, and (when the intervening code is
        byte-identical) at the same distance from the lower anchor.
        """
        anchors = defaultdict(list)
        for r in rows:
            if r["target"] is not None and r.get("code"):
                anchors[r["owner"]].append((r["address"], r["target"]))
        for a in anchors.values():
            a.sort()
        for r in rows:
            if r["method"] != "ambiguous" or not r.get("candidates") or not r.get("code"):
                continue
            pts = anchors.get(r["owner"], [])
            lo = [p for p in pts if p[0] < r["address"]]
            hi = [p for p in pts if p[0] > r["address"]]
            lo, hi = (lo[-1] if lo else None), (hi[0] if hi else None)
            pool = [c for c in r["candidates"]
                    if (lo is None or c > lo[1]) and (hi is None or c < hi[1])]
            near = [c for c in pool if lo and c - lo[1] == r["address"] - lo[0]]
            far = [c for c in pool if hi and hi[1] - c == hi[0] - r["address"]]
            both = [c for c in near if c in far]
            for label, pick in (("anchor-both", both), ("anchor-dist", near if len(near) == 1 and not hi else []),
                                ("anchor-gap", pool)):
                if len(pick) == 1:
                    r.update(method=label, target=pick[0],
                             note="%d candidates, bracketed by %s..%s" % (
                                 len(r["candidates"]), hex(lo[0]) if lo else None,
                                 hex(hi[0]) if hi else None))
                    break
        return rows


def analyze(donor_path, target_path, bundle, cache_dir=None):
    """Imports of ``bundle`` in the donor KC and their target mapping."""
    donor, target = KC(donor_path, cache_dir), KC(target_path, cache_dir)
    if bundle not in donor.k.kexts:
        raise KeyError(bundle)
    ext, stats = imports(donor, bundle)
    resolver = Resolver(donor, target)
    rows = []
    for va in sorted(ext):
        e = ext[va]
        r = resolver.resolve(va)
        rows.append(dict(address=va, kinds=dict(e["kinds"]),
                         sections=sorted({s or "?" for _, _, s in e["refs"]}),
                         donor_names=donor.names_at(va), **r))
    resolver.narrow(rows)
    return dict(bundle=bundle, stats=stats, rows=rows, summary=summarize(rows))


def summarize(rows):
    methods = Counter(r["method"] for r in rows)
    ok = sum(n for m, n in methods.items() if m not in ("none", "ambiguous"))
    return dict(total=len(rows), resolved=ok, by_method=dict(methods))


# ---------------------------------------------------------------- capacity

def capacity(target, min_run=64):
    """Zero padding per prelink host (outside every kext claim / KASLR slot / kernel section).

    Header-chain tail for __PRELINK_TEXT is reported separately: new kext headers must be
    appended there (iOS 15 kalloc_type_view_parse walks the header chain; for xnu 22 this is
    unverified).
    """
    from patches.lib.kext_layout import _gaps, prelink_text_chain
    k = target.k
    claims = list(k.claims()) + [(p, p + 8, "slot") for p in k.slide_slots()]
    for seg in k.segs:
        if not seg["name"].startswith(("__PRELINK_TEXT", "__PLK_TEXT_EXEC", "__PRELINK_DATA",
                                       "__PLK_DATA_CONST", "__PRELINK_INFO")):
            claims += [(s["addr"], s["addr"] + s["size"], "kernel/" + s["name"])
                       for s in seg["sections"] if s["size"]]
    out = {}
    for name in ("__PRELINK_TEXT", "__PLK_TEXT_EXEC", "__PRELINK_DATA", "__PLK_DATA_CONST"):
        seg = next(s for s in k.segs if s["name"] == name)
        runs = []
        for a, b in _gaps(seg["vm"], seg["vm"] + seg["fs"], claims):
            for m in re.finditer(rb"\0{%d,}" % min_run, k.read(a, b - a)):
                runs.append((a + m.start(), m.end() - m.start()))
        runs.sort(key=lambda r: -r[1])
        out[name] = dict(total=sum(n for _, n in runs), runs=len(runs), largest=runs[:5])
    headers, tail = prelink_text_chain(k)
    seg = next(s for s in k.segs if s["name"] == "__PRELINK_TEXT")
    out["__PRELINK_TEXT header-chain tail"] = dict(
        headers=len(headers), address=tail, bytes=seg["sections"][0]["addr"] + seg["sections"][0]["size"] - tail)
    info = next(s for s in k.segs if s["name"] == "__PRELINK_INFO")
    out["__PRELINK_INFO"] = dict(used=len(k.xml), capacity=info["fs"], spare=info["fs"] - len(k.xml))
    return out


def candidates(donor, target):
    """Donor kexts absent from the target: image size and OSBundleLibraries the target lacks."""
    rows = []
    for bundle, info in sorted(donor.k.kexts.items()):
        if bundle in target.k.kexts or "_PrelinkExecutableLoadAddr" not in info:
            continue
        try:
            size = sum(s["vs"] for s in donor.k.ksegments(bundle) if s["name"] != "__LINKEDIT")
        except ValueError:
            continue
        libs = sorted(info.get("OSBundleLibraries", {}))
        rows.append(dict(bundle=bundle, size=size,
                         missing_libs=[b for b in libs if b not in target.k.kexts]))
    return rows
