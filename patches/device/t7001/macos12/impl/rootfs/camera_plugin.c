// AppleH6CameraInterface.plugin：DAL 插件，设备与帧来自 appleh6camerad（XPC，帧为 IOSurface）
#include <CoreMediaIO/CMIOHardwarePlugIn.h>
#include <CoreMediaIO/CMIOSampleBuffer.h>
#include <CoreMedia/CoreMedia.h>
#include <CoreVideo/CoreVideo.h>
#include <IOSurface/IOSurface.h>
#include <mach/mach_time.h>
#include <xpc/xpc.h>

#define SERVICE "com.apple.appleh13camerad"
#define MAXDEV 4
#define MAXFMT 32

typedef struct {
    char uid[64], name[64];
    int nfmts, active, running;
    double minfps[MAXFMT], maxfps[MAXFMT];
    double rate, minRate;       // 当前帧率与允许的最低帧率（暗光降帧下限）
    CMVideoFormatDescriptionRef fmts[MAXFMT];
    CMIOObjectID devID, streamID;
    CMSimpleQueueRef queue;
    CMIODeviceStreamQueueAlteredProc altered;
    void *alteredRef;
    CFTypeRef clock;
    UInt64 seq;
    int discontinuity;
} Dev;

static CMIOHardwarePlugInInterface vt;
static CMIOHardwarePlugInInterface *vtp = &vt;
static ULONG refs;
static CMIOObjectID pluginID;
static Dev devs[MAXDEV];
static int ndev;
static xpc_connection_t conn;
static dispatch_queue_t q;

static Dev *devFor(CMIOObjectID obj, int *isStream)
{
    for (int i = 0; i < ndev; i++) {
        if (devs[i].devID == obj) { *isStream = 0; return &devs[i]; }
        if (devs[i].streamID == obj) { *isStream = 1; return &devs[i]; }
    }
    return 0;
}

static void frame(xpc_object_t m)
{
    int d = (int)xpc_dictionary_get_int64(m, "dev");
    xpc_object_t so = xpc_dictionary_get_value(m, "surf");
    if (d < 0 || d >= ndev || !so) return;
    Dev *v = &devs[d];
    if (!v->running || !v->queue) return;
    IOSurfaceRef surf = IOSurfaceLookupFromXPCObject(so);
    if (!surf) return;
    CVPixelBufferRef pb = 0;
    CVPixelBufferCreateWithIOSurface(0, surf, 0, &pb);
    CFRelease(surf);
    if (!pb) return;
    UInt64 host = xpc_dictionary_get_uint64(m, "host");
    if (host == 0) host = mach_absolute_time();
    CMSampleTimingInfo t = {CMTimeMakeWithSeconds(1 / v->rate, 1000000), CMClockMakeHostTimeFromSystemUnits(host), kCMTimeInvalid};
    CMIOStreamClockPostTimingEvent(t.presentationTimeStamp, host, true, v->clock);
    CMVideoFormatDescriptionRef fd = 0;
    CMVideoFormatDescriptionCreateForImageBuffer(0, pb, &fd);
    CMSampleBufferRef sb = 0;
    v->seq = CMIOGetNextSequenceNumber(v->seq);
    CMIOSampleBufferCreateForImageBuffer(0, pb, fd, &t, v->seq,
                                         v->discontinuity ? kCMIOSampleBufferDiscontinuityFlag_UnknownDiscontinuity
                                                          : kCMIOSampleBufferNoDiscontinuities, &sb);
    v->discontinuity = 0;
    CFRelease(pb);
    if (fd) CFRelease(fd);
    if (!sb) return;
    if (CMSimpleQueueGetCount(v->queue) < CMSimpleQueueGetCapacity(v->queue) && !CMSimpleQueueEnqueue(v->queue, sb)) {
        if (v->altered) v->altered(v->streamID, sb, v->alteredRef);
    } else {
        CFRelease(sb);
    }
}

static xpc_object_t call(xpc_object_t m)
{
    return conn ? xpc_connection_send_message_with_reply_sync(conn, m) : 0;
}

static void connect(void)
{
    q = dispatch_queue_create("AppleH6CameraInterface", 0);
    conn = xpc_connection_create_mach_service(SERVICE, q, 0);
    xpc_connection_set_event_handler(conn, ^(xpc_object_t m) {
        if (xpc_get_type(m) == XPC_TYPE_DICTIONARY && xpc_dictionary_get_string(m, "op")
            && !strcmp(xpc_dictionary_get_string(m, "op"), "frame"))
            frame(m);
    });
    xpc_connection_resume(conn);
}

static void selectFormat(Dev *v, int i)
{
    v->active = i;
    v->rate = v->maxfps[i] < 30 ? v->maxfps[i] : 30;
    v->minRate = v->rate / 2 > v->minfps[i] ? v->rate / 2 : v->minfps[i];
}

static int fmtIndex(Dev *v, CFTypeRef fd)
{
    for (int i = 0; i < v->nfmts; i++)
        if (fd == v->fmts[i]) return i;
    for (int i = 0; i < v->nfmts; i++)
        if (CFEqual(fd, v->fmts[i])) return i;
    return -1;
}

// 帧率属性可带格式描述作 qualifier，查询指定格式；否则为当前格式
static int fmtFor(Dev *v, UInt32 qsize, const void *qdata)
{
    int i = qsize >= sizeof(CFTypeRef) && qdata && *(CFTypeRef *)qdata ? fmtIndex(v, *(CFTypeRef *)qdata) : v->active;
    return i < 0 ? v->active : i;
}

static const double RATES[] = {120, 60, 50, 30, 25, 24, 20, 15, 10, 5};

static int ratesOf(Dev *v, int i, Float64 *out)
{
    int n = 0;
    for (size_t k = 0; k < sizeof(RATES) / sizeof(*RATES); k++)
        if (RATES[k] <= v->maxfps[i] && RATES[k] >= v->minfps[i]) {
            if (out) out[n] = RATES[k];
            n++;
        }
    return n;
}

static void loadDevices(void)
{
    xpc_object_t m = xpc_dictionary_create(0, 0, 0);
    xpc_dictionary_set_string(m, "op", "list");
    xpc_object_t r = call(m);
    xpc_release(m);
    xpc_object_t arr = r && xpc_get_type(r) == XPC_TYPE_DICTIONARY ? xpc_dictionary_get_value(r, "devices") : 0;
    for (size_t i = 0; arr && i < xpc_array_get_count(arr) && ndev < MAXDEV; i++) {
        xpc_object_t e = xpc_array_get_value(arr, i), fa = xpc_dictionary_get_value(e, "formats");
        Dev *v = &devs[ndev++];
        strlcpy(v->uid, xpc_dictionary_get_string(e, "uid"), sizeof(v->uid));
        strlcpy(v->name, xpc_dictionary_get_string(e, "name"), sizeof(v->name));
        for (size_t j = 0; j < xpc_array_get_count(fa) && v->nfmts < MAXFMT; j++) {
            xpc_object_t f = xpc_array_get_value(fa, j);
            int n = v->nfmts++;
            v->minfps[n] = xpc_dictionary_get_double(f, "minfps");
            v->maxfps[n] = xpc_dictionary_get_double(f, "maxfps");
            // 同分辨率可能有不同帧率档（如 720p 30/120），带上最高帧率让格式描述互不相等
            CFNumberRef mx = CFNumberCreate(0, kCFNumberDoubleType, &v->maxfps[n]);
            CFDictionaryRef ext = CFDictionaryCreate(0, (const void **)&(CFStringRef){CFSTR("AppleH6MaxFrameRate")},
                                                     (const void **)&mx, 1, &kCFTypeDictionaryKeyCallBacks,
                                                     &kCFTypeDictionaryValueCallBacks);
            CMVideoFormatDescriptionCreate(0, kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
                                           (int32_t)xpc_dictionary_get_int64(f, "w"),
                                           (int32_t)xpc_dictionary_get_int64(f, "h"), ext, &v->fmts[n]);
            CFRelease(ext);
            CFRelease(mx);
        }
        selectFormat(v, 0);
    }
    if (r) xpc_release(r);
}

static OSStatus devCall(Dev *v, const char *op)
{
    xpc_object_t m = xpc_dictionary_create(0, 0, 0);
    xpc_dictionary_set_string(m, "op", op);
    xpc_dictionary_set_int64(m, "dev", v - devs);
    xpc_dictionary_set_int64(m, "fmt", v->active);
    xpc_dictionary_set_double(m, "max", v->rate);
    xpc_dictionary_set_double(m, "min", v->minRate);
    xpc_object_t r = call(m);
    xpc_release(m);
    OSStatus err = r && xpc_get_type(r) == XPC_TYPE_DICTIONARY ? (OSStatus)xpc_dictionary_get_int64(r, "err")
                                                                 : kCMIOHardwareNotRunningError;
    if (r) xpc_release(r);
    return err;
}

// ---- IUnknown ----
static HRESULT QueryInterface(void *self, REFIID iid, LPVOID *out)
{
    CFUUIDRef u = CFUUIDCreateFromUUIDBytes(0, iid);
    int ok = CFEqual(u, kCMIOHardwarePlugInInterfaceID) || CFEqual(u, IUnknownUUID);
    CFRelease(u);
    if (!ok) { *out = 0; return E_NOINTERFACE; }
    refs++;
    *out = &vtp;
    return S_OK;
}
static ULONG AddRef(void *self) { return ++refs; }
static ULONG Release(void *self) { return refs ? --refs : 0; }

// ---- 初始化 ----
static OSStatus Initialize(CMIOHardwarePlugInRef self) { return kCMIOHardwareIllegalOperationError; }

static OSStatus InitializeWithObjectID(CMIOHardwarePlugInRef self, CMIOObjectID obj)
{
    pluginID = obj;
    connect();
    loadDevices();
    for (int i = 0; i < ndev; i++) {
        Dev *v = &devs[i];
        CMIOObjectCreate(self, kCMIOObjectSystemObject, kCMIODeviceClassID, &v->devID);
        CMIOObjectCreate(self, v->devID, kCMIOStreamClassID, &v->streamID);
        CMIOStreamClockCreate(0, CFSTR("AppleH6CameraClock"), v, CMTimeMake(1, 10), 100, 10, &v->clock);
        CMIOObjectsPublishedAndDied(self, kCMIOObjectSystemObject, 1, &v->devID, 0, 0);
        CMIOObjectsPublishedAndDied(self, v->devID, 1, &v->streamID, 0, 0);
    }
    return 0;
}

static OSStatus Teardown(CMIOHardwarePlugInRef self) { return 0; }
static void ObjectShow(CMIOHardwarePlugInRef self, CMIOObjectID obj) {}

// ---- 属性 ----
typedef enum { T_NONE, T_U32, T_F64, T_STR, T_CF, T_ID, T_PID, T_IDS, T_F64S, T_RANGES } PT;

static PT propType(CMIOObjectID obj, const CMIOObjectPropertyAddress *a, Dev **out, int *isStream)
{
    if (obj == pluginID) return a->mSelector == kCMIOObjectPropertyManufacturer ? T_STR : T_NONE;
    Dev *v = devFor(obj, isStream);
    *out = v;
    if (!v) return T_NONE;
    if (!*isStream) switch (a->mSelector) {
        case kCMIOObjectPropertyName: case kCMIOObjectPropertyManufacturer:
        case kCMIODevicePropertyDeviceUID: case kCMIODevicePropertyModelUID: return T_STR;
        case kCMIODevicePropertyPlugIn: return T_ID;
        case kCMIODevicePropertyTransportType: case kCMIODevicePropertyDeviceIsAlive:
        case kCMIODevicePropertyDeviceHasChanged: case kCMIODevicePropertyDeviceIsRunning:
        case kCMIODevicePropertyDeviceIsRunningSomewhere: case kCMIODevicePropertyDeviceCanBeDefaultDevice:
        case kCMIODevicePropertyLatency: case kCMIODevicePropertyExcludeNonDALAccess:
        case kCMIODevicePropertyLocation: return T_U32;
        case kCMIODevicePropertyHogMode: case kCMIODevicePropertyDeviceMaster: return T_PID;
        case kCMIODevicePropertyStreams: case kCMIOObjectPropertyOwnedObjects: return T_IDS;
        default: return T_NONE;
    }
    switch (a->mSelector) {
        case kCMIOObjectPropertyName: return T_STR;
        case kCMIOStreamPropertyDirection: case kCMIOStreamPropertyTerminalType:
        case kCMIOStreamPropertyStartingChannel: case kCMIOStreamPropertyLatency:
        case kCMIOStreamPropertyNoDataTimeoutInMSec: case kCMIOStreamPropertyDeviceSyncTimeoutInMSec:
        case kCMIOStreamPropertyNoDataEventCount: case kCMIOStreamPropertyEndOfData: return T_U32;
        case kCMIOStreamPropertyFormatDescriptions: case kCMIOStreamPropertyFormatDescription:
        case kCMIOStreamPropertyClock: return T_CF;
        case kCMIOStreamPropertyFrameRate: case kCMIOStreamPropertyMinimumFrameRate: return T_F64;
        case kCMIOStreamPropertyFrameRates: return T_F64S;
        case kCMIOStreamPropertyFrameRateRanges: return T_RANGES;
        default: return T_NONE;
    }
}

static UInt32 typeSize(PT t, CMIOObjectID obj, const CMIOObjectPropertyAddress *a, Dev *v, UInt32 qsize, const void *qdata)
{
    switch (t) {
        case T_U32: case T_ID: return 4;
        case T_PID: return sizeof(pid_t);
        case T_F64: return 8;
        case T_F64S: return 8 * ratesOf(v, fmtFor(v, qsize, qdata), 0);
        case T_STR: case T_CF: return sizeof(CFTypeRef);
        case T_RANGES: return sizeof(AudioValueRange);
        case T_IDS: return a->mSelector == kCMIODevicePropertyStreams && a->mScope == kCMIODevicePropertyScopeOutput ? 0 : 4;
        default: return 0;
    }
}

static Boolean ObjectHasProperty(CMIOHardwarePlugInRef self, CMIOObjectID obj, const CMIOObjectPropertyAddress *a)
{
    Dev *v; int s;
    return propType(obj, a, &v, &s) != T_NONE;
}

static OSStatus ObjectIsPropertySettable(CMIOHardwarePlugInRef self, CMIOObjectID obj,
                                         const CMIOObjectPropertyAddress *a, Boolean *settable)
{
    Dev *v; int s;
    if (propType(obj, a, &v, &s) == T_NONE) return kCMIOHardwareUnknownPropertyError;
    *settable = a->mSelector == kCMIOStreamPropertyFormatDescription || a->mSelector == kCMIOStreamPropertyFrameRate
             || a->mSelector == kCMIOStreamPropertyMinimumFrameRate
             || a->mSelector == kCMIODevicePropertyExcludeNonDALAccess || a->mSelector == kCMIODevicePropertyDeviceMaster;
    return 0;
}

static OSStatus ObjectGetPropertyDataSize(CMIOHardwarePlugInRef self, CMIOObjectID obj, const CMIOObjectPropertyAddress *a,
                                          UInt32 qsize, const void *qdata, UInt32 *size)
{
    Dev *v = 0; int s;
    PT t = propType(obj, a, &v, &s);
    if (t == T_NONE) return kCMIOHardwareUnknownPropertyError;
    *size = typeSize(t, obj, a, v, qsize, qdata);
    return 0;
}

static OSStatus ObjectGetPropertyData(CMIOHardwarePlugInRef self, CMIOObjectID obj, const CMIOObjectPropertyAddress *a,
                                      UInt32 qsize, const void *qdata, UInt32 dsize, UInt32 *used, void *out)
{
    Dev *v = 0; int s;
    PT t = propType(obj, a, &v, &s);
    if (t == T_NONE) return kCMIOHardwareUnknownPropertyError;
    UInt32 need = typeSize(t, obj, a, v, qsize, qdata);
    if (dsize < need) return kCMIOHardwareBadPropertySizeError;
    *used = need;
    UInt32 u = 0;
    switch (a->mSelector) {
        case kCMIOObjectPropertyManufacturer:
            *(CFStringRef *)out = CFSTR("Apple Inc.");
            return 0;
        case kCMIOObjectPropertyName:
            *(CFStringRef *)out = CFStringCreateWithCString(0, v->name, kCFStringEncodingUTF8);
            return 0;
        case kCMIODevicePropertyDeviceUID:
            *(CFStringRef *)out = CFStringCreateWithCString(0, v->uid, kCFStringEncodingUTF8);
            return 0;
        case kCMIODevicePropertyModelUID:
            *(CFStringRef *)out = CFStringCreateWithCString(0, v->name, kCFStringEncodingUTF8);
            return 0;
        case kCMIODevicePropertyPlugIn: *(CMIOObjectID *)out = pluginID; return 0;
        case kCMIODevicePropertyHogMode: case kCMIODevicePropertyDeviceMaster: *(pid_t *)out = -1; return 0;
        case kCMIODevicePropertyStreams: case kCMIOObjectPropertyOwnedObjects:
            if (need) *(CMIOObjectID *)out = v->streamID;
            return 0;
        case kCMIOStreamPropertyFormatDescriptions: {
            CFArrayRef arr = CFArrayCreate(0, (const void **)v->fmts, v->nfmts, &kCFTypeArrayCallBacks);
            *(CFArrayRef *)out = arr;
            return 0;
        }
        case kCMIOStreamPropertyFormatDescription:
            *(CFTypeRef *)out = CFRetain(v->fmts[v->active]);
            return 0;
        case kCMIOStreamPropertyClock:
            *(CFTypeRef *)out = CFRetain(v->clock);
            return 0;
        case kCMIOStreamPropertyFrameRate: *(Float64 *)out = v->rate; return 0;
        case kCMIOStreamPropertyMinimumFrameRate: *(Float64 *)out = v->minRate; return 0;
        case kCMIOStreamPropertyFrameRates: ratesOf(v, fmtFor(v, qsize, qdata), out); return 0;
        case kCMIOStreamPropertyFrameRateRanges: {
            int i = fmtFor(v, qsize, qdata);
            AudioValueRange r = {v->minfps[i], v->maxfps[i]};
            *(AudioValueRange *)out = r;
            return 0;
        }
        case kCMIODevicePropertyTransportType: u = 'bltn'; break;
        case kCMIODevicePropertyDeviceIsAlive: case kCMIODevicePropertyDeviceCanBeDefaultDevice: u = 1; break;
        case kCMIODevicePropertyDeviceIsRunning: case kCMIODevicePropertyDeviceIsRunningSomewhere: u = v->running; break;
        case kCMIODevicePropertyLocation: u = kCMIODevicePropertyLocationBuiltInDisplay; break;
        case kCMIOStreamPropertyDirection: u = 1; break;
        case kCMIOStreamPropertyStartingChannel: u = 1; break;
        default: break;
    }
    *(UInt32 *)out = u;
    return 0;
}

static OSStatus ObjectSetPropertyData(CMIOHardwarePlugInRef self, CMIOObjectID obj, const CMIOObjectPropertyAddress *a,
                                      UInt32 qsize, const void *qdata, UInt32 dsize, const void *data)
{
    Dev *v = 0; int s;
    if (propType(obj, a, &v, &s) == T_NONE) return kCMIOHardwareUnknownPropertyError;
    CMIOObjectPropertyAddress c[3] = {
        {kCMIOStreamPropertyFormatDescription, kCMIOObjectPropertyScopeGlobal, kCMIOObjectPropertyElementMaster},
        {kCMIOStreamPropertyFrameRate, kCMIOObjectPropertyScopeGlobal, kCMIOObjectPropertyElementMaster},
        {kCMIOStreamPropertyMinimumFrameRate, kCMIOObjectPropertyScopeGlobal, kCMIOObjectPropertyElementMaster}};
    int f = v->active;
    if (a->mSelector == kCMIOStreamPropertyFormatDescription) {
        int i = fmtIndex(v, *(CFTypeRef *)data);
        if (i < 0) return kCMIOHardwareIllegalOperationError;
        if (i == v->active) return 0;
        selectFormat(v, i);
        if (v->running) devCall(v, "start");
        CMIOObjectPropertiesChanged(self, v->streamID, 3, c);
    } else if (a->mSelector == kCMIOStreamPropertyFrameRate) {
        Float64 r = *(const Float64 *)data;
        v->rate = r > v->maxfps[f] ? v->maxfps[f] : r < v->minfps[f] ? v->minfps[f] : r;
        if (v->minRate > v->rate) v->minRate = v->rate;
        if (v->running) devCall(v, "rate");
        CMIOObjectPropertiesChanged(self, v->streamID, 2, c + 1);
    } else if (a->mSelector == kCMIOStreamPropertyMinimumFrameRate) {
        Float64 r = *(const Float64 *)data;
        v->minRate = r > v->rate ? v->rate : r < v->minfps[f] ? v->minfps[f] : r;
        if (v->running) devCall(v, "rate");
        CMIOObjectPropertiesChanged(self, v->streamID, 1, c + 2);
    }
    return 0;
}

// ---- 流控制 ----
static void runningChanged(CMIOHardwarePlugInRef self, Dev *v)
{
    CMIOObjectPropertyAddress a[2] = {
        {kCMIODevicePropertyDeviceIsRunning, kCMIOObjectPropertyScopeGlobal, kCMIOObjectPropertyElementMaster},
        {kCMIODevicePropertyDeviceIsRunningSomewhere, kCMIOObjectPropertyScopeGlobal, kCMIOObjectPropertyElementMaster}};
    CMIOObjectPropertiesChanged(self, v->devID, 2, a);
}

static OSStatus DeviceStartStream(CMIOHardwarePlugInRef self, CMIODeviceID dev, CMIOStreamID stream)
{
    int s;
    Dev *v = devFor(dev, &s);
    if (!v) return kCMIOHardwareBadObjectError;
    if (v->running) return 0;
    OSStatus err = devCall(v, "start");
    if (err) return err;
    dispatch_sync(q, ^{ v->running = 1; v->discontinuity = 1; });
    runningChanged(self, v);
    return 0;
}

static OSStatus DeviceStopStream(CMIOHardwarePlugInRef self, CMIODeviceID dev, CMIOStreamID stream)
{
    int s;
    Dev *v = devFor(dev, &s);
    if (!v) return kCMIOHardwareBadObjectError;
    if (!v->running) return 0;
    dispatch_sync(q, ^{ v->running = 0; });
    devCall(v, "stop");
    runningChanged(self, v);
    return 0;
}

static OSStatus StreamCopyBufferQueue(CMIOHardwarePlugInRef self, CMIOStreamID stream, CMIODeviceStreamQueueAlteredProc proc,
                                      void *ref, CMSimpleQueueRef *queue)
{
    int s;
    Dev *v = devFor(stream, &s);
    if (!v || !s) return kCMIOHardwareBadObjectError;
    dispatch_sync(q, ^{
        v->altered = proc;
        v->alteredRef = ref;
        if (!v->queue) CMSimpleQueueCreate(0, 30, &v->queue);
    });
    *queue = (CMSimpleQueueRef)CFRetain(v->queue);
    return 0;
}

static OSStatus DeviceSuspend(CMIOHardwarePlugInRef self, CMIODeviceID d) { return 0; }
static OSStatus DeviceResume(CMIOHardwarePlugInRef self, CMIODeviceID d) { return 0; }
static OSStatus Unsupported() { return kCMIOHardwareIllegalOperationError; }

static CMIOHardwarePlugInInterface vt = {
    ._reserved = 0,
    .QueryInterface = QueryInterface,
    .AddRef = AddRef,
    .Release = Release,
    .Initialize = Initialize,
    .InitializeWithObjectID = InitializeWithObjectID,
    .Teardown = Teardown,
    .ObjectShow = ObjectShow,
    .ObjectHasProperty = ObjectHasProperty,
    .ObjectIsPropertySettable = ObjectIsPropertySettable,
    .ObjectGetPropertyDataSize = ObjectGetPropertyDataSize,
    .ObjectGetPropertyData = ObjectGetPropertyData,
    .ObjectSetPropertyData = ObjectSetPropertyData,
    .DeviceSuspend = DeviceSuspend,
    .DeviceResume = DeviceResume,
    .DeviceStartStream = DeviceStartStream,
    .DeviceStopStream = DeviceStopStream,
    .DeviceProcessAVCCommand = (void *)Unsupported,
    .DeviceProcessRS422Command = (void *)Unsupported,
    .StreamCopyBufferQueue = StreamCopyBufferQueue,
    .StreamDeckPlay = (void *)Unsupported,
    .StreamDeckStop = (void *)Unsupported,
    .StreamDeckJog = (void *)Unsupported,
    .StreamDeckCueTo = (void *)Unsupported,
};

__attribute__((visibility("default"))) void *AppleH6CameraInterfaceNewPlugIn(CFAllocatorRef alloc, CFUUIDRef type)
{
    if (!CFEqual(type, kCMIOHardwarePlugInTypeID)) return 0;
    refs = 1;
    return &vtp;
}
