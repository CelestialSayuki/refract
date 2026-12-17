"""Extract J96/N66 19H422 and native N56 16H88 inputs."""
from patches.device.t7000.impl.inputs import OUTPUTS, generate as generate_inputs


def generate(native_src, n66, j96, out):
    return generate_inputs(native_src, n66, j96, out, build="19H422")
