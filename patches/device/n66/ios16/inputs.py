"""N66AP 19H422 硬件、J71sAP 内核和 D21AP 用户态的输入清单。"""
from patches.device.s8000.impl.inputs import generate
from ports.n66 import PORTS

OUTPUTS = tuple(PORTS["ios16"]["derived"].values())

COMPONENTS = {
    "n66": {"DeviceTree": "n66_dt", "KernelCache": "n66_kernel"},
    "j71s": {"KernelCache": "j71s_kernel", "OS": "j71s_os", "Cryptex1,SystemOS": "j71s_cryptex_os"},
    "d21": {"KernelCache": "d21_kernel", "OS": "os", "Cryptex1,SystemOS": "cryptex_os", "Cryptex1,AppOS": "cryptex_app"},
}


def generate_for(ctx):
    generate(ctx, COMPONENTS)
