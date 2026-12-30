// 音频控件的挂钩跳板（C 部分见 audio_controls.c，打补丁见 kc/audio_controls.py）。

// AppleEmbeddedAudioDevice publishControls：setProperty("controls", x20) 之前（ldr x8, [x19]），x19 = 设备。
// 函数中段，x30 已在栈上；之后用到的 x19-x22 是被调用者保存寄存器，C 函数不会动。
.globl _hk_spk_publish
_hk_spk_publish:
    mov x0, x19
    mov x1, x20
    bl refract_spk_publish
.globl _hk_spk_publish_orig
_hk_spk_publish_orig:
    nop
.globl _hk_spk_publish_back
_hk_spk_publish_back:
    nop

// AppleEmbeddedAudioDevice init 末尾（device UID/name 已 setProperty 之后的 ldr x8, [x19]），x19 = 设备。
// 之后只用 x19-x21（被调用者保存），x30 已在栈上。
.globl _hk_spk_init
_hk_spk_init:
    mov x0, x19
    bl refract_spk_init
.globl _hk_spk_init_orig
_hk_spk_init_orig:
    nop
.globl _hk_spk_init_back
_hk_spk_init_back:
    nop

// IOAudio2Device 发布流：setProperty("output streams") 之后、重载 x8 之前（ldr x8, [x19]），x19 = 设备，
// 输入流数组在 [sp, #0x38]（随后才 ldr x21）。之后只用被调用者保存寄存器和栈。
.globl _hk_streams_a
_hk_streams_a:
    mov x0, x19
    ldr x1, [sp, #0x38]
    bl refract_streams
.globl _hk_streams_a_orig
_hk_streams_a_orig:
    nop
.globl _hk_streams_a_back
_hk_streams_a_back:
    nop

// 另一处流重发布：setProperty("input streams", x20) 之前（ldr x8, [x21]），x21 = 设备。
.globl _hk_streams_b
_hk_streams_b:
    mov x0, x21
    mov x1, x20
    bl refract_streams
.globl _hk_streams_b_orig
_hk_streams_b_orig:
    nop
.globl _hk_streams_b_back
_hk_streams_b_back:
    nop

// AppleEmbeddedAudioDevice::setControlValue(this, id, value, *out) 入口（sub sp, sp, #0x70）。
// C 返回 bit32=1：不进原函数、直接以低 32 位返回；否则参数原样进原函数。
.globl _hk_spk_set
_hk_spk_set:
    stp x0, x1, [sp, #-0x30]!
    stp x2, x3, [sp, #0x10]
    str x30, [sp, #0x20]
    bl refract_spk_set
    ldr x30, [sp, #0x20]
    tbnz x0, #32, 1f
    ldp x2, x3, [sp, #0x10]
    ldp x0, x1, [sp], #0x30
.globl _hk_spk_set_orig
_hk_spk_set_orig:
    nop
.globl _hk_spk_set_back
_hk_spk_set_back:
    nop
1:  add sp, sp, #0x30
    mov w0, w0
    ret


// IOAudio2Device 插拔处理：原地改完 jack 控件值、通知 HAL（vt+0x590）之前的 ldr x8, [x19]，x19 = 设备。
// 之后只用 x19、x22 和栈（sp 不动），x30 已在栈上。
.globl _hk_jack
_hk_jack:
    mov x0, x19
    bl refract_jack
.globl _hk_jack_orig
_hk_jack_orig:
    nop
.globl _hk_jack_back
_hk_jack_back:
    nop

// IOHIDEventService::start：getDeviceUsagePairs()（vt+0x5f0）刚返回、setProperty("DeviceUsagePairs") 前的 mov x2, x0。
// x19 = 服务；C 返回（可能补过的）数组，原指令再把它挪进 x2。之后只用 x19 和被调用者保存寄存器。
.globl _hk_hid_pairs
_hk_hid_pairs:
    mov x1, x0
    mov x0, x19
    bl refract_usage_pairs
.globl _hk_hid_pairs_orig
_hk_hid_pairs_orig:
    nop
.globl _hk_hid_pairs_back
_hk_hid_pairs_back:
    nop
