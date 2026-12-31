# -*- coding: utf-8 -*-
"""在用户会话里把默认输出设成内置扬声器、默认输入设成内置麦克风（11.6 自带的 Python 2.7 运行）。
iPad 的音频驱动列出好几个设备，macOS 自己会选错；麦克风开机时没有选声源、音量是零，只补没设过的，不动已有的选择。"""
import ctypes
import struct
import sys

audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
cf.CFRelease.argtypes = [ctypes.c_void_p]
SYSTEM, SPEAKER, MICROPHONE = 1, "Speaker", "Codec"             # 后两个是设备 UID


class Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def address(selector, scope):
    return ctypes.byref(Address(struct.unpack(">I", selector)[0], struct.unpack(">I", scope)[0], 0))


def get(device, selector, scope=b"glob"):
    data, size = ctypes.create_string_buffer(512), ctypes.c_uint32(512)
    error = audio.AudioObjectGetPropertyData(device, address(selector, scope), 0, None, ctypes.byref(size), data)
    return b"" if error else data.raw[:size.value]


def put(device, selector, value, scope=b"glob"):
    return audio.AudioObjectSetPropertyData(device, address(selector, scope), 0, None, len(value), value) == 0


def uid(device):
    data = get(device, b"uid ")
    if len(data) != 8:
        return ""
    text, string = ctypes.create_string_buffer(300), struct.unpack("Q", data)[0]
    cf.CFStringGetCString(ctypes.c_void_p(string), text, 300, 0x8000100)
    cf.CFRelease(string)
    return text.value.decode("utf-8")


found = get(SYSTEM, b"dev#")
devices = {uid(device): device for device in struct.unpack("%dI" % (len(found) // 4), found)}
if SPEAKER not in devices:
    sys.exit(1)
speaker = struct.pack("I", devices[SPEAKER])
done = put(SYSTEM, b"dOut", speaker) and put(SYSTEM, b"sOut", speaker)
microphone = devices.get(MICROPHONE)
if microphone and get(microphone, b"dflt", b"inpt")[:1] == b"\1":
    put(SYSTEM, b"dIn ", struct.pack("I", microphone))
    if get(microphone, b"ssrc", b"inpt") in (b"", b"\0" * 4):
        put(microphone, b"ssrc", b"cimi", b"inpt")               # 'imic'：内置麦克风
    if get(microphone, b"volm", b"inpt") == b"\0" * 4:
        put(microphone, b"volm", struct.pack("f", 0.9), b"inpt")
sys.exit(0 if done else 1)
