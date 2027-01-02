// Refract.app：把这台 iPad 当平板还是当电脑用，一处调好。界面全部原生绘制，不常驻。
//   --keyboard 等：直接打开那一页；命令行（排错用）：--read，--set 键 值，--profile 名字，--restore，--diagnostic，--capture 目录
#import "ui.h"
#import "intel.h"
#import "settings.h"
#import "status.h"
#import <QuartzCore/QuartzCore.h>
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <notify.h>
#include <sys/sysctl.h>

// ---- 一行设置 ----
@interface Row : Ctl
@property (strong) NSView *accessory, *below;   // 右边的开关等 / 下面整宽的分段、滑块
@property (copy) void (^refresh)(Row *r);
@property (nonatomic) BOOL off;                  // 现在不起作用：变淡、按不动
@property (strong) NSTextField *title, *note, *value;
@property (strong) NSImageView *icon;
- (CGFloat)layoutForWidth:(CGFloat)w;
@end
@implementation Row
- (void)drawRect:(NSRect)r {
    if (!self.pressed || !self.action) return;
    [[CFill() colorWithAlphaComponent:0.6] setFill];
    [[NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.bounds, 4, 4) xRadius:11 yRadius:11] fill];
}
- (void)setOff:(BOOL)o {
    if (o == _off) return;
    _off = o;
    if (self.window) Animate(0.2, ^{ self.animator.alphaValue = o ? 0.38 : 1; });
    else self.alphaValue = o ? 0.38 : 1;
}
- (NSView *)hitTest:(NSPoint)p { return _off ? nil : [super hitTest:p]; }
// 手指落在开关旁边也算按开关，不算按这一行
- (void)tapAt:(NSPoint)p {
    if ([_accessory isKindOfClass:Ctl.class] && p.x > NSMinX(_accessory.frame) - 14) [(Ctl *)_accessory tapAt:NSZeroPoint];
    else [super tapAt:p];
}
// 分段、滑块能放在标题右边、又不比放在下面高，就放右边：页面短了，尽量不用滚动
- (CGFloat)layoutForWidth:(CGFloat)w {
    CGFloat x = 18, right = w - 18;
    if (_below) {
        CGFloat bw = floor((w - 36) * 0.64), tw = w - 36 - bw - 18, wide = w - 36;
        BOOL fits = w >= 480 && (![_below isKindOfClass:Segments.class] || [(Segments *)_below fitsWidth:bw]);
        CGFloat th = TextHeight(_title, tw), nh = _note ? TextHeight(_note, tw) + 3 : _value.stringValue.length ? 21 : 0, side = MAX(62, th + nh + 22);
        CGFloat stacked = MAX(56, TextHeight(_title, wide) + (_note ? TextHeight(_note, wide) + 3 : 0) + 24) + 52;
        if (fits && side <= stacked) {
            CGFloat y = round((side - th - nh) / 2);
            _title.frame = NSMakeRect(x, y, tw, th);
            if (_note) _note.frame = NSMakeRect(x, y + th + 3, tw, nh - 3);
            else if (_value) _value.frame = NSMakeRect(x, y + th + 3, tw, 18);
            _below.frame = NSMakeRect(right - bw, round((side - 44) / 2), bw, 44);
            return side;
        }
    }
    CGFloat acc = 0;
    if (_icon) x += 40;
    if (_accessory) acc = NSWidth(_accessory.frame) + 14;
    if (_value) {
        [_value sizeToFit];
        acc += NSWidth(_value.frame) + 8;
    }
    CGFloat tw = right - x - acc, th = TextHeight(_title, tw), nh = _note ? TextHeight(_note, tw) + 3 : 0;
    CGFloat top = MAX(56, th + nh + 24), y = round((top - th - nh) / 2);
    _title.frame = NSMakeRect(x, y, tw, th);
    if (_note) _note.frame = NSMakeRect(x, y + th + 3, tw, nh - 3);
    if (_icon) _icon.frame = NSMakeRect(18, round((top - 28) / 2), 28, 28);
    if (_accessory) [_accessory setFrameOrigin:NSMakePoint(right - NSWidth(_accessory.frame), round((top - NSHeight(_accessory.frame)) / 2))];
    if (_value) [_value setFrameOrigin:NSMakePoint(right - NSWidth(_value.frame) - (_accessory ? NSWidth(_accessory.frame) + 8 : 0),
                                                   round((top - NSHeight(_value.frame)) / 2))];
    if (!_below) return top;
    _below.frame = NSMakeRect(18, top - 6, w - 36, 44);
    return top + 52;
}
- (NSAccessibilityRole)accessibilityRole { return self.action ? NSAccessibilityButtonRole : NSAccessibilityGroupRole; }
- (NSString *)accessibilityLabel { return self.title.stringValue; }
- (BOOL)isAccessibilityEnabled { return !_off; }
- (NSArray *)accessibilityChildren { return _off ? @[] : self.below ? @[self.below] : self.accessory ? @[self.accessory] : @[]; }
@end

// ---- 平板 / 电脑 两张大卡片 ----
@interface ProfileCard : Ctl
@property (copy) NSString *name, *title, *note;
@property (nonatomic) BOOL chosen;
@end
@implementation ProfileCard
- (void)setChosen:(BOOL)c {
    if (c == _chosen) return;
    _chosen = c;
    [self setNeedsDisplay:YES];
}
- (NSString *)overflow {
    CGFloat h = [_note boundingRectWithSize:NSMakeSize(NSWidth(self.bounds) - 40, 500) options:NSStringDrawingUsesLineFragmentOrigin
                                 attributes:@{NSFontAttributeName: [NSFont systemFontOfSize:13]}].size.height;
    return h > 40 ? _note : nil;
}
- (void)drawRect:(NSRect)dirty {
    NSRect b = NSInsetRect(self.bounds, 2, 2);
    BOOL tablet = [_name isEqual:@"tablet"];
    NSBezierPath *p = [NSBezierPath bezierPathWithRoundedRect:b xRadius:18 yRadius:18];
    [CCard() setFill];
    [p fill];
    [NSGraphicsContext saveGraphicsState];
    [p addClip];
    NSRect art = NSMakeRect(b.origin.x, b.origin.y, NSWidth(b), 112);
    NSColor *c1 = tablet ? [NSColor colorWithSRGBRed:0.36 green:0.42 blue:0.98 alpha:1] : [NSColor colorWithSRGBRed:0.98 green:0.52 blue:0.28 alpha:1];
    NSColor *c2 = tablet ? [NSColor colorWithSRGBRed:0.62 green:0.35 blue:0.95 alpha:1] : [NSColor colorWithSRGBRed:0.93 green:0.29 blue:0.45 alpha:1];
    [[[NSGradient alloc] initWithStartingColor:c1 endingColor:c2] drawInRect:art angle:35];
    [self drawArt:art tablet:tablet];
    if (self.pressed) {
        [[NSColor colorWithWhite:0 alpha:0.12] setFill];
        NSRectFillUsingOperation(b, NSCompositingOperationSourceOver);
    }
    [NSGraphicsContext restoreGraphicsState];
    CGFloat x = b.origin.x + 18, w = NSWidth(b) - 36;
    [_title drawInRect:NSMakeRect(x, 124, w - 34, 26) withAttributes:@{
        NSFontAttributeName: [NSFont systemFontOfSize:19 weight:NSFontWeightSemibold], NSForegroundColorAttributeName: NSColor.labelColor}];
    [_note drawInRect:NSMakeRect(x, 151, w, 40) withAttributes:@{
        NSFontAttributeName: [NSFont systemFontOfSize:13], NSForegroundColorAttributeName: NSColor.secondaryLabelColor}];
    if (_chosen) {
        [NSColor.controlAccentColor setStroke];
        p.lineWidth = 3;
        [p stroke];
        NSImage *ok = Sym(@"checkmark.circle.fill", 21, NSFontWeightSemibold, NSColor.controlAccentColor);
        [ok drawInRect:NSMakeRect(NSMaxX(b) - 18 - ok.size.width, 125, ok.size.width, ok.size.height) fromRect:NSZeroRect
             operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
    }
}
static void rr(NSRect r, CGFloat radius, NSColor *c) {
    [c setFill];
    [[NSBezierPath bezierPathWithRoundedRect:r xRadius:radius yRadius:radius] fill];
}
// 画一台 iPad：平板 = 手指推着的圆钮，电脑 = 支着、前面有键盘和鼠标
- (void)drawArt:(NSRect)a tablet:(BOOL)tablet {
    NSColor *white = NSColor.whiteColor, *dark = [NSColor colorWithWhite:0.08 alpha:0.9];
    CGFloat cx = NSMidX(a);
    if (tablet) {
        NSRect body = NSMakeRect(cx - 62, 14, 124, 88);
        rr(body, 11, dark);
        NSRect screen = NSInsetRect(body, 7, 7);
        rr(screen, 4, [NSColor colorWithWhite:1 alpha:0.94]);
        for (int i = 0; i < 4; i++) rr(NSMakeRect(screen.origin.x + 10, screen.origin.y + 11 + i * 14, i == 3 ? 40 : 66, 6), 3, [NSColor colorWithWhite:0.80 alpha:1]);
        rr(NSMakeRect(NSMaxX(screen) - 25, screen.origin.y + 27, 18, 18), 9, [NSColor colorWithSRGBRed:0.42 green:0.40 blue:0.97 alpha:1]);
        NSImage *hand = Sym(@"hand.point.up.left.fill", 32, NSFontWeightRegular, white);
        [hand drawInRect:NSMakeRect(NSMaxX(screen) - 17, screen.origin.y + 38, hand.size.width, hand.size.height) fromRect:NSZeroRect
               operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
    } else {
        NSRect body = NSMakeRect(cx - 50, 8, 100, 68);
        rr(body, 8, dark);
        NSRect screen = NSInsetRect(body, 5, 5);
        rr(screen, 3, [NSColor colorWithWhite:1 alpha:0.94]);
        rr(NSMakeRect(screen.origin.x + 8, screen.origin.y + 8, 46, 34), 3, [NSColor colorWithWhite:0.80 alpha:1]);
        rr(NSMakeRect(screen.origin.x + 32, screen.origin.y + 20, 48, 32), 3, [NSColor colorWithSRGBRed:0.96 green:0.42 blue:0.36 alpha:1]);
        rr(NSMakeRect(cx - 64, 82, 104, 24), 5, white);
        for (int r = 0; r < 2; r++)
            for (int k = 0; k < 9; k++) rr(NSMakeRect(cx - 59 + k * 10.6, 86 + r * 8.4, 8.4, 6.4), 1.5, [NSColor colorWithWhite:0.80 alpha:1]);
        rr(NSMakeRect(cx + 48, 82, 16, 24), 8, white);
        rr(NSMakeRect(cx + 55, 86, 2, 6), 1, [NSColor colorWithWhite:0.7 alpha:1]);
    }
}
- (NSString *)accessibilityLabel { return [NSString stringWithFormat:@"%@. %@", _title, _note]; }
- (id)accessibilityValue { return @(_chosen); }
@end

// ---- 首页的快捷方块 ----
@interface Tile : Ctl
@property (copy) NSString *symbol, *title;
@property (nonatomic) BOOL on;
@property (copy) void (^refresh)(Tile *t);
@end
@implementation Tile
- (void)setOn:(BOOL)o {
    if (o == _on) return;
    _on = o;
    [self setNeedsDisplay:YES];
}
- (void)drawRect:(NSRect)r {
    NSColor *fill = _on ? NSColor.controlAccentColor : CCard(), *ink = _on ? NSColor.whiteColor : NSColor.labelColor;
    rr(self.bounds, 14, self.pressed ? [fill blendedColorWithFraction:0.15 ofColor:NSColor.blackColor] ?: fill : fill);
    NSImage *i = Sym(_symbol, 19, NSFontWeightMedium, ink);
    [i drawInRect:NSMakeRect(30 - i.size.width / 2, round((NSHeight(self.bounds) - i.size.height) / 2), i.size.width, i.size.height)
         fromRect:NSZeroRect operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
    NSMutableParagraphStyle *ps = [NSMutableParagraphStyle new];
    ps.lineBreakMode = NSLineBreakByWordWrapping;
    NSDictionary *at = @{NSFontAttributeName: [NSFont systemFontOfSize:14 weight:NSFontWeightMedium],
                         NSForegroundColorAttributeName: ink, NSParagraphStyleAttributeName: ps};
    CGFloat w = NSWidth(self.bounds) - 66;
    CGFloat h = ceil([_title boundingRectWithSize:NSMakeSize(w, 60) options:NSStringDrawingUsesLineFragmentOrigin attributes:at].size.height);
    [_title drawWithRect:NSMakeRect(54, round((NSHeight(self.bounds) - h) / 2), w, h) options:NSStringDrawingUsesLineFragmentOrigin attributes:at];
}
- (NSString *)accessibilityLabel { return _title; }
- (id)accessibilityValue { return @(_on); }
@end

@interface Side : Flip
@end
@implementation Side
- (void)drawRect:(NSRect)r { [CSide() setFill]; NSRectFill(self.bounds); }
@end

// ---- 侧栏的一项 ----
@interface SideItem : Ctl
@property (copy) NSString *symbol, *title;
@property (strong) NSColor *tint;
@property (nonatomic) BOOL chosen;
@end
@implementation SideItem
- (void)setChosen:(BOOL)c {
    if (c == _chosen) return;
    _chosen = c;
    [self setNeedsDisplay:YES];
}
- (NSString *)overflow {
    return [_title sizeWithAttributes:@{NSFontAttributeName: [NSFont systemFontOfSize:15 weight:NSFontWeightSemibold]}].width >
        NSWidth(self.bounds) - 54 ? _title : nil;
}
- (void)drawRect:(NSRect)r {
    if (_chosen) rr(self.bounds, 11, NSColor.controlAccentColor);
    else if (self.pressed) rr(self.bounds, 11, CFill());
    CGFloat h = NSHeight(self.bounds);
    NSRect box = NSMakeRect(10, (h - 28) / 2, 28, 28);
    rr(box, 7, _chosen ? [NSColor colorWithWhite:1 alpha:0.22] : _tint);
    NSImage *i = Sym(_symbol, 14, NSFontWeightMedium, NSColor.whiteColor);
    [i drawInRect:NSMakeRect(NSMidX(box) - i.size.width / 2, NSMidY(box) - i.size.height / 2, i.size.width, i.size.height)
         fromRect:NSZeroRect operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
    NSDictionary *at = @{NSFontAttributeName: [NSFont systemFontOfSize:15 weight:_chosen ? NSFontWeightSemibold : NSFontWeightRegular],
                         NSForegroundColorAttributeName: _chosen ? NSColor.whiteColor : NSColor.labelColor};
    CGFloat th = [_title sizeWithAttributes:at].height;
    [_title drawAtPoint:NSMakePoint(48, round((h - th) / 2)) withAttributes:at];
}
- (NSString *)accessibilityLabel { return _title; }
@end

// ---- 一页：从上到下排的视图，refresh 时各控件自己取值 ----
@interface Pane : Flip
@property (strong) NSMutableArray<NSView *> *items;
@property (strong) NSMutableArray<void (^)(void)> *refreshers;
- (CGFloat)relayout:(CGFloat)w;
@end
@implementation Pane
- (instancetype)init {
    if ((self = [super init])) {
        _items = [NSMutableArray new];
        _refreshers = [NSMutableArray new];
    }
    return self;
}
- (void)add:(NSView *)v { [_items addObject:v]; [self addSubview:v]; }
- (void)head:(NSString *)s {
    NSTextField *t = Txt(s, 28, NSFontWeightBold, nil);
    t.tag = 1;
    [self add:t];
}
- (void)section:(NSString *)s {
    NSTextField *t = Txt(s, 13, NSFontWeightSemibold, NSColor.secondaryLabelColor);
    t.tag = 2;
    [self add:t];
}
- (void)foot:(NSString *)s {
    NSTextField *t = Txt(s, 13, NSFontWeightRegular, NSColor.secondaryLabelColor);
    t.tag = 3;
    [self add:t];
}
- (Card *)card { Card *c = [[Card alloc] initWithFrame:NSZeroRect]; [self add:c]; return c; }
- (void)refresh { for (void (^r)(void) in _refreshers) r(); }
- (CGFloat)relayout:(CGFloat)full {
    CGFloat w = MIN(full - 44, 700), x = round((full - w) / 2), y = 26;
    for (NSUInteger i = 0; i < _items.count; i++) {
        NSView *v = _items[i];
        if ([v isKindOfClass:NSTextField.class]) {
            NSInteger tag = v.tag;
            CGFloat inset = tag == 1 ? 2 : 18, h = TextHeight((NSTextField *)v, w - 2 * inset);
            if (tag == 2) y += 12;
            if (tag == 3) y -= 6;
            v.frame = NSMakeRect(x + inset, y, w - 2 * inset, h);
            y += h + (tag == 1 ? 14 : tag == 2 ? 7 : 12);
        } else if ([v isKindOfClass:Card.class]) {
            Card *c = (Card *)v;
            CGFloat cy = 0;
            for (Row *r in c.rows) {
                CGFloat h = [r layoutForWidth:w];
                r.frame = NSMakeRect(0, cy, w, h);
                cy += h;
            }
            c.frame = NSMakeRect(x, y, w, cy);
            [c setNeedsDisplay:YES];
            y += cy + 14;
        } else {                                // 并排的一组（卡片、方块）：两列
            NSArray *subs = v.subviews;
            CGFloat h = [subs.firstObject isKindOfClass:ProfileCard.class] ? 200 : [v isKindOfClass:StatusGrid.class] ? 112 : 62, g = 12, cw = (w - g) / 2;
            for (NSUInteger k = 0; k < subs.count; k++)
                [subs[k] setFrame:NSMakeRect((k % 2) * (cw + g), (k / 2) * (h + g), cw, h)];
            CGFloat total = (subs.count + 1) / 2 * (h + g) - g;
            v.frame = NSMakeRect(x, y, w, total);
            y += total + 14;
        }
    }
    return y + 14;
}
@end

static double toLog(double v, double lo, double hi) { return log(v / lo) / log(hi / lo); }
static double fromLog(double t, double lo, double hi) { return lo * pow(hi / lo, t); }

static NSString *appName(NSURL *app) {          // “显示所有扩展名”打开时，系统给的名字带 .app
    NSString *n = [NSFileManager.defaultManager displayNameAtPath:app.path];
    return [n.pathExtension isEqual:@"app"] ? n.stringByDeletingPathExtension : n;
}

@interface App : NSObject <NSApplicationDelegate, NSWindowDelegate>
@end
@implementation App {
    PanWindow *_window;
    Flip *_side, *_main;
    NSScrollView *_scroll;
    Pane *_pane;
    NSMutableArray<SideItem *> *_sideItems;
    NSArray<NSDictionary *> *_pages;
    NSInteger _page;
    NSTextField *_toast;
    NSView *_toastBox;
    NSString *_wanted;
}
- (instancetype)initWithPage:(NSString *)page {
    if ((self = [super init])) _wanted = page;
    return self;
}

// ---- 行的各种写法 ----
- (Row *)row:(Card *)c title:(NSString *)t note:(NSString *)n {
    Row *r = [Row new];
    r.title = Txt(t, 16, NSFontWeightRegular, nil);
    [r addSubview:r.title];
    if (n) {
        r.note = Txt(n, 13, NSFontWeightRegular, NSColor.secondaryLabelColor);
        [r addSubview:r.note];
    }
    [c.rows addObject:r];
    [c addSubview:r];
    return r;
}
- (Row *)toggle:(Card *)c title:(NSString *)t note:(NSString *)n key:(NSString *)key on:(id)on off:(id)off {
    Row *r = [self row:c title:t note:n];
    Switch *s = [Switch new];
    s.spoken = t;
    r.accessory = s;
    [r addSubview:s];
    __weak Switch *ws = s;
    r.action = s.action = ^{ RSet(key, ws.on ? off : on); };
    [_pane.refreshers addObject:^{ ws.on = ![RGet(key) isEqual:off]; }];
    return r;
}
- (Row *)toggle:(Card *)c title:(NSString *)t note:(NSString *)n key:(NSString *)key {
    return [self toggle:c title:t note:n key:key on:@YES off:@NO];
}
- (Row *)choice:(Card *)c title:(NSString *)t note:(NSString *)n key:(NSString *)key names:(NSArray *)names values:(NSArray *)values {
    Row *r = [self row:c title:t note:n];
    Segments *s = [[Segments alloc] initWithTitles:names];
    r.below = s;
    [r addSubview:s];
    s.picked = ^(NSInteger i) { RSet(key, values[i]); };
    BOOL minutes = [key hasPrefix:@"power."];   // 时间可能在别处设成了表里没有的值：写在标题下面
    if (minutes) {
        r.value = Txt(@"", 14, NSFontWeightRegular, NSColor.secondaryLabelColor);
        [r addSubview:r.value];
    }
    __weak Segments *ws = s;
    __weak Row *wr = r;
    [_pane.refreshers addObject:^{
        NSUInteger i = [values indexOfObject:RGet(key)];
        ws.index = i == NSNotFound ? -1 : (NSInteger)i;
        if (!minutes) return;
        wr.value.stringValue = i == NSNotFound ? [NSString stringWithFormat:@"%d min", [RGet(key) intValue]] : @"";
        [wr layoutForWidth:NSWidth(wr.frame)];
    }];
    return r;
}
- (Row *)slider:(Card *)c title:(NSString *)t key:(NSString *)key min:(double)lo max:(double)hi {
    Row *r = [self row:c title:t note:nil];
    Slider *s = [Slider new];
    s.spoken = t;
    r.below = s;
    [r addSubview:s];
    r.value = Txt(@"", 14, NSFontWeightRegular, NSColor.secondaryLabelColor);
    [r addSubview:r.value];
    __weak Slider *ws = s;
    __weak Row *wr = r;
    void (^show)(void) = ^{
        double v = ws.value;
        wr.value.stringValue = v < 0.2 ? L(@"Very slow") : v < 0.42 ? L(@"Slow")
            : v < 0.6 ? L(@"Normal") : v < 0.82 ? L(@"Fast") : L(@"Very fast");
        [wr layoutForWidth:NSWidth(wr.frame)];
    };
    s.changed = ^(double v, BOOL final) {
        show();
        if (final) RSet(key, @(round(fromLog(v, lo, hi) * 1000) / 1000));
    };
    [_pane.refreshers addObject:^{ ws.value = toLog([RGet(key) doubleValue], lo, hi); show(); }];
    return r;
}
- (void)button:(Card *)c title:(NSString *)t note:(NSString *)n symbol:(NSString *)sym action:(void (^)(void))a {
    Row *r = [self row:c title:t note:n];
    r.icon = [NSImageView imageViewWithImage:Sym(sym, 18, NSFontWeightMedium, NSColor.controlAccentColor)];
    [r addSubview:r.icon];
    r.action = a;
}
- (void)info:(Card *)c title:(NSString *)t value:(NSString *(^)(void))v {
    Row *r = [self row:c title:t note:nil];
    r.value = Txt(@"", 15, NSFontWeightRegular, NSColor.secondaryLabelColor);
    r.value.selectable = YES;
    [r addSubview:r.value];
    __weak Row *wr = r;
    [_pane.refreshers addObject:^{ wr.value.stringValue = v(); [wr layoutForWidth:NSWidth(wr.frame)]; }];
}

- (BOOL)ask:(NSString *)question info:(NSString *)info {
    NSAlert *a = [NSAlert new];
    a.messageText = question;
    a.informativeText = info;
    [a addButtonWithTitle:L(@"Continue")];
    [a addButtonWithTitle:L(@"Cancel")];
    return [a runModal] == NSAlertFirstButtonReturn;
}

// ---- 各页 ----
- (void)home {
    [_pane head:L(@"How do you use this iPad?")];
    Flip *cards = [Flip new];
    NSArray *defs = @[
        @[@"tablet", L(@"Tablet"),
          L(@"By finger: easy scrolling, keyboard at hand.")],
        @[@"computer", L(@"Computer"),
          L(@"Keyboard and mouse: nothing floating, landscape.")]];
    for (NSArray *d in defs) {
        ProfileCard *p = [ProfileCard new];
        p.name = d[0]; p.title = d[1]; p.note = d[2];
        [cards addSubview:p];
        NSString *name = d[0];
        __weak ProfileCard *wp = p;
        __weak App *me = self;
        p.action = ^{                           // 自己调过的先问一声；两张卡片之间来回换不用问
            if (!RActiveProfile() && ![me ask:[NSString stringWithFormat:L(@"Switch to “%@”?"), wp.title]
                                         info:L(@"Your own choices for the floating button, scrolling, rotation and window buttons will be replaced.")]) return;
            RApply(RProfile(name));
        };
        [_pane.refreshers addObject:^{ wp.chosen = [RActiveProfile() isEqual:name]; }];
    }
    [_pane add:cards];
    NSTextField *hint = Txt(@"", 13, NSFontWeightRegular, NSColor.secondaryLabelColor);
    hint.tag = 3;
    [_pane add:hint];
    [_pane.refreshers addObject:^{
        hint.stringValue = RActiveProfile() ? L(@"Everything stays adjustable, item by item.")
                                            : L(@"Custom settings: touch a card to start from it.");
    }];
    [_pane section:L(@"SHORTCUTS")];
    Flip *tiles = [Flip new];
    void (^tile)(NSString *, NSString *, NSString *, id, id) = ^(NSString *sym, NSString *title, NSString *key, id on, id off) {
        Tile *t = [Tile new];
        t.symbol = sym; t.title = title;
        [tiles addSubview:t];
        __weak Tile *wt = t;
        t.action = ^{ RSet(key, wt.on ? off : on); };
        [self->_pane.refreshers addObject:^{ wt.on = ![RGet(key) isEqual:off]; }];
    };
    tile(@"circle.circle", L(@"Floating button"), @"osk.LauncherMode", @"both", @"menubar");
    tile(@"hand.draw", L(@"One-finger scrolling"), @"touch.OneFingerScroll", @YES, @NO);
    tile(@"rotate.right", L(@"Portrait rotation"), @"rotate.AllowPortrait", @YES, @NO);
    Tile *k = [Tile new];
    k.symbol = @"keyboard"; k.title = L(@"Show or hide the keyboard");
    k.action = ^{ notify_post("com.refract.osk.toggle"); };
    [tiles addSubview:k];
    [_pane add:tiles];
}

- (void)keyboard {
    [_pane head:L(@"Keyboard")];
    Card *c = [_pane card];
    [self choice:c title:L(@"Size") note:nil key:@"osk.Scale"
           names:@[L(@"Small"), L(@"Medium"), L(@"Large")] values:@[@0, @1, @2]];
    [self choice:c title:L(@"To type the password")
            note:L(@"At login and on the lock screen.") key:@"osk.PasswordKeyboard"
           names:@[L(@"Letters"), L(@"Digits only")] values:@[@"full", @"pad"]];
    [_pane section:L(@"FLOATING BUTTON")];
    c = [_pane card];
    [self toggle:c title:L(@"Show the button")
            note:L(@"Drag it onto the ✕ at the bottom to hide it. The keyboard then opens from the menu bar icon.")
             key:@"osk.LauncherMode" on:@"both" off:@"menubar"];
    Row *keep = [self toggle:c title:L(@"Keep it while the keyboard is open") note:nil
             key:@"osk.ButtonWhileKeyboardShown"];
    Row *drag = [self choice:c title:L(@"Dragging the button")
            note:L(@"As a joystick: hold still first to move it.")
             key:@"osk.ButtonDrag"
           names:@[L(@"Moves it"), L(@"Scrolls (joystick)")] values:@[@"move", @"scroll"]];
    Row *speed = [self slider:c title:L(@"Joystick speed") key:@"osk.ButtonScrollSpeed" min:0.25 max:3];
    __weak Row *wk = keep, *wd = drag, *wv = speed;
    [_pane.refreshers addObject:^{
        BOOL hidden = [RGet(@"osk.LauncherMode") isEqual:@"menubar"];
        wk.off = wd.off = hidden;
        wv.off = hidden || ![RGet(@"osk.ButtonDrag") isEqual:@"scroll"];
    }];
}

- (void)touch {
    [_pane head:L(@"Touch")];
    Card *c = [_pane card];
    [self choice:c title:L(@"Sliding one finger")
            note:L(@"When it scrolls: hold still first to drag.")
             key:@"touch.OneFingerScroll"
           names:@[L(@"Scrolls, like an iPad"), L(@"Acts as a mouse")] values:@[@YES, @NO]];
    [self slider:c title:L(@"Scrolling speed") key:@"touch.ScrollSpeed" min:0.02 max:0.5];
    [self toggle:c title:L(@"Keep gliding after a flick") note:nil key:@"touch.Momentum"];
    [_pane foot:L(@"Two fingers always scroll, whatever you choose.")];
    [_pane section:L(@"GESTURES")];
    c = [_pane card];
    [self toggle:c title:L(@"Pinch to zoom") note:nil key:@"touch.PinchEnabled"];
    [self toggle:c title:L(@"Long press = right click") note:nil key:@"touch.LongPressRightClick"];
    [self toggle:c title:L(@"Window buttons easy to hit")
            note:L(@"Close, minimise and zoom catch touches that land just beside them.")
             key:@"winbuttons.Enabled"];
    [self toggle:c title:L(@"Closing the last window quits the app")
            note:L(@"Except the Finder. Minimised windows still count as open.")
             key:@"quitlast.Enabled"];
}

- (void)buttons {
    [_pane head:L(@"Buttons")];
    [_pane section:L(@"HOME BUTTON")];
    Card *c = [_pane card];
    NSArray *names = @[L(@"Desktop"), L(@"Windows"), L(@"Apps"), L(@"Nothing")];
    NSArray *values = @[@"showdesktop", @"missioncontrol", @"launchpad", @"none"];
    [self choice:c title:L(@"One press") note:nil key:@"homebutton.SingleAction" names:names values:values];
    [self choice:c title:L(@"Two presses") note:nil key:@"homebutton.DoubleAction" names:names values:values];
    [self choice:c title:L(@"Long press") note:nil key:@"homebutton.LongAction" names:names values:values];
    [_pane section:L(@"POWER BUTTON")];
    c = [_pane card];
    [self choice:c title:L(@"Short press") note:nil key:@"powerbutton.ShortAction"
           names:@[L(@"Sleep"), L(@"Lock"), L(@"Nothing")] values:@[@"sleep", @"lock", @"none"]];
    [self toggle:c title:L(@"Home + power takes a screenshot") note:nil key:@"homebutton.ComboScreenshot"];
    [_pane foot:L(@"Holding the power button for two seconds always offers to shut down. Afterwards the iPad needs the Mac to start macOS again.")];
}

- (void)screen {
    [_pane head:L(@"Screen & Sleep")];
    Card *c = [_pane card];
    [self choice:c title:L(@"The screen turns") note:nil key:@"rotate.AllowPortrait"
           names:@[L(@"All four ways"), L(@"Landscape only")] values:@[@YES, @NO]];
    [self toggle:c title:L(@"Fade when turning") note:nil key:@"rotate.FadeEnabled"];
    [_pane section:L(@"TURN OFF THE SCREEN AFTER")];
    c = [_pane card];
    NSString *never = L(@"Never");
    [self choice:c title:L(@"On battery") note:nil key:@"power.batt"
           names:@[@"2 min", @"5 min", @"15 min", @"30 min", @"1 h", never] values:@[@2, @5, @15, @30, @60, @0]];
    [self choice:c title:L(@"Plugged in") note:nil key:@"power.ac"
           names:@[@"5 min", @"15 min", @"30 min", @"1 h", never] values:@[@5, @15, @30, @60, @0]];
    [self toggle:c title:L(@"Stay awake while plugged in")
            note:L(@"The screen turns off but downloads go on.") key:@"power.awake"];
}

- (void)access {
    [_pane head:L(@"Remote Access")];
    Card *c = [_pane card];
    [self choice:c title:@"SSH" note:L(@"Gives full control of the iPad to whoever holds the key. Changing it asks for your password.")
             key:@"ssh.mode" names:@[L(@"Off"), L(@"Cable only"), L(@"Cable and Wi-Fi")]
          values:@[@"off", @"usb", @"all"]];
    [self info:c title:L(@"Address on this network") value:^{
        NSString *ip = nil;
        struct ifaddrs *all;
        if (!getifaddrs(&all)) {
            for (struct ifaddrs *i = all; i && !ip; i = i->ifa_next) {
                char b[INET_ADDRSTRLEN];
                if (i->ifa_addr && i->ifa_addr->sa_family == AF_INET && !strncmp(i->ifa_name, "en", 2) &&
                    inet_ntop(AF_INET, &((struct sockaddr_in *)i->ifa_addr)->sin_addr, b, sizeof b) && strncmp(b, "169.254", 7)) ip = @(b);
            }
            freeifaddrs(all);
        }
        return ip ? [ip stringByAppendingString:@" · port 2222"] : L(@"Not connected");
    }];
    [_pane foot:L(@"On a public network, choose Cable only or Off. The Mac that starts the iPad uses the cable.")];
}

- (void)services {
    [_pane head:L(@"Services")];
    Card *c = [_pane card];
    [self toggle:c title:L(@"Block macOS updates")
            note:L(@"After an update this iPad may not start. App Store updates still work.") key:@"services.NoUpdates"];
    [_pane section:L(@"MACOS SERVICES")];
    c = [_pane card];
    [self toggle:c title:L(@"Find My Mac") note:L(@"When off, this iPad cannot be located, whatever iCloud says.") key:@"services.FindMy"];
    [self toggle:c title:L(@"Siri and suggestions") note:L(@"Dictation works either way.") key:@"services.Siri"];
    [self toggle:c title:L(@"Screen Time and Classroom") note:nil key:@"services.ScreenTime"];
    [self toggle:c title:L(@"Tips and Game Center") note:nil key:@"services.Tips"];
    [self toggle:c title:L(@"Photo analysis")
            note:L(@"Finds people and scenes in Photos. It can freeze the screen of this iPad.") key:@"services.PhotoAnalysis"];
    [_pane foot:L(@"Turning services off saves memory. Restart to apply everything.")];
}

- (void)intel {
    [_pane head:L(@"Intel Apps")];
    if (!IntelInstalled()) {
        [_pane foot:L(@"Passerelle, which runs apps made for Intel Macs, is not installed. It takes about 3.5 GB and is added from the Mac.")];
        return;
    }
    Card *c = [_pane card];
    __weak App *me = self;
    [self button:c title:L(@"Add an Intel app…") note:L(@"Choose an app made for Intel Macs. It then opens like any other.")
          symbol:@"plus.circle" action:^{ [me chooseIntel]; }];
    NSArray<NSURL *> *apps = IntelApps();
    if (apps.count) {
        [_pane section:L(@"IN APPLICATIONS")];
        c = [_pane card];
    }
    for (NSURL *app in apps) {
        Row *r = [self row:c title:appName(app) note:nil];
        r.icon = [NSImageView imageViewWithImage:[NSWorkspace.sharedWorkspace iconForFile:app.path]];
        [r addSubview:r.icon];
        Switch *s = [Switch new];
        s.spoken = r.title.stringValue;
        r.accessory = s;
        [r addSubview:s];
        __weak Switch *ws = s;
        r.action = s.action = ^{ [me setIntel:app on:!ws.on]; };
        [_pane.refreshers addObject:^{ ws.on = IntelStateOf(app) == IntelReady; }];
    }
    [_pane foot:L(@"Switched on, the app opens with a double-click. Switched off, it is exactly as its maker shipped it.")];
}
- (void)setIntel:(NSURL *)app on:(BOOL)on {
    if (on) {
        NSAlert *a = [NSAlert new];
        a.messageText = [NSString stringWithFormat:L(@"Open “%@” on this iPad?"), appName(app)];
        a.informativeText = L(@"Its launcher is replaced, so its maker's signature no longer protects it. Do this only with an app you trust. You can undo it at any time.");
        [a addButtonWithTitle:L(@"Continue")];
        [a addButtonWithTitle:L(@"Cancel")];
        if ([a runModal] != NSAlertFirstButtonReturn) return;
    }
    NSString *error = IntelPrepare(app, on);
    [self toast:error ? L(error) : on ? L(@"Ready to open") : L(@"Back to its original state")];
    [_pane refresh];
}
- (void)chooseIntel {
    NSOpenPanel *o = [NSOpenPanel openPanel];
    o.allowedFileTypes = @[@"app"];
    o.directoryURL = [NSURL fileURLWithPath:@"/Applications"];
    if ([o runModal] != NSModalResponseOK || !o.URL) return;
    IntelState st = IntelStateOf(o.URL);
    if (st == IntelFound) [self setIntel:o.URL on:YES];
    else [self toast:st == IntelReady ? L(@"Ready to open") : L(@"This app already runs on this iPad.")];
    _page = -1;
    [self openNamed:@"intel"];
}

- (void)status {
    [_pane head:L(@"Status")];
    [_pane add:[StatusGrid new]];
    Card *c = [_pane card];
    __weak App *me = self;
    __block BOOL busy = NO;
    [self button:c title:L(@"Export a diagnostic report")
            note:L(@"A text file for bug reports, without your name, addresses or serial numbers. Read it before sharing.")
          symbol:@"square.and.arrow.up" action:^{
        if (busy) return;
        busy = YES;
        [me toast:L(@"Preparing the report…")];
        StatusExport(^(NSURL *file) {
            busy = NO;
            [me toast:file ? L(@"Report ready in your home folder") : L(@"could not write the file")];
            if (file) [NSWorkspace.sharedWorkspace activateFileViewerSelectingURLs:@[file]];
        });
    }];
}

- (void)about {
    [_pane head:L(@"About")];
    Card *c = [_pane card];
    [self info:c title:@"Refract" value:^{ return [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"] ?: @"—"; }];
    [self info:c title:L(@"System") value:^{
        NSOperatingSystemVersion v = NSProcessInfo.processInfo.operatingSystemVersion;
        return [NSString stringWithFormat:@"macOS %ld.%ld", (long)v.majorVersion, (long)v.minorVersion];
    }];
    [self info:c title:L(@"Running for") value:^{
        NSDateComponentsFormatter *f = [NSDateComponentsFormatter new];
        f.unitsStyle = NSDateComponentsFormatterUnitsStyleShort;
        f.allowedUnits = NSCalendarUnitDay | NSCalendarUnitHour | NSCalendarUnitMinute;
        f.maximumUnitCount = 2;
        struct timeval boot = {0};              // systemUptime 不算睡眠的时间
        size_t len = sizeof boot;
        sysctlbyname("kern.boottime", &boot, &len, NULL, 0);
        return [f stringFromTimeInterval:MAX(60, NSDate.date.timeIntervalSince1970 - boot.tv_sec)] ?: @"—";
    }];
    [_pane section:L(@"IF SOMETHING FEELS WRONG")];
    c = [_pane card];
    __weak App *me = self;
    [self button:c title:L(@"Put everything back")
            note:L(@"Returns to the settings found when this app was first opened, except SSH.")
          symbol:@"arrow.uturn.backward" action:^{
        if (![me ask:L(@"Put everything back") info:L(@"Returns to the settings found when this app was first opened, except SSH.")]) return;
        RRestoreOriginal();
        [me toast:L(@"Settings restored")];
    }];
    [self button:c title:L(@"macOS preferences")
            note:L(@"Wi-Fi, sound, wallpaper and the rest.") symbol:@"gearshape" action:^{
        [NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:@"/System/Applications/System Preferences.app"]];
    }];
}

// ---- 窗口 ----
- (void)buildWindow {
    _pages = @[
        @{@"id": @"home", @"t": L(@"Home"), @"s": @"house.fill", @"c": NSColor.systemIndigoColor, @"b": ^{ [self home]; }},
        @{@"id": @"keyboard", @"t": L(@"Keyboard"), @"s": @"keyboard", @"c": NSColor.systemGrayColor, @"b": ^{ [self keyboard]; }},
        @{@"id": @"touch", @"t": L(@"Touch"), @"s": @"hand.tap.fill", @"c": NSColor.systemBlueColor, @"b": ^{ [self touch]; }},
        @{@"id": @"buttons", @"t": L(@"Buttons"), @"s": @"power", @"c": NSColor.systemOrangeColor, @"b": ^{ [self buttons]; }},
        @{@"id": @"screen", @"t": L(@"Screen & Sleep"), @"s": @"moon.fill", @"c": NSColor.systemPurpleColor, @"b": ^{ [self screen]; }},
        @{@"id": @"access", @"t": L(@"Remote Access"), @"s": @"lock.fill", @"c": NSColor.systemGreenColor, @"b": ^{ [self access]; }},
        @{@"id": @"services", @"t": L(@"Services"), @"s": @"gearshape.2.fill", @"c": NSColor.systemTealColor, @"b": ^{ [self services]; }},
        @{@"id": @"intel", @"t": L(@"Intel Apps"), @"s": @"cpu", @"c": NSColor.systemTealColor, @"b": ^{ [self intel]; }},
        @{@"id": @"status", @"t": L(@"Status"), @"s": @"waveform.path.ecg", @"c": NSColor.systemPinkColor, @"b": ^{ [self status]; }},
        @{@"id": @"about", @"t": L(@"About"), @"s": @"info", @"c": NSColor.systemGrayColor, @"b": ^{ [self about]; }}];
    NSRect vf = NSScreen.mainScreen.visibleFrame;
    NSSize size = NSMakeSize(MIN(900, NSWidth(vf) - 24), MIN(640, NSHeight(vf) - 24));
    _window = [[PanWindow alloc] initWithContentRect:NSMakeRect(NSMidX(vf) - size.width / 2, NSMidY(vf) - size.height / 2, size.width, size.height)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable |
                  NSWindowStyleMaskFullSizeContentView backing:NSBackingStoreBuffered defer:NO];
    _window.title = @"Refract";
    _window.titlebarAppearsTransparent = YES;
    _window.titleVisibility = NSWindowTitleHidden;
    _window.minSize = NSMakeSize(640, 528);       // 侧栏九项放得下
    _window.delegate = self;
    _window.releasedWhenClosed = NO;
    _window.backgroundColor = CBack();
    Flip *root = [Flip new];
    root.wantsLayer = YES;
    _window.contentView = root;
    _side = [Side new];
    _side.wantsLayer = YES;
    [root addSubview:_side];
    _scroll = [NSScrollView new];
    _scroll.drawsBackground = NO;
    _scroll.automaticallyAdjustsContentInsets = NO;
    [root addSubview:_scroll];
    _sideItems = [NSMutableArray new];
    for (NSUInteger i = 0; i < _pages.count; i++) {
        SideItem *s = [SideItem new];
        s.title = _pages[i][@"t"]; s.symbol = _pages[i][@"s"]; s.tint = _pages[i][@"c"];
        __weak App *me = self;
        s.action = ^{ [me show:i]; };
        [_side addSubview:s];
        [_sideItems addObject:s];
    }
    _toastBox = [Flip new];
    _toastBox.wantsLayer = YES;
    _toastBox.layer.cornerRadius = 22;
    _toastBox.layer.backgroundColor = [NSColor colorWithWhite:0.1 alpha:0.92].CGColor;
    _toastBox.alphaValue = 0;
    _toastBox.hidden = YES;
    _toast = Txt(@"", 14, NSFontWeightMedium, NSColor.whiteColor);
    [_toastBox addSubview:_toast];
    [root addSubview:_toastBox];
    [self layout];
    [self openNamed:_wanted];
    NSNotificationCenter *nc = NSNotificationCenter.defaultCenter;
    [nc addObserverForName:RChanged object:nil queue:nil usingBlock:^(NSNotification *n) { [self->_pane refresh]; }];
    [nc addObserverForName:RFailed object:nil queue:nil usingBlock:^(NSNotification *n) {
        [self toast:[L(@"Not changed: ") stringByAppendingString:n.object ?: @""]];
    }];
    [nc addObserverForName:NSApplicationDidChangeScreenParametersNotification object:nil queue:nil usingBlock:^(NSNotification *n) { [self fitScreen]; }];
    int token;
    notify_register_dispatch("com.refract.osk.changed", &token, dispatch_get_main_queue(), ^(int t) { [self reread]; });
}
- (void)reread { RRefresh(); [_pane refresh]; }
- (void)fitScreen {                             // 转屏后窗口别跑到屏幕外
    NSRect vf = (_window.screen ?: NSScreen.mainScreen).visibleFrame, f = _window.frame;
    if (NSIsEmptyRect(vf)) return;
    f.size.width = MIN(NSWidth(f), NSWidth(vf) - 8);
    f.size.height = MIN(NSHeight(f), NSHeight(vf) - 8);
    f.origin.x = MIN(MAX(NSMinX(f), NSMinX(vf) + 4), NSMaxX(vf) - NSWidth(f) - 4);
    f.origin.y = MIN(MAX(NSMinY(f), NSMinY(vf) + 4), NSMaxY(vf) - NSHeight(f) - 4);
    [_window setFrame:f display:YES];
}
- (void)layout {
    NSRect b = _window.contentView.bounds;
    CGFloat sw = NSWidth(b) < 760 ? 214 : 224;
    _side.frame = NSMakeRect(0, 0, sw, NSHeight(b));
    for (NSUInteger i = 0; i < _sideItems.count; i++) _sideItems[i].frame = NSMakeRect(12, 50 + i * 52, sw - 24, 48);
    _scroll.frame = NSMakeRect(sw, 0, NSWidth(b) - sw, NSHeight(b));
    [self layoutPane];
}
- (void)layoutPane {
    if (!_pane) return;
    CGFloat w = NSWidth(_scroll.contentView.bounds), h = [_pane relayout:w];
    _pane.frame = NSMakeRect(0, 0, w, MAX(h, NSHeight(_scroll.frame)));
}
- (void)windowDidResize:(NSNotification *)n { [self layout]; }
- (void)windowDidBecomeKey:(NSNotification *)n { [self reread]; }
- (void)show:(NSInteger)i {
    if (_pane && i == _page) return;
    _page = i;
    for (NSUInteger k = 0; k < _sideItems.count; k++) _sideItems[k].chosen = (NSInteger)k == i;
    _pane = [Pane new];
    ((void (^)(void))_pages[i][@"b"])();
    [_pane refresh];
    _scroll.documentView = _pane;
    [self layoutPane];
    [_scroll.contentView setBoundsOrigin:NSZeroPoint];
    _pane.wantsLayer = YES;
    if (_window.isVisible) {
        CABasicAnimation *a = [CABasicAnimation animationWithKeyPath:@"opacity"];
        a.fromValue = @0;
        a.toValue = @1;
        a.duration = 0.16;
        [_pane.layer addAnimation:a forKey:@"in"];
    }
}
- (void)openNamed:(NSString *)name {
    NSInteger at = 0;
    for (NSUInteger i = 0; i < _pages.count; i++) if ([_pages[i][@"id"] isEqual:name]) at = i;
    [self show:at];
}
- (void)toast:(NSString *)s {
    _toast.stringValue = s;
    CGFloat w = MIN(NSWidth(_window.contentView.bounds) - 60, ceil(_toast.cell.cellSize.width) + 40), h = TextHeight(_toast, w - 40);
    NSRect b = _window.contentView.bounds;
    _toastBox.frame = NSMakeRect(round((NSWidth(b) - w) / 2), NSHeight(b) - h - 48, w, h + 24);
    _toast.frame = NSMakeRect(20, 12, w - 40, h);
    _toastBox.hidden = NO;
    Animate(0.2, ^{ self->_toastBox.animator.alphaValue = 1; });
    [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(toastOut) object:nil];
    [self performSelector:@selector(toastOut) withObject:nil afterDelay:2.6];
}
- (void)toastOut { Animate(0.3, ^{ self->_toastBox.animator.alphaValue = 0; }); }

- (void)applicationDidFinishLaunching:(NSNotification *)n {
    RRefresh();
    RRememberOriginal();
    NSMenu *bar = [NSMenu new], *m = [NSMenu new], *wm = [[NSMenu alloc] initWithTitle:L(@"Window")];
    [m addItemWithTitle:L(@"Hide Refract") action:@selector(hide:) keyEquivalent:@"h"];
    [m addItemWithTitle:L(@"Quit Refract") action:@selector(terminate:) keyEquivalent:@"q"];
    [wm addItemWithTitle:L(@"Close") action:@selector(performClose:) keyEquivalent:@"w"];
    [wm addItemWithTitle:L(@"Minimise") action:@selector(performMiniaturize:) keyEquivalent:@"m"];
    [[bar addItemWithTitle:@"" action:nil keyEquivalent:@""] setSubmenu:m];
    [[bar addItemWithTitle:@"" action:nil keyEquivalent:@""] setSubmenu:wm];
    NSApp.mainMenu = bar;
    [self buildWindow];
    [_window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    // 已经开着时，键盘的菜单让我们换到那一页（openApplication 不会再给参数）
    [NSDistributedNotificationCenter.defaultCenter addObserverForName:@"com.refract.settings.page" object:nil queue:nil
        usingBlock:^(NSNotification *x) { [self openNamed:x.object]; }];
}
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)a { return YES; }

static void reportOverflow(NSView *v) {
    NSString *s = v.overflow;
    if (s) printf("  TOO LONG: %s\n", s.UTF8String);
    for (NSView *x in v.subviews) reportOverflow(x);
}
- (void)capture:(NSString *)dir size:(NSSize)size {
    RRefresh();
    [self buildWindow];
    [_window setContentSize:size];
    for (NSString *look in @[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]) {
        NSApp.appearance = [NSAppearance appearanceNamed:look];
        for (NSUInteger i = 0; i < _pages.count; i++) {
            _pane = nil;
            [self show:i];
            // 整页画出来：窗口临时拉到内容高
            CGFloat need = [_pane relayout:NSWidth(_scroll.frame)];
            printf("%s %.0f%s\n", [_pages[i][@"id"] UTF8String], need, need > size.height ? "  SCROLLS" : "");
            [_window setContentSize:NSMakeSize(size.width, MAX(size.height, need))];
            [self layout];
            [_window layoutIfNeeded];
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.35]];
            NSView *v = _window.contentView;
            if (look == NSAppearanceNameAqua) reportOverflow(v);
            NSSize z = v.bounds.size;
            CGContextRef g = CGBitmapContextCreate(NULL, z.width * 2, z.height * 2, 8, 0, CGColorSpaceCreateDeviceRGB(), (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
            CGContextScaleCTM(g, 2, 2);
            [NSApp.effectiveAppearance performAsCurrentDrawingAppearance:^{
                CGContextSetFillColorWithColor(g, CBack().CGColor);
                CGContextFillRect(g, CGRectMake(0, 0, z.width, z.height));
            }];
            CGContextTranslateCTM(g, 0, z.height);
            CGContextScaleCTM(g, 1, -1);
            [v.layer renderInContext:g];
            NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithCGImage:CGBitmapContextCreateImage(g)];
            [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
                writeToFile:[dir stringByAppendingFormat:@"/%@-%@.png", _pages[i][@"id"], look == NSAppearanceNameAqua ? @"light" : @"dark"] atomically:YES];
            [_window setContentSize:size];
        }
    }
}
@end

static id parse(NSString *key, NSString *s) {   // 按默认值的类型解释命令行里的值
    id cur = RGet(key);
    if (!cur || [s isEqual:@"-"]) return nil;
    if ([cur isKindOfClass:NSString.class]) return s;
    if (CFGetTypeID((__bridge CFTypeRef)cur) == CFBooleanGetTypeID()) return @(s.boolValue);
    return s.doubleValue == s.intValue ? @(s.intValue) : @(s.doubleValue);
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        NSMutableArray<NSString *> *a = [NSMutableArray new];
        for (int i = 1; i < argc; i++) [a addObject:@(argv[i])];
        NSString *cmd = a.firstObject;
        if ([@[@"--read", @"--set", @"--profile", @"--restore"] containsObject:cmd]) {
            __block int rc = 0;
            RRefresh();
            RRememberOriginal();
            [NSNotificationCenter.defaultCenter addObserverForName:RFailed object:nil queue:nil usingBlock:^(NSNotification *n) {
                fprintf(stderr, "failed: %s\n", [n.object UTF8String]);
                rc = 1;
            }];
            if ([cmd isEqual:@"--set"] && a.count == 3) RSet(a[1], parse(a[1], a[2]));
            if ([cmd isEqual:@"--profile"] && a.count == 2) RApply(RProfile(a[1]));
            if ([cmd isEqual:@"--restore"]) RRestoreOriginal();
            RPendingWait();
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
            RRefresh();
            for (NSString *k in RKeys()) printf("%s = %s\n", k.UTF8String, [[RGet(k) description] UTF8String]);
            printf("profile = %s\n", (RActiveProfile() ?: @"custom").UTF8String);
            return rc;
        }
        if ([cmd isEqual:@"--diagnostic"]) {
            StatusExport(^(NSURL *file) {
                printf("%s\n", file.path.UTF8String ?: "failed");
                exit(file ? 0 : 1);
            });
            [NSRunLoop.currentRunLoop run];
        }
        if ([cmd isEqual:@"--scrub"]) {         // 测试用：标准输入 → 去掉个人信息
            NSData *d = [NSFileHandle.fileHandleWithStandardInput readDataToEndOfFile];
            fputs(StatusScrub([[NSString alloc] initWithData:d encoding:NSUTF8StringEncoding] ?: @"").UTF8String, stdout);
            return 0;
        }
        [NSApplication sharedApplication];
        if ([cmd isEqual:@"--capture"] && a.count >= 2) {
            [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
            [[[App alloc] initWithPage:nil] capture:a[1] size:a.count >= 4 && a[2].doubleValue > 0 ? NSMakeSize(a[2].doubleValue, a[3].doubleValue) : NSMakeSize(900, 640)];
            return 0;
        }
        NSString *page = nil;
        for (NSString *x in a) if ([x hasPrefix:@"--"]) page = [x substringFromIndex:2];
        // 只开一个：已经开着就让它换页、到前面来
        for (NSRunningApplication *r in [NSRunningApplication runningApplicationsWithBundleIdentifier:NSBundle.mainBundle.bundleIdentifier ?: @"-"])
            if (r.processIdentifier != getpid()) {
                [NSDistributedNotificationCenter.defaultCenter postNotificationName:@"com.refract.settings.page" object:page userInfo:nil deliverImmediately:YES];
                [r activateWithOptions:NSApplicationActivateIgnoringOtherApps];
                return 0;
            }
        static App *app;
        app = [[App alloc] initWithPage:page];
        NSApp.delegate = app;
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        [NSApp run];
    }
    return 0;
}
