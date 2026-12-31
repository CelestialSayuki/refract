"""iOS kext 导出、但 iosmap 推不出名字的函数：按指令形态在"别的 iOS kext 经 stub 实际调用的入口"里找，
要求唯一命中。

AMFI（macOS Sandbox 要的三个，iOS Sandbox 也调同一批）：
- copyEntitlement(ucred*, char const*)：mov x19,x2 / mov x0,x1 → bl getEntitlements → bl asDict →
  两次虚调用（getObject、retain）。
- copySigningIdentifier(ucred*)：mov x0,x1 → bl getEntitlements（与上同一目标）→ 尾跳 copyIdentity。
- iOS 14 的 AMFI 直接用 OSDictionary：copyEntitlement 只有一次 bl（没有 asDict），copySigningIdentifier 调它再尾跳
  safeMetaCast。
- amfi_register_mac_policy：bl 初始化（里面调 mac_policy_register）；mov w0,#0；ret。
"""
from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

from patches.system.macos12.kc.kextport.prelinked import Prelinked

AMFI = "com.apple.driver.AppleMobileFileIntegrity"


def _body(p, va, limit=64):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    out = []
    for x in md.disasm(p.k.read(va, 4 * limit), va):
        if x.mnemonic == "nop":
            continue
        out.append(x)
        if x.mnemonic == "ret":
            break
    return out


def _target(x):
    return x.operands[0].imm & ((1 << 64) - 1)


def _entries(kernel, lo, hi):
    """别的 iOS kext 的 stub 指向 [lo,hi) 的地址。"""
    out = set()
    for b, info in kernel.kexts.items():
        if "_PrelinkExecutableLoadAddr" not in info or b == AMFI:
            continue
        try:
            p = Prelinked(kernel, b)
        except Exception:
            continue
        out |= {v for v in p.stubs.values() if lo <= v < hi}
    return sorted(out)


def _one(found, what):
    if len(found) != 1:
        raise ValueError(f"iOS AMFI 里 {what} 命中 {len(found)} 处：{[hex(v) for v in found]}")
    return found[0]


def amfi(kernel, ksyms):
    p = Prelinked(kernel, AMFI)
    lo, hi = p.text[0], p.text[0] + p.text[1]
    bodies = {v: _body(p, v) for v in _entries(kernel, lo, hi)}
    txt = {v: [f"{x.mnemonic} {x.op_str}".strip() for x in b] for v, b in bodies.items()}

    def bls(v):
        return [_target(x) for x in bodies[v] if x.mnemonic == "bl"]

    ce = _one([v for v, t in txt.items()
               if "mov x19, x2" in t and "mov x0, x1" in t and len(bls(v)) in (1, 2) and t[0].startswith("stp")
               and sum(1 for s in t if s.startswith("blr")) == 2
               and t.index("mov x0, x1") < next(i for i, s in enumerate(t) if s.startswith("bl "))],
              "copyEntitlement(ucred)")
    get_ents = bls(ce)[0]
    csi = _one([v for v, t in txt.items()
                if (bls(v) == [get_ents] and "mov x0, x1" in t and not any(s.startswith("blr") for s in t)
                    and any(x.mnemonic == "b" for x in bodies[v]))
                or (len(bls(ce)) == 1 and bls(v) == [ce] and t[0].startswith("stp"))],        # iOS 14
               "copySigningIdentifier(ucred)")
    funcs = p.functions()
    reg = ksyms["_mac_policy_register"]

    def calls_register(f):
        i = funcs.index(f) if f in funcs else -1
        end = funcs[i + 1] if 0 <= i < len(funcs) - 1 else hi
        return reg in p.calls(f, end)
    amr = _one([v for v, t in txt.items()
                if [x.mnemonic for x in bodies[v]] == ["stp", "mov", "bl", "mov", "ldp", "ret"]
                and t[3] == "mov w0, #0" and calls_register(bls(v)[0])],
               "amfi_register_mac_policy")
    return {"__ZN24AppleMobileFileIntegrity15copyEntitlementEP5ucredPKc": ce,
            "__ZN24AppleMobileFileIntegrity21copySigningIdentifierEP5ucred": csi,
            "_amfi_register_mac_policy": amr}
