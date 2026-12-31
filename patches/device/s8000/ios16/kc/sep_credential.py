"""AppleSEPCredentialManager 按原机 15.8.8 的格式和 SEP 收发：SEP 固件是原机的，请求 4 只收命令体，没有 16 加的 28 字节前缀，
响应头也只有 8 字节、不带请求编号。命令内容、权限检查和缓冲区检查都不动。
"""
from patches.lib.kernel.step import KernelStep

BASE = "com.apple.driver.AppleSEPCredentialManager"
WORDS = (                                   # 相对驱动的 __TEXT_EXEC
    (0x309e0, 0x79400762, 0xd2800002),      # mov x2, #0：前缀长度
    (0x30cbc, 0xf1002d1f, 0xf1001d1f),      # cmp x8, #7：响应头 8 字节
    (0x30ccc, 0xb9400b0a, 0x7940070a),      # ldrh w10, [x24, #2]：头长度
    (0x30cd0, 0xb81983aa, 0xb81983bf),      # stur wzr, [x29, #-0x68]：调用方多出的那个字清零
    (0x30cdc, 0xb9400769, 0x7100215f),      # cmp w10, #8；原来比的是请求编号
    (0x30ce0, 0xb85943b5, 0x54001ee1),      # b.ne 出错
    (0x30ce4, 0x6b15013f, 0x1400001a),      # b 取正文
)


class SepCredential(KernelStep):
    id = "kc.sep_credential"
    after = ("kc.boot_volumes",)
    note = "SEP 凭据请求用原机的帧格式"

    def edit(self, ctx, ed):
        text = next(s for s in ed.kernel.ksegments(BASE) if s["name"] == "__TEXT_EXEC")
        for offset, before, after in WORDS:
            ed.write(text["vm"] + offset, before, after)
