// 长按提示圈：手指不动按够时间后，在它周围画一个圈，表示现在抬手就是右键（像 Windows 的长按提示）。
// 时机和位置由触摸插件发布（touch_plugin.c 的 com.refract.touch.longpress）；没有长按时这里不占 CPU。
#import "osk.h"
#include <notify.h>

#define SIDE 132.0                  // 点：窗口边长
#define RING 104.0                  // 点：圈的直径，约 16 毫米，比指尖大一圈才看得见

static NSPanel *panel;
static CALayer *ring;
static int turn;                    // 每次显示、收起加一：过期的收尾作废

static CAShapeLayer *circle(CGFloat width, NSColor *color) {
    CAShapeLayer *l = [CAShapeLayer layer];
    CGPathRef path = CGPathCreateWithEllipseInRect(CGRectMake((SIDE - RING) / 2, (SIDE - RING) / 2, RING, RING), NULL);
    l.path = path;
    CGPathRelease(path);
    l.frame = CGRectMake(0, 0, SIDE, SIDE);
    l.fillColor = NULL;
    l.strokeColor = color.CGColor;
    l.lineWidth = width;
    return l;
}

static void build(void) {
    panel = OSKMakePanel();
    panel.ignoresMouseEvents = YES;
    panel.hasShadow = NO;
    NSView *view = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, SIDE, SIDE)];
    view.wantsLayer = YES;
    ring = [CALayer layer];
    ring.frame = view.bounds;
    ring.opacity = 0;
    [ring addSublayer:circle(7, [NSColor colorWithWhite:0 alpha:0.45])];      // 深色底边：白底上也看得见
    [ring addSublayer:circle(4, [NSColor colorWithWhite:1 alpha:0.95])];
    [view.layer addSublayer:ring];
    panel.contentView = view;
}

static void changed(int token) {
    uint64_t state = 0;
    if (notify_get_state(token, &state) != NOTIFY_STATUS_OK) return;
    int mine = ++turn;
    if (!(state >> 63)) {
        if (!panel.visible) return;
        OSKMotion(0.15, ^{ OSKLayerAnimate(ring, @"opacity", OSKLayerNow(ring, @"opacity"), @0, 0.15, kCAMediaTimingFunctionEaseIn); },
                  ^{ if (mine == turn) [panel orderOut:nil]; });
        return;
    }
    if (!panel) build();
    NSRect screen = NSScreen.screens.firstObject.frame;
    double x = (state >> 16 & 0xFFFF) / 65535.0, y = (state & 0xFFFF) / 65535.0;
    [panel setFrame:NSMakeRect(NSMinX(screen) + x * NSWidth(screen) - SIDE / 2, NSMaxY(screen) - y * NSHeight(screen) - SIDE / 2, SIDE, SIDE)
            display:NO];
    [panel orderFrontRegardless];
    OSKMotion(0.14, ^{
        OSKLayerAnimate(ring, @"opacity", @0, @1, 0.14, kCAMediaTimingFunctionEaseOut);
        OSKLayerAnimate(ring, @"transform.scale", @0.7, @1, 0.14, kCAMediaTimingFunctionEaseOut);
    }, ^{});
}

void OSKHoldStart(void) {
    static int token;
    notify_register_dispatch("com.refract.touch.longpress", &token, dispatch_get_main_queue(), ^(int t) { changed(t); });
}
