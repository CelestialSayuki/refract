"""N66AP 19H422 的 SCRD request 4 帧，保留 J71s 的 ACM 命令与错误处理。"""
from hashlib import sha256
from struct import pack_into, unpack_from

from patches.lib.kernel import Kernel

BUNDLE = "com.apple.driver.AppleSEPCredentialManager"
PATCH_ID = "kc.n66_sep_credential"
NATIVE = "02444b1ab77d2b85c61c31f528ae0f069b070c5ee49f06657314ed4792b4586e"
HOST = "c0f50ae9ef37b7edddad3af4cdf409c1c2d12e8688a5510ad33d7603c527759f"
FRAMED = "550f8e0ae88818f7c709c6ccd9dbbb8405cc9dbf7eb48819ac177fe6008edc9a"

# 相对本驱动 __TEXT_EXEC。两版均用 request 4 和 16 KiB 缓冲区。
# 19H422 直接发送命令体。20H392 的两段拷贝参数为 (前缀, 长度, 命令, 长度)。
# 仅把前缀长度置零，保留命令、SID、权限处理、缓冲区检查和实际发送长度回写。
WORDS = (
    (0x309E0, 0x79400762, 0xD2800002),  # mov x2, #0
    # 19H422 的 v1 响应头只有 8 字节。读取长度字段，不能预读正文的头四字节。
    (0x30CBC, 0xF1002D1F, 0xF1001D1F),  # cmp x8, #7
    (0x30CCC, 0xB9400B0A, 0x7940070A),  # ldrh w10, [x24, #2]
    (0x30CD0, 0xB81983AA, 0xB81983BF),  # stur wzr, [x29, #-0x68]，清空宿主多出的字
    # 旧头不带 requestId。用长度校验替代 ID 差异日志，不生成虚构的响应 ID。
    # 保留原有消息码、版本、余量、调用者输出容量及 PMU ACK 检查。
    (0x30CDC, 0xB9400769, 0x7100215F),  # cmp w10, #8
    (0x30CE0, 0xB85943B5, 0x54001EE1),  # b.ne 0x310bc (错误)
    (0x30CE4, 0x6B15013F, 0x1400001A),  # b 0x30d4c (按头长度取正文)
)


def code(kernel):
    segments = [s for s in kernel.ksegments(BUNDLE) if s["name"] == "__TEXT_EXEC"]
    if len(segments) != 1:
        raise ValueError("ACM 代码段不唯一")
    seg = segments[0]
    return seg["vm"], kernel.read(seg["vm"], seg["fs"])


def framed(text):
    if sha256(text).hexdigest() != HOST:
        raise ValueError("ACM 与 J71s 20H392 原件不符")
    result = bytearray(text)
    for offset, before, after in WORDS:
        if unpack_from("<I", text, offset)[0] != before:
            raise ValueError(f"ACM 指令不符 +{offset:#x}")
        pack_into("<I", result, offset, after)
    return result


def verify(path):
    _, text = code(Kernel(path))
    if sha256(text).hexdigest() != FRAMED:
        raise ValueError("最终内核的 N66 ACM 收发代码不符")


def apply(ctx, art):
    kernel = Kernel(art)
    _, native = code(Kernel(ctx.driver_work / "n66.raw"))
    if sha256(native).hexdigest() != NATIVE:
        raise ValueError("ACM 与 N66AP 19H422 原件不符")
    address, text = code(kernel)
    offset = kernel.offset(address, len(text))
    data = bytearray(kernel.data)
    data[offset:offset + len(text)] = framed(text)
    out = ctx.driver_work / "n66_scrd.raw"
    out.write_bytes(data)
    ctx.patch_reports[PATCH_ID] = dict(request=4, request_prefix=0, response_header=8,
                                       driver=BUNDLE, source="N66AP 19H422")
    return out
