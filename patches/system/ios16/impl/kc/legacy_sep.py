"""tvOS 16.6：原机 12 SEP 的端点登记与凭据通道（SKS 请求与 Data 密钥见 sks_rpc、sks_data）。"""
from patches.shared.impl.kc.sep import install_endpoints
from patches.lib.kernel.image import Editor, Kernel, write_output


def build(input_path, output_dir):
    kernel = Kernel(input_path)
    ed = Editor(kernel)
    service_count = install_endpoints(ed, "ios16", output_dir)
    return dict(service_count=hex(service_count), caves=ed.caves,
                output_kernel=write_output(output_dir, "kc.sep-ios16.raw", ed.data))
