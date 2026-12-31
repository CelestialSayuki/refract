"""触摸插件：电源键关了屏幕时触摸作废；双指滚动时一根手指断续没读数，滚动不能断、不能跳；真抬手要立即结束。在 Mac 上用假的 HID 接口跑真正的手势代码。"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).parents[1] / "patches/system/macos12/rootfs/touch/touch_plugin.c"
HARNESS = r'''
#include "%s"
#include <assert.h>
#include <stdio.h>
#define KEY(f) ((const void *)(uintptr_t)((f) + 1))
#define D(e) ((CFMutableDictionaryRef)(void *)(e))
static double scrolled; static int began, ended, buttons_down, phase_now;
static double get(IOHIDEventRef e, uint32_t f) { const void *v = NULL; double d = 0; if (CFDictionaryGetValueIfPresent(D(e), KEY(f), &v)) memcpy(&d, &v, 8); return d; }
static void put(IOHIDEventRef e, uint32_t f, double d) { const void *v; memcpy(&v, &d, 8); CFDictionarySetValue(D(e), KEY(f), v); }
#define TYPE 0xFFFF0000u
static IOHIDEventType f_type(IOHIDEventRef e) { return (IOHIDEventType)get(e, TYPE); }
static CFIndex f_int(IOHIDEventRef e, uint32_t f) { return (CFIndex)get(e, f); }
static void f_setint(IOHIDEventRef e, uint32_t f, CFIndex v) { put(e, f, (double)v); }
static IOHIDEventRef f_create(CFAllocatorRef a, IOHIDEventType t, uint64_t ts, IOOptionBits o) {
    (void)a, (void)ts, (void)o; IOHIDEventRef e = (IOHIDEventRef)CFDictionaryCreateMutable(NULL, 0, NULL, NULL); put(e, TYPE, t); return e; }
static void f_append(IOHIDEventRef e, IOHIDEventRef c, IOOptionBits o) { (void)e, (void)c, (void)o; }
static void f_phase(IOHIDEventRef e, uint16_t p) { (void)e; phase_now = p; }
static void got(void *t, void *r, void *s, IOHIDEventRef e, IOOptionBits o) {
    (void)t, (void)r, (void)s, (void)o;
    if (f_type(e) == TYPE_SCROLL) { scrolled += get(e, SCROLL_Y); began += phase_now == PHASE_BEGAN; ended += phase_now == PHASE_ENDED; phase_now = 0; }
    if (f_type(e) == TYPE_POINTER && get(e, POINTER_BUTTONS)) buttons_down++;
}
static Proxy p; static uint64_t now = 1000000000;
static void frame(int n, const int *id, const double *y) {      // y：面板归一化，-1 = 没读数
    CFMutableArrayRef a = CFArrayCreateMutable(NULL, 0, &kCFTypeArrayCallBacks);
    for (int i = 0; i < n; i++) {
        if (y[i] < 0) continue;
        IOHIDEventRef f = f_create(NULL, TYPE_DIGITIZER, 0, 0);
        put(f, DIGITIZER_TOUCH, 1), put(f, DIGITIZER_INDEX, id[i]), put(f, DIGITIZER_X, 0.4 + 0.15 * i), put(f, DIGITIZER_Y, y[i]);
        CFArrayAppendValue(a, f), CFRelease(f);
    }
    now += (uint64_t)(0.012 * 1e9 * timebase.denom / timebase.numer);
    update_contacts(&p, a, now); CFRelease(a);
    int v[MAX_CONTACTS], c = valid_contacts(&p, v);
    step(&p, v, c, now); p.last_ts = now;
}
static CFArrayRef fingers;
static CFArrayRef f_children(IOHIDEventRef e) { (void)e; return fingers; }
static uint64_t f_ts(IOHIDEventRef e) { (void)e; return now += (uint64_t)(0.012 * 1e9 * timebase.denom / timebase.numer); }
static void one(double y) {                                     // 一根手指走完整入口 touches()；y < 0 = 抬起
    IOHIDEventRef f = f_create(NULL, TYPE_DIGITIZER, 0, 0);
    put(f, DIGITIZER_TOUCH, 1), put(f, DIGITIZER_INDEX, 1), put(f, DIGITIZER_X, 0.5), put(f, DIGITIZER_Y, y);
    fingers = CFArrayCreate(NULL, (const void **)&f, y < 0 ? 0 : 1, &kCFTypeArrayCallBacks);
    touches(&p, f); CFRelease(fingers), CFRelease(f);
}
static const int ID[2] = {1, 2};
static void run(int lost_from, int lost_to) {                   // 40 帧向上推 0.2 屏，第二根手指在 [from, to) 帧没读数
    scrolled = began = ended = buttons_down = 0;
    for (int i = 0; i < 40; i++) frame(2, ID, (double[]){0.6 - i * 0.005, i >= lost_from && i < lost_to ? -1 : 0.6 - i * 0.005});
}
static void lift(void) { frame(0, ID, (double[]){0}); assert(p.mode == IDLE); }
int main(void) {
    mach_timebase_info(&timebase);
    hid = (HidApi){.get_type = f_type, .get_float = get, .get_integer = f_int, .create = f_create, .set_float = put,
                   .set_integer = f_setint, .append = f_append, .get_children = f_children, .get_timestamp = f_ts, .set_phase = f_phase};
    p.callback = got; p.scrolldir_token = p.winbuttons_token = p.screen_off_token = p.rotation_token = -1; for (int i = 0; i < REGION_COUNT; i++) p.region_token[i] = -1;
    config_defaults(&p.cfg); p.cfg.momentum = false; p.cfg.scroll_speed = 1;
    run(0, 0); lift(); double whole = scrolled; assert(fabs(whole) > 1 && began == 1 && ended == 1 && !buttons_down);
    run(1, 6); lift(); assert(began == 1 && !buttons_down);                             // 刚落下就断
    run(15, 25); assert(p.mode == SCROLL); lift();                                      // 中途断 120 ms
    assert(began == 1 && ended == 1 && !buttons_down && fabs(scrolled - whole) < fabs(whole) * 0.05);
    run(10, 40); assert(p.mode == ONE_LEFT && ended == 1);                              // 真抬了一根：到时结束，不变成拖拽
    double at = scrolled; frame(2, ID, (double[]){0.4, 0.4}); assert(p.mode == TWO_PENDING && scrolled == at);
    for (int i = 0; i < 20; i++) frame(2, ID, (double[]){0.4 - i * 0.005, 0.4 - i * 0.005});
    assert(p.mode == SCROLL && !buttons_down); lift();                                  // 再落下一根：接着滚
    buttons_down = 0;
    for (int i = 0; i < 20; i++) one(0.5 - i * 0.01);
    assert(p.mode == DRAG && buttons_down);                                             // 屏幕亮：照常拖拽
    p.screen_off_state = 1; one(0.3); assert(p.mode == IDLE && !p.buttons);             // 关屏：松开按键，手势作废
    buttons_down = 0;
    for (int i = 0; i < 20; i++) one(0.3 + i * 0.01);
    p.screen_off_state = 0; for (int i = 0; i < 20; i++) one(0.5 - i * 0.01);
    assert(!buttons_down);                                                              // 点亮时还按着的手指也不算
    one(-1); for (int i = 0; i < 20; i++) one(0.5 - i * 0.01);
    assert(buttons_down);                                                               // 重新落下才算
    puts("ok");
}
'''


@unittest.skipUnless(shutil.which("clang"), "没有 clang")
class TwoFingerTests(unittest.TestCase):
    def test_dropouts(self):
        with tempfile.TemporaryDirectory() as d:
            src, exe = Path(d) / "t.c", Path(d) / "t"
            src.write_text(HARNESS.replace("%s", str(SOURCE), 1))
            subprocess.run(["clang", "-w", "-O1", "-DREFRACT_MACOS11", str(src), "-framework", "CoreFoundation", "-framework", "IOKit", "-o", str(exe)],
                           check=True)
            done = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(done.stdout, "ok\n", done.stderr)


if __name__ == "__main__":
    unittest.main()
