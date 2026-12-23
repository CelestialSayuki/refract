#import "ui.h"
#import <QuartzCore/QuartzCore.h>

static NSColor *dyn(CGFloat light, CGFloat dark, CGFloat blueLight, CGFloat blueDark) {
    return [NSColor colorWithName:nil dynamicProvider:^NSColor *(NSAppearance *a) {
        BOOL d = [[a bestMatchFromAppearancesWithNames:@[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]] isEqual:NSAppearanceNameDarkAqua];
        CGFloat w = d ? dark : light;
        return [NSColor colorWithSRGBRed:w green:w blue:d ? blueDark : blueLight alpha:1];
    }];
}
#define DYN(l, d, bl, bd) static NSColor *c; if (!c) c = dyn(l, d, bl, bd); return c
NSColor *CBack(void) { DYN(0.949, 0.106, 0.969, 0.114); }
NSColor *CSide(void) { DYN(0.910, 0.078, 0.937, 0.086); }
NSColor *CCard(void) { DYN(1.0, 0.165, 1.0, 0.176); }
NSColor *CLine(void) { DYN(0.878, 0.235, 0.894, 0.247); }
NSColor *CFill(void) { DYN(0.890, 0.250, 0.910, 0.262); }

NSImage *Sym(NSString *name, CGFloat size, NSFontWeight weight, NSColor *color) {
    NSImageSymbolConfiguration *c = [NSImageSymbolConfiguration configurationWithPointSize:size weight:weight];
    if (color) c = [c configurationByApplyingConfiguration:[NSImageSymbolConfiguration configurationWithPaletteColors:@[color]]];
    return [[NSImage imageWithSystemSymbolName:name accessibilityDescription:nil] imageWithSymbolConfiguration:c];
}
NSTextField *Txt(NSString *s, CGFloat size, NSFontWeight weight, NSColor *color) {
    NSTextField *t = [NSTextField wrappingLabelWithString:s ?: @""];
    t.font = [NSFont systemFontOfSize:size weight:weight];
    t.textColor = color ?: NSColor.labelColor;
    t.selectable = NO;
    return t;
}
CGFloat TextHeight(NSTextField *t, CGFloat width) {
    return t.stringValue.length ? ceil([t.cell cellSizeForBounds:NSMakeRect(0, 0, width, 1e4)].height) : 0;
}
void Animate(NSTimeInterval d, void (^block)(void)) {
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
        c.duration = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion ? 0 : d;
        c.allowsImplicitAnimation = YES;
        c.timingFunction = [CAMediaTimingFunction functionWithControlPoints:0.2 :0.8 :0.2 :1];
        block();
    } completionHandler:nil];
}

@implementation NSView (Overflow)
- (NSString *)overflow { return nil; }
@end

@implementation Flip
- (BOOL)isFlipped { return YES; }
@end

@implementation Ctl
- (BOOL)isFlipped { return YES; }
- (BOOL)acceptsFirstMouse:(NSEvent *)e { return YES; }
- (BOOL)wantsHorizontal { return NO; }
- (void)dragTo:(NSPoint)p {}
- (void)tapAt:(NSPoint)p { if (self.action) self.action(); }
- (void)setPressed:(BOOL)p {
    if (p == _pressed) return;
    _pressed = p;
    [self setNeedsDisplay:YES];
}
// 事件由 PanWindow 分派，自己不处理
- (void)mouseDown:(NSEvent *)e {}
- (BOOL)isAccessibilityElement { return YES; }
- (NSAccessibilityRole)accessibilityRole { return NSAccessibilityButtonRole; }
- (NSString *)accessibilityLabel { return self.spoken; }
- (BOOL)accessibilityPerformPress {
    [self tapAt:NSMakePoint(NSMidX(self.bounds), NSMidY(self.bounds))];
    return YES;
}
@end

// 白色圆钮、分段的滑块：一个带阴影的圆角视图
@interface Knob : NSView
@property CGFloat radius;
@end
@implementation Knob
- (NSView *)hitTest:(NSPoint)p { return nil; }
- (void)drawRect:(NSRect)r {
    BOOL dark = [[self.effectiveAppearance bestMatchFromAppearancesWithNames:@[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]]
        isEqual:NSAppearanceNameDarkAqua];
    NSRect b = NSInsetRect(self.bounds, 2, 2);
    CGFloat rad = self.radius ?: NSHeight(b) / 2;
    [[NSColor colorWithWhite:0 alpha:0.10] setFill];
    [[NSBezierPath bezierPathWithRoundedRect:NSOffsetRect(b, 0, -1.2) xRadius:rad yRadius:rad] fill];
    [(self.radius && dark ? [NSColor colorWithWhite:0.44 alpha:1] : NSColor.whiteColor) setFill];
    [[NSBezierPath bezierPathWithRoundedRect:b xRadius:rad yRadius:rad] fill];
}
@end

@implementation Switch { Knob *_knob; }
- (instancetype)initWithFrame:(NSRect)f {
    if ((self = [super initWithFrame:NSMakeRect(f.origin.x, f.origin.y, 58, 34)])) {
        self.wantsLayer = YES;
        _knob = [[Knob alloc] initWithFrame:[self knobFrame]];
        [self addSubview:_knob];
    }
    return self;
}
- (NSRect)knobFrame { return NSMakeRect(_on ? 25 : 1, 1, 32, 32); }
- (BOOL)wantsUpdateLayer { return YES; }
- (void)updateLayer {
    self.layer.cornerRadius = 17;
    self.layer.backgroundColor = (_on ? NSColor.systemGreenColor : CFill()).CGColor;
}
- (void)setOn:(BOOL)on {
    if (on == _on) return;
    _on = on;
    if (!self.window) {                         // 还没上屏：直接放好
        _knob.frame = [self knobFrame];
        self.needsDisplay = YES;
        return;
    }
    __block CGColorRef color;
    [self.effectiveAppearance performAsCurrentDrawingAppearance:^{ color = CGColorRetain((on ? NSColor.systemGreenColor : CFill()).CGColor); }];
    Animate(0.22, ^{
        self->_knob.animator.frame = [self knobFrame];
        self.layer.backgroundColor = color;
    });
    CGColorRelease(color);
}
- (NSAccessibilityRole)accessibilityRole { return NSAccessibilityCheckBoxRole; }
- (id)accessibilityValue { return @(_on); }
@end

@implementation Segments {
    NSArray<NSTextField *> *_labels;
    Knob *_knob;
}
- (instancetype)initWithTitles:(NSArray<NSString *> *)titles {
    if ((self = [super initWithFrame:NSMakeRect(0, 0, 300, 44)])) {
        self.wantsLayer = YES;
        _index = -1;
        _knob = [Knob new];
        _knob.radius = 9;
        [self addSubview:_knob];
        NSMutableArray *l = [NSMutableArray new];
        for (NSString *t in titles) {
            NSTextField *f = Txt(t, 14, NSFontWeightRegular, nil);
            f.alignment = NSTextAlignmentCenter;
            f.maximumNumberOfLines = 1;
            f.lineBreakMode = NSLineBreakByTruncatingTail;
            [self addSubview:f];
            [l addObject:f];
        }
        _labels = l;
    }
    return self;
}
- (BOOL)wantsUpdateLayer { return YES; }
- (void)updateLayer {
    self.layer.cornerRadius = 11;
    self.layer.backgroundColor = CFill().CGColor;
}
- (NSString *)overflow {
    for (NSTextField *l in _labels)
        if (l.intrinsicContentSize.width > NSWidth(l.frame) + 1) return l.stringValue;
    return nil;
}
- (BOOL)fitsWidth:(CGFloat)w {
    NSDictionary *a = @{NSFontAttributeName: [NSFont systemFontOfSize:14 weight:NSFontWeightSemibold]};
    for (NSTextField *l in _labels)
        if ([l.stringValue sizeWithAttributes:a].width > w / _labels.count - 9) return NO;
    return YES;
}
- (NSRect)cell:(NSInteger)i {
    CGFloat w = NSWidth(self.bounds) / MAX(1, _labels.count);
    return NSMakeRect(i * w, 0, w, NSHeight(self.bounds));
}
- (void)layout {
    [super layout];
    for (NSUInteger i = 0; i < _labels.count; i++) {
        NSRect c = [self cell:i];
        CGFloat h = _labels[i].intrinsicContentSize.height;
        _labels[i].frame = NSMakeRect(c.origin.x, round((NSHeight(c) - h) / 2), NSWidth(c), h);
    }
    _knob.hidden = _index < 0;
    if (_index >= 0) _knob.frame = NSInsetRect([self cell:_index], 1, 1);
}
- (void)setIndex:(NSInteger)i {
    if (i == _index) return;
    BOOL first = _index < 0 || i < 0;
    _index = i;
    for (NSUInteger k = 0; k < _labels.count; k++)
        _labels[k].font = [NSFont systemFontOfSize:14 weight:(NSInteger)k == i ? NSFontWeightSemibold : NSFontWeightRegular];
    if (first) {
        self.needsLayout = YES;
        return;
    }
    Animate(0.24, ^{ self->_knob.animator.frame = NSInsetRect([self cell:i], 1, 1); });
}
- (void)tapAt:(NSPoint)p {
    NSInteger i = MAX(0, MIN((NSInteger)_labels.count - 1, (NSInteger)(p.x / (NSWidth(self.bounds) / _labels.count))));
    if (i == _index) return;
    self.index = i;
    if (self.picked) self.picked(i);
}
- (BOOL)isAccessibilityElement { return NO; }   // 标题自己能被读出来
@end

@implementation Slider { Knob *_knob; NSView *_fill, *_track; }
- (instancetype)initWithFrame:(NSRect)f {
    if ((self = [super initWithFrame:f])) {
        self.wantsLayer = YES;
        for (int i = 0; i < 2; i++) {
            NSView *v = [NSView new];
            v.wantsLayer = YES;
            v.layer.cornerRadius = 4;
            [self addSubview:v];
            if (i) _fill = v;
            else _track = v;
        }
        _knob = [Knob new];
        [self addSubview:_knob];
    }
    return self;
}
- (BOOL)wantsUpdateLayer { return YES; }
- (void)updateLayer {
    _track.layer.backgroundColor = CFill().CGColor;
    _fill.layer.backgroundColor = NSColor.controlAccentColor.CGColor;
}
- (NSView *)hitTest:(NSPoint)p { return [super hitTest:p] ? self : nil; }
- (void)layout {
    [super layout];
    CGFloat w = NSWidth(self.bounds) - 34, x = 17 + w * _value, y = NSMidY(self.bounds);
    _track.frame = NSMakeRect(13, y - 4, w + 8, 8);
    _fill.frame = NSMakeRect(13, y - 4, x - 13, 8);
    _knob.frame = NSMakeRect(x - 17, y - 17, 34, 34);
}
- (void)setValue:(double)v {
    v = MIN(MAX(v, 0), 1);
    if (fabs(v - _value) < 1e-6) return;
    _value = v;
    self.needsLayout = YES;
}
- (BOOL)wantsHorizontal { return YES; }
- (void)dragTo:(NSPoint)p {
    self.value = (p.x - 17) / MAX(1, NSWidth(self.bounds) - 34);
    if (self.changed) self.changed(_value, NO);
}
- (void)tapAt:(NSPoint)p {
    [self dragTo:p];
    if (self.changed) self.changed(_value, YES);
}
- (NSAccessibilityRole)accessibilityRole { return NSAccessibilitySliderRole; }
- (id)accessibilityValue { return @(_value); }
- (BOOL)accessibilityPerformIncrement { return [self nudge:0.1]; }
- (BOOL)accessibilityPerformDecrement { return [self nudge:-0.1]; }
- (BOOL)nudge:(double)d {
    self.value = _value + d;
    if (self.changed) self.changed(_value, YES);
    return YES;
}
@end

@implementation Card
- (instancetype)initWithFrame:(NSRect)f {
    if ((self = [super initWithFrame:f])) {
        _rows = [NSMutableArray new];
        self.wantsLayer = YES;
        self.layerContentsRedrawPolicy = NSViewLayerContentsRedrawOnSetNeedsDisplay;
    }
    return self;
}
- (void)drawRect:(NSRect)r {
    [CCard() setFill];
    [[NSBezierPath bezierPathWithRoundedRect:self.bounds xRadius:14 yRadius:14] fill];
    [CLine() setFill];
    for (NSUInteger i = 1; i < _rows.count; i++)
        NSRectFill(NSMakeRect(18, NSMinY(_rows[i].frame), NSWidth(self.bounds) - 18, 0.5));
}
@end

// ---- 手势 ----
#define SLOP 8.0
@implementation PanWindow {
    Ctl *_ctl;
    NSScrollView *_scroll;
    NSPoint _start, _last;
    CGFloat _startY, _speed;
    NSTimeInterval _lastTime;
    BOOL _down, _panning, _sliding;
    NSTimer *_glide;
}
static id ancestor(NSView *v, Class c) {
    while (v && ![v isKindOfClass:c]) v = v.superview;
    return v;
}
- (void)sendEvent:(NSEvent *)e {
    if (e.type == NSEventTypeLeftMouseDown && [self beginAt:e]) return;
    if (_down && e.type == NSEventTypeLeftMouseDragged) { [self moveTo:e]; return; }
    if (_down && e.type == NSEventTypeLeftMouseUp) { [self endAt:e]; return; }
    if (e.type == NSEventTypeScrollWheel) [self stopGlide];
    [super sendEvent:e];
}
- (BOOL)beginAt:(NSEvent *)e {
    NSView *root = self.contentView.superview ?: self.contentView;
    NSView *hit = [root hitTest:[root convertPoint:e.locationInWindow fromView:nil]];
    [self stopGlide];
    _ctl = ancestor(hit, Ctl.class);
    _scroll = ancestor(hit, NSScrollView.class);
    if (!_ctl && !_scroll) return NO;           // 标题栏、红黄绿按钮、侧栏空白：照系统的来
    if (!self.isKeyWindow) {
        [NSApp activateIgnoringOtherApps:YES];
        [self makeKeyAndOrderFront:nil];
    }
    _down = YES;
    _panning = _sliding = NO;
    _start = _last = e.locationInWindow;
    _lastTime = e.timestamp;
    _speed = 0;
    _startY = _scroll.contentView.bounds.origin.y;
    _ctl.pressed = YES;
    return YES;
}
- (CGFloat)maxY { return MAX(0, NSHeight(_scroll.documentView.frame) - NSHeight(_scroll.contentView.bounds)); }
- (void)scrollTo:(CGFloat)y {
    CGFloat m = [self maxY];
    if (y < 0) y = y / 3;                       // 两头拉过界：阻尼
    else if (y > m) y = m + (y - m) / 3;
    [_scroll.contentView setBoundsOrigin:NSMakePoint(0, y)];
    [_scroll reflectScrolledClipView:_scroll.contentView];
}
- (void)moveTo:(NSEvent *)e {
    NSPoint p = e.locationInWindow;
    CGFloat dx = p.x - _start.x, dy = p.y - _start.y;
    if (!_panning && !_sliding) {
        if (hypot(dx, dy) < SLOP) return;
        if (_ctl.wantsHorizontal && fabs(dx) >= fabs(dy)) _sliding = YES;
        else {
            _ctl.pressed = NO;
            _panning = YES;
        }
    }
    if (_sliding) {
        [_ctl dragTo:[_ctl convertPoint:p fromView:nil]];
        return;
    }
    if (!_scroll) return;
    double dt = MAX(e.timestamp - _lastTime, 0.001);
    _speed = _speed * 0.6 + (p.y - _last.y) / dt * 0.4;
    _last = p;
    _lastTime = e.timestamp;
    [self scrollTo:_startY + dy];
}
- (void)endAt:(NSEvent *)e {
    _down = NO;
    Ctl *c = _ctl;
    _ctl = nil;
    if (_panning) {
        if (_scroll) [self glideFrom:e.timestamp - _lastTime > 0.08 ? 0 : _speed];
        return;
    }
    NSPoint p = [c convertPoint:e.locationInWindow fromView:nil];
    if (_sliding || NSPointInRect(p, NSInsetRect(c.bounds, -10, -10))) [c tapAt:p];
    // 轻点时按下、抬起几乎同时到：留一会儿高亮再退
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 90 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{ c.pressed = NO; });
}
- (void)stopGlide {
    [_glide invalidate];
    _glide = nil;
}
- (void)glideFrom:(CGFloat)speed {
    NSScrollView *s = _scroll;
    __block CGFloat v = MAX(-4000, MIN(4000, speed)), y = s.contentView.bounds.origin.y;
    __block CFTimeInterval last = CACurrentMediaTime();
    __weak PanWindow *w = self;
    _glide = [NSTimer timerWithTimeInterval:1 / 60.0 repeats:YES block:^(NSTimer *t) {
        PanWindow *me = w;
        if (!me) { [t invalidate]; return; }
        CFTimeInterval now = CACurrentMediaTime();
        double dt = MIN(now - last, 0.05);
        last = now;
        CGFloat m = [me maxY];
        CGFloat edge = y < 0 ? 0 : y > m ? m : y;
        if (edge != y) {                        // 过界：弹回去
            v *= exp(-dt * 18);
            y += v * dt + (edge - y) * (1 - exp(-dt * 14));
            if (fabs(y - edge) < 0.5 && fabs(v) < 20) y = edge, v = 0;
        } else {
            v *= exp(-dt * 2.4);
            y += v * dt;
        }
        [s.contentView setBoundsOrigin:NSMakePoint(0, round(y * 2) / 2)];
        [s reflectScrolledClipView:s.contentView];
        if (fabs(v) < 8 && y >= 0 && y <= m) [me stopGlide];
    }];
    [NSRunLoop.mainRunLoop addTimer:_glide forMode:NSRunLoopCommonModes];
}
@end
