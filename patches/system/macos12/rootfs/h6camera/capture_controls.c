// QuickTime 录像窗口的按钮：AVCaptureView 在 mouseUp: 里把按钮收起，鼠标再动一下又会出来；手指抬起后指针不动，
// 按钮就点不到了。单击抬起时改走 AVKit 自己的 _showControlsTemporarily（再留 3 秒）；拖动窗口、点在按钮上照旧。
// 摄像头插件正好在 QuickTime 进程里，由它装上；别的 App 不动。
#include <CoreFoundation/CoreFoundation.h>
#include <objc/message.h>
#include <objc/runtime.h>

static void (*mouseUp)(id, SEL, id);
static ptrdiff_t hideOnUp;                      // BOOL _hideControlsOnMouseUp：mouseDown: 置位
static SEL showTemporarily;

static void mouseUpKeepingControls(id self, SEL cmd, id event)
{
    BOOL *hide = (BOOL *)((char *)self + hideOnUp);
    BOOL tapped = *hide;
    *hide = NO;
    mouseUp(self, cmd, event);
    if (tapped) ((void (*)(id, SEL))objc_msgSend)(self, showTemporarily);
}

void KeepCaptureControlsAfterTap(CFStringRef app)
{
    CFStringRef id = CFBundleGetIdentifier(CFBundleGetMainBundle());
    if (mouseUp || !id || !CFEqual(id, app)) return;
    Class c = objc_getClass("AVCaptureView");
    Method m = c ? class_getInstanceMethod(c, sel_registerName("mouseUp:")) : 0;
    Ivar v = c ? class_getInstanceVariable(c, "_hideControlsOnMouseUp") : 0;
    showTemporarily = sel_registerName("_showControlsTemporarily");
    if (!m || !v || !class_getInstanceMethod(c, showTemporarily)) return;
    hideOnUp = ivar_getOffset(v);
    mouseUp = (void *)method_getImplementation(m);
    method_setImplementation(m, (IMP)mouseUpKeepingControls);
}
