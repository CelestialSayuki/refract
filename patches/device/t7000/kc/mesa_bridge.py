"""13、14 的 Touch ID：把原机 12 的 Mesa 收发代码装进新内核。各系统的地址在 <系统>/kc/touchid.py 的 PROFILE。"""
from pathlib import Path

from patches.lib.kernel.cave import allocate_nearest
from patches.lib.epitaxy import isa
from patches.lib.kernel.macho_object import compile_payload


def patch_cookies(ed, calls, query):
    """SeaCookie 的原消息子类型被新系统摊平进操作号：mov w7, #0 → orr w7, w19, #0x80000000（查询再带 bit30）。"""
    for call in calls:
        ed.write(call - 4, 0x52800007, 0x32020667 if call == query else 0x32010267)


def install(ed, work, profile):
    transact, receive = profile["transact"], profile["receive"]
    payload = compile_payload(Path(__file__).with_name("mesa_transport.c"), work, profile["defines"])
    base = allocate_nearest(ed.kernel, payload.size, transact)
    code, labels = payload.link(base, profile["primitives"])
    ed.place(base, code)
    ed.write(transact, 0xd10283ff, isa.b(transact, base + labels["mesa_transact"]))
    ed.write(receive, 0xd10203ff, isa.b(receive, base + labels["mesa_receive"]))
    patch_cookies(ed, profile["cookie_calls"], profile["cookie_query"])
    for address, before, after in profile["fixes"]:
        ed.write(address, before, after)
