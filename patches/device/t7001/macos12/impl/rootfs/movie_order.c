// 照片亭（Photo Booth）录像：每帧在并发队列里加工完就交给 AVAssetWriter，没有保证先后。A8X 上一帧要几十毫秒，
// 后一帧常先做完；时间比上一帧早的帧会让整个写入失败（-16364），影片只剩 36 字节。这里在交帧处排队，晚到的帧丢掉。
// 摄像头插件正好在照片亭进程里，由它装上；别的 App 不动。
#include <CoreFoundation/CoreFoundation.h>
#include <CoreMedia/CoreMedia.h>
#include <CoreVideo/CoreVideo.h>
#include <objc/runtime.h>
#include <os/lock.h>

static BOOL (*append)(id, SEL, CVPixelBufferRef, CMTime);
static os_unfair_lock order = OS_UNFAIR_LOCK_INIT;
static char lastKey;                            // 每个 adaptor 上一帧的时间；adaptor 释放时一起没

static BOOL appendInOrder(id self, SEL cmd, CVPixelBufferRef pb, CMTime t)
{
    os_unfair_lock_lock(&order);
    CFDataRef last = (CFDataRef)objc_getAssociatedObject(self, &lastKey);
    BOOL late = last && CMTimeCompare(t, *(const CMTime *)CFDataGetBytePtr(last)) <= 0;
    BOOL ok = late || append(self, cmd, pb, t);
    if (ok && !late) {
        CFDataRef now = CFDataCreate(0, (const UInt8 *)&t, sizeof t);
        objc_setAssociatedObject(self, &lastKey, (id)now, OBJC_ASSOCIATION_RETAIN);
        CFRelease(now);
    }
    os_unfair_lock_unlock(&order);
    return ok;
}

void KeepMovieFramesInOrder(CFStringRef app)
{
    CFStringRef id = CFBundleGetIdentifier(CFBundleGetMainBundle());
    if (append || !id || !CFEqual(id, app)) return;
    Class c = objc_getClass("AVAssetWriterInputPixelBufferAdaptor");
    Method m = c ? class_getInstanceMethod(c, sel_registerName("appendPixelBuffer:withPresentationTime:")) : 0;
    if (!m) return;
    append = (void *)method_getImplementation(m);
    method_setImplementation(m, (IMP)appendInOrder);
}
