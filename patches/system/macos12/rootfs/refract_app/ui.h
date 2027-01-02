// 适合手指的几个控件：都在抬手时才动作，竖着划就让给滚动（见 PanWindow）
#import <Cocoa/Cocoa.h>
#if __MAC_OS_X_VERSION_MAX_ALLOWED < 120000     // 12.0 之前的 SDK 没声明这两个方法，运行时有
@interface NSImageSymbolConfiguration (MontereyCompat)
+ (instancetype)configurationWithPaletteColors:(NSArray<NSColor *> *)paletteColors;
- (instancetype)configurationByApplyingConfiguration:(NSImageSymbolConfiguration *)configuration;
@end
#endif
NSColor *CBack(void), *CSide(void), *CCard(void), *CLine(void), *CFill(void);
NSImage *Sym(NSString *name, CGFloat size, NSFontWeight weight, NSColor *color);
NSTextField *Txt(NSString *s, CGFloat size, NSFontWeight weight, NSColor *color);
CGFloat TextHeight(NSTextField *t, CGFloat width);
@interface NSView (Overflow)
- (NSString *)overflow;                         // 放不下的文字（--capture 检查各语言用），nil = 都放得下
@end
void Animate(NSTimeInterval d, void (^block)(void));

@interface Flip : NSView
@end
@interface Ctl : NSView                         // 可按的东西
@property (nonatomic) BOOL pressed;
@property (copy) void (^action)(void);
@property (copy) NSString *spoken;
- (BOOL)wantsHorizontal;                        // 横着拖归自己（滑块）
- (void)dragTo:(NSPoint)p;
- (void)tapAt:(NSPoint)p;
@end
@interface Switch : Ctl
@property (nonatomic) BOOL on;
@end
@interface Segments : Ctl
- (instancetype)initWithTitles:(NSArray<NSString *> *)titles;
- (BOOL)fitsWidth:(CGFloat)w;                   // 每段文字都放得下
@property (nonatomic) NSInteger index;
@property (copy) void (^picked)(NSInteger i);
@end
@interface Slider : Ctl
@property (nonatomic) double value;             // 0–1
@property (copy) void (^changed)(double v, BOOL final);
@end
@interface Card : Flip                          // 圆角卡片，行之间画细线
@property (readonly) NSMutableArray<NSView *> *rows;
@end
@interface PanWindow : NSWindow                 // 单指（= 左键）竖着拖任何地方都能滚动，带惯性
@end
