// AppleKeyStoreUserClient::externalMethod 入口跳板（C 部分见 securetoken.c，打补丁见 kc/securetoken.py）。
// x0 = user client，w1 = selector，x2 = IOExternalMethodArguments。FileVault selector
// 0x4a–0x4e、0x54、0x55 尾跳到 refract_aks_fv（直接返回给 externalMethod 的调用者，x30 未动），
// 其余重放被替换的首条指令（sub sp, sp, #0x190）再跳回原函数第二条。
.globl _hk_aks
_hk_aks:
    sub w9, w1, #0x4a
    cmp w9, #0xb
    b.hi _hk_aks_orig
    mov w10, #1
    lsl w10, w10, w9
    mov w11, #0xc1f                 // bit0-4 = 0x4a-0x4e，bit10 = 0x54，bit11 = 0x55
    tst w10, w11
    b.eq _hk_aks_orig
    b refract_aks_fv
.globl _hk_aks_orig
_hk_aks_orig:
    nop
.globl _hk_aks_back
_hk_aks_back:
    nop
