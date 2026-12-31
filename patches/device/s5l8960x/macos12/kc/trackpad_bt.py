"""Use Monterey's external trackpad profile for Magic Trackpad 2 over Bluetooth.

The Bluetooth transport omits the sensor geometry. Without it the cursor jumps
when multitouch starts. Reports D1, D0, A1 and D9 follow trackpadd.c. The
approximate surface dimensions were tested on hardware and use 0.01 mm units.
The virtual USB trackpad has its own profile.
"""
import re
import struct

from patches.lib.epitaxy.emit import encode_entry
from patches.lib.kernel.image import Kernel
from patches.lib.kernel.step import KernelStep

BUNDLE = "com.apple.driver.AppleTopCaseHIDEventDriver"
IOS = "Magic Trackpad 2 (BT) - AppleMultitouchTrackpadHIDEventDriver"
MAC = "Trackpad Gen2 - BT - External"
PLUGIN = "AppleMultitouchDriver.kext/Contents/PlugIns/MultitouchHID.plugin"
WIDTH, HEIGHT = 15600, 11040
SENSOR = {
    "Family ID": 129,
    "Sensor Rows": 20,
    "Sensor Columns": 30,
    "Sensor Surface Width": WIDTH,
    "Sensor Surface Height": HEIGHT,
    "Sensor Surface Descriptor": struct.pack("<II", WIDTH, HEIGHT) + bytes.fromhex("44e352ffbd1ee426"),
    "Sensor Region Descriptor": bytes.fromhex("0201001401001e00021402010e0200"),
    "Sensor Region Param": bytes.fromhex("00000500fc01"),
}


def _profile(kernel, name):
    profile = kernel.kexts[BUNDLE]["IOKitPersonalities"][name]
    if (profile.get("CFBundleIdentifier") != BUNDLE
            or profile.get("VendorID") != 0x4c or profile.get("ProductIDArray") != [0x265]
            or profile.get("IOClass") != "AppleMultitouchTrackpadHIDEventDriver"
            or profile.get("IOProviderClass") != "IOHIDInterface"
            or profile.get("DeviceUsagePairs") != [{"DeviceUsagePage": 1, "DeviceUsage": 2}]):
        raise ValueError(f"Unexpected device matching criteria for {name}")
    return profile


def _encode(profile):
    defaults = profile["DefaultMultitouchProperties"]
    if ((defaults.get("parser-type"), defaults.get("parser-options")) != (1000, 39)
            or defaults.get("SupportsGestureScrolling") is not True
            or PLUGIN not in defaults.get("IOCFPlugInTypes", {}).values()
            or SENSOR.keys() & defaults.keys()):
        raise ValueError("Unexpected macOS multitouch properties for Magic Trackpad 2 over Bluetooth")
    profile = {**profile, "DefaultMultitouchProperties": {**SENSOR, **defaults}}

    # OSUnserializeXML needs 32-bit sensor values. Keep other integers at 64 bits.
    def integer(m):
        size = 32 if m[2] and m[2].decode() in SENSOR else 64
        return (m[1] or b"") + f'<integer size="{size}">{int(m[3]):#x}</integer>'.encode()

    xml = encode_entry(profile, compact=True)
    xml = re.sub(rb"(<key>([^<]+)</key>)?<integer>(\d+)</integer>", integer, xml)
    return re.sub(rb"<data>([^<]+)</data>", lambda m: b"<data>" + b"".join(m[1].split()) + b"</data>", xml)


def _replace(xml, profile):
    key = f"<key>{IOS}</key>".encode()
    if xml.count(key) != 1 or key + b"<dict>" not in xml:
        raise ValueError("Expected exactly one Bluetooth personality dictionary for Magic Trackpad 2")
    start = xml.index(key) + len(key)
    depth = 0
    for m in re.compile(rb"<(/?)dict\b[^>]*>").finditer(xml, start):
        if m[0].endswith(b"/>"):
            continue
        depth += -1 if m[1] else 1
        if depth == 0:
            if b' ID="' in xml[start:m.end()]:
                raise ValueError("The Magic Trackpad 2 Bluetooth personality contains shared definitions")
            return xml[:start] + _encode(profile) + xml[m.end():]
    raise ValueError("Unclosed Magic Trackpad 2 Bluetooth personality dictionary")


class TrackpadBT(KernelStep):
    id = "kc.trackpad_bt"
    feature = "trackpad_bt"
    note = "Use the macOS external trackpad profile and native MultitouchHID plug-in for Magic Trackpad 2 over Bluetooth"

    def edit(self, ctx, ed):
        _profile(ed.kernel, IOS)
        profile = _profile(Kernel(ctx.derived("mac_kernel")), MAC)
        ed.set_prelink_info(_replace(ed.kernel.xml, profile))
