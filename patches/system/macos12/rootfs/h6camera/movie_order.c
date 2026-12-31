// 照片亭（Photo Booth）录像按时间顺序写帧。
// RendererController 按顺序出帧，录像时每帧丢到全局并发队列跑 _recordImage:withPixelBuffer:，加工完在同一线程发通知，
// PBVideoRecordingAdapter 的 _newFrameReady: 收到就交给 AVAssetWriter，没有保证先后。A8X 上后一帧常先做完，
// 时间倒退会让整个写入失败（-16364），影片只剩 36 字节。
// 这里在加工开始时登记这一帧的时间，交帧前等更早的帧先交完；加工照旧并行，不丢帧。
// 摄像头插件正好在照片亭进程里，由它装上；别的 App 不动。
#include <CoreFoundation/CoreFoundation.h>
#include <CoreMedia/CoreMedia.h>
#include <CoreVideo/CoreVideo.h>
#include <objc/runtime.h>
#include <pthread.h>

struct frame { CMTime time; struct frame *next; };

static void (*recordImage)(id, SEL, id, CVPixelBufferRef);
static void (*newFrameReady)(id, SEL, id);
static void (*start)(id, SEL);
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t done = PTHREAD_COND_INITIALIZER;
static struct frame *working;                   // 正在加工、还没交完的帧（各在自己线程的栈上）
static __thread struct frame *mine;             // 这个线程正在加工的帧
static CMTime last;                             // 这段影片最近交出的一帧

// 照片亭把采集时间以 {TimeValue, TimeScale} 附在像素缓冲上
static CMTime frameTime(CVPixelBufferRef pb)
{
#ifdef REFRACT_MACOS11                          // CVBufferCopyAttachment 要 macOS 12
    CFTypeRef d = pb ? CVBufferGetAttachment(pb, CFSTR("kFZFramePresentationTimeAttachmentName"), 0) : 0;
    if (d) CFRetain(d);
#else
    CFTypeRef d = pb ? CVBufferCopyAttachment(pb, CFSTR("kFZFramePresentationTimeAttachmentName"), 0) : 0;
#endif
    int64_t value = 0;
    int32_t scale = 0;
    if (d && CFGetTypeID(d) == CFDictionaryGetTypeID()) {
        CFNumberRef v = CFDictionaryGetValue(d, kCVBufferTimeValueKey), s = CFDictionaryGetValue(d, kCVBufferTimeScaleKey);
        if (v && s) {
            CFNumberGetValue(v, kCFNumberSInt64Type, &value);
            CFNumberGetValue(s, kCFNumberSInt32Type, &scale);
        }
    }
    if (d) CFRelease(d);
    return scale > 0 ? CMTimeMake(value, scale) : kCMTimeInvalid;
}

static void recordInOrder(id self, SEL cmd, id image, CVPixelBufferRef pb)
{
    struct frame f = {.time = frameTime(pb)};
    if (!CMTIME_IS_NUMERIC(f.time)) { recordImage(self, cmd, image, pb); return; }
    pthread_mutex_lock(&lock);
    f.next = working;
    working = &f;
    pthread_mutex_unlock(&lock);
    mine = &f;
    recordImage(self, cmd, image, pb);
    mine = 0;
    pthread_mutex_lock(&lock);
    struct frame **p = &working;
    while (*p != &f) p = &(*p)->next;
    *p = f.next;
    pthread_cond_broadcast(&done);
    pthread_mutex_unlock(&lock);
}

static int earlierWorking(const struct frame *f)
{
    for (struct frame *o = working; o; o = o->next)
        if (CMTimeCompare(o->time, f->time) < 0) return 1;
    return 0;
}

static void frameReadyInOrder(id self, SEL cmd, id note)
{
    if (!mine) { newFrameReady(self, cmd, note); return; }
    pthread_mutex_lock(&lock);
    while (earlierWorking(mine)) pthread_cond_wait(&done, &lock);
    // 等不到的只有一种：更早的帧连加工都还没开始。交出去会毁掉整段影片，只能不要它
    int late = CMTIME_IS_NUMERIC(last) && CMTimeCompare(mine->time, last) <= 0;
    if (!late) last = mine->time;
    pthread_mutex_unlock(&lock);
    if (!late) newFrameReady(self, cmd, note);
}

static void startMovie(id self, SEL cmd)
{
    pthread_mutex_lock(&lock);
    last = kCMTimeInvalid;
    pthread_mutex_unlock(&lock);
    start(self, cmd);
}

static Method method(const char *cls, const char *sel)
{
    Class c = objc_getClass(cls);
    return c ? class_getInstanceMethod(c, sel_registerName(sel)) : 0;
}

void KeepMovieFramesInOrder(CFStringRef app)
{
    CFStringRef id = CFBundleGetIdentifier(CFBundleGetMainBundle());
    if (recordImage || !id || !CFEqual(id, app)) return;
    Method r = method("RendererController", "_recordImage:withPixelBuffer:");
    Method n = method("PBVideoRecordingAdapter", "_newFrameReady:"), s = method("PBVideoRecordingAdapter", "start");
    if (!r || !n || !s) return;
    recordImage = (void *)method_getImplementation(r);
    newFrameReady = (void *)method_getImplementation(n);
    start = (void *)method_getImplementation(s);
    method_setImplementation(s, (IMP)startMovie);
    method_setImplementation(n, (IMP)frameReadyInOrder);
    method_setImplementation(r, (IMP)recordInOrder);
}
