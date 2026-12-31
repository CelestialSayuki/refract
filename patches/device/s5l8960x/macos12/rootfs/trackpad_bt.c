// Magic Trackpad 2 starts in mouse mode over Bluetooth. Send one feature report
// per connection once the native driver creates AppleMultitouchDevice. Monterey
// handles gestures, so the helper needs neither exclusive access nor input reports.
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/hid/IOHIDDevice.h>
#include <dispatch/dispatch.h>
#include <os/log.h>
#include <string.h>
#include <xpc/xpc.h>

static bool number(io_service_t s, CFStringRef key, int expected) {
    CFTypeRef value = IORegistryEntryCreateCFProperty(s, key, NULL, 0);
    int n;
    bool ok = value && CFGetTypeID(value) == CFNumberGetTypeID()
        && CFNumberGetValue(value, kCFNumberIntType, &n) && n == expected;
    if (value) CFRelease(value);
    return ok;
}

static bool is_trackpad(io_service_t s) {
    CFTypeRef transport = IORegistryEntryCreateCFProperty(s, CFSTR("Transport"), NULL, 0);
    bool bt = transport && CFEqual(transport, CFSTR("Bluetooth"));
    if (transport) CFRelease(transport);
    return bt && number(s, CFSTR("VendorID"), 0x4c) && number(s, CFSTR("ProductID"), 0x265);
}

// Require the expected sensor profile and follow this pad's parent chain so
// a second trackpad or a USB device cannot receive the Bluetooth request.
static io_service_t transport_for(io_service_t pad) {
    if (!is_trackpad(pad) || !number(pad, CFSTR("Family ID"), 129)
            || !number(pad, CFSTR("Sensor Surface Width"), 15600)
            || !number(pad, CFSTR("Sensor Surface Height"), 11040)
            || !number(pad, CFSTR("parser-type"), 1000) || !number(pad, CFSTR("parser-options"), 39))
        return IO_OBJECT_NULL;

    io_service_t child = pad, parent;
    while (true) {
        kern_return_t result = IORegistryEntryGetParentEntry(child, kIOServicePlane, &parent);
        if (child != pad) IOObjectRelease(child);
        if (result != KERN_SUCCESS) return IO_OBJECT_NULL;
        if (!IOObjectConformsTo(parent, "AppleMultitouchTrackpadHIDEventDriver")
                && !IOObjectConformsTo(parent, "IOHIDInterface")) break;
        child = parent;
    }
    if (IOObjectConformsTo(parent, "IOBluetoothHIDDriver") && is_trackpad(parent)
            && number(parent, CFSTR("PrimaryUsagePage"), 1) && number(parent, CFSTR("PrimaryUsage"), 2))
        return parent;
    IOObjectRelease(parent);
    return IO_OBJECT_NULL;
}

static IOReturn enable_multitouch(io_service_t service) {
    IOHIDDeviceRef device = IOHIDDeviceCreate(NULL, service);
    if (!device) return kIOReturnNotReady;
    IOReturn result = IOHIDDeviceOpen(device, kIOHIDOptionsTypeNone);
    if (result == kIOReturnSuccess) {
        // Bluetooth feature report from Linux drivers/hid/hid-magicmouse.c. USB uses a different report.
        const uint8_t feature[] = {0xf1, 0x02, 0x01};
        result = IOHIDDeviceSetReport(device, kIOHIDReportTypeFeature, feature[0], feature, sizeof feature);
        IOHIDDeviceClose(device, kIOHIDOptionsTypeNone);
    }
    CFRelease(device);
    return result;
}

static void switch_mode(uint64_t id, os_log_t log) {
    // Look up the event's registry ID so stale events cannot switch a newly connected pad.
    io_service_t pad = IOServiceGetMatchingService(kIOMainPortDefault, IORegistryEntryIDMatching(id));
    if (!pad) return;
    io_service_t service = transport_for(pad);
    IOObjectRelease(pad);
    if (!service) return;
    IOReturn result = enable_multitouch(service);
    if (result) os_log_error(log, "Failed to request multitouch on Magic Trackpad 2 over Bluetooth (IOReturn %#x)", result);
    else os_log(log, "Sent the multitouch request to Magic Trackpad 2 over Bluetooth");
    IOObjectRelease(service);
}

// launchd watches for connections. Stay alive only while a third-party pad needs the bridge.
void trackpad_events(os_log_t log, dispatch_block_t start_bridge, bool (^check_bridge)(void)) {
    static dispatch_once_t bridge;
    static unsigned pending;  // Updated only on the main queue.
    CFRunLoopTimerRef idle = CFRunLoopTimerCreateWithHandler(NULL, CFAbsoluteTimeGetCurrent() + 3, 5, 0, 0,
        ^(CFRunLoopTimerRef timer) {
            (void)timer;
            if (!check_bridge() && !pending) CFRunLoopStop(CFRunLoopGetMain());
        });
    CFRunLoopAddTimer(CFRunLoopGetMain(), idle, kCFRunLoopDefaultMode);
    CFRelease(idle);
    xpc_set_event_stream_handler("com.apple.iokit.matching", dispatch_get_main_queue(), ^(xpc_object_t event) {
        const char *name = xpc_dictionary_get_string(event, XPC_EVENT_KEY_NAME);
        if (!name) return;
        CFRunLoopTimerSetNextFireDate(idle, CFAbsoluteTimeGetCurrent() + 3);
        if (!strcmp(name, "TouchPad")) {
            dispatch_once(&bridge, start_bridge);
            return;
        }
        uint64_t id = xpc_dictionary_get_uint64(event, "IOMatchLaunchServiceID");
        if (strcmp(name, "MagicTrackpad2") || !id) return;
        // Let MultitouchHID start. Run the blocking Bluetooth request off the main
        // queue so the virtual USB trackpad can still respond to requests.
        pending++;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            switch_mode(id, log);
            dispatch_async(dispatch_get_main_queue(), ^{ pending--; });
        });
    });
}
