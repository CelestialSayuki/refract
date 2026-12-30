// iPad Apps.app：把 .ipa、.deb 里没有加密的 iPad 应用装进“应用程序”。拖进窗口、点按钮选、或在访达里打开都行。
// 只在打开时运行，关窗即退出。命令行（排错用）：--install 文件 [文件夹]
#import <Cocoa/Cocoa.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import "convert.h"

static NSString *L(NSString *en) { return [NSBundle.mainBundle localizedStringForKey:en value:en table:nil]; }
static NSArray<NSString *> *kinds(void) { return @[@"ipa", @"tipa", @"deb", @"app"]; }
static NSURL *destination(void) {
    NSURL *all = [NSURL fileURLWithPath:@"/Applications"];
    if ([NSFileManager.defaultManager isWritableFileAtPath:all.path]) return all;
    NSURL *own = [NSFileManager.defaultManager URLForDirectory:NSApplicationDirectory inDomain:NSUserDomainMask appropriateForURL:nil create:YES error:NULL];
    return own ?: all;
}

@interface DropView : NSView
@property (copy) void (^dropped)(NSURL *);
@property BOOL over, busy;
@end
@implementation DropView
- (instancetype)initWithFrame:(NSRect)f {
    if ((self = [super initWithFrame:f])) [self registerForDraggedTypes:@[NSPasteboardTypeFileURL]];
    return self;
}
- (NSURL *)fileIn:(id<NSDraggingInfo>)drag {
    NSURL *u = [NSURL URLFromPasteboard:drag.draggingPasteboard];
    return !self.busy && [kinds() containsObject:u.pathExtension.lowercaseString] ? u : nil;
}
- (void)setHighlight:(BOOL)on { self.over = on; self.needsDisplay = YES; }
- (NSDragOperation)draggingEntered:(id<NSDraggingInfo>)d { [self setHighlight:[self fileIn:d] != nil]; return self.over ? NSDragOperationCopy : NSDragOperationNone; }
- (void)draggingExited:(id<NSDraggingInfo>)d { (void)d; [self setHighlight:NO]; }
- (BOOL)performDragOperation:(id<NSDraggingInfo>)d {
    NSURL *u = [self fileIn:d];
    [self setHighlight:NO];
    if (u) dispatch_async(dispatch_get_main_queue(), ^{ self.dropped(u); });
    return u != nil;
}
- (void)drawRect:(NSRect)r {
    (void)r;
    NSBezierPath *p = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.bounds, 2, 2) xRadius:16 yRadius:16];
    [[NSColor.labelColor colorWithAlphaComponent:0.05] setFill];
    [p fill];
    CGFloat dash[] = {7, 6};
    [p setLineDash:dash count:2 phase:0];
    p.lineWidth = 2;
    [self.over ? NSColor.controlAccentColor : NSColor.tertiaryLabelColor setStroke];
    [p stroke];
}
@end

@interface App : NSObject <NSApplicationDelegate>
@end
@implementation App {
    NSWindow *_window;
    DropView *_drop;
    NSImageView *_icon;
    NSTextField *_title, *_note;
    NSProgressIndicator *_bar;
    NSButton *_choose, *_open;
    NSURL *_installed, *_waiting;
}
static NSTextField *label(CGFloat size, NSFontWeight weight, NSColor *color) {
    NSTextField *t = [NSTextField wrappingLabelWithString:@""];
    t.font = [NSFont systemFontOfSize:size weight:weight];
    t.textColor = color;
    t.alignment = NSTextAlignmentCenter;
    t.selectable = NO;
    [t.widthAnchor constraintEqualToConstant:380].active = YES;
    return t;
}
- (void)applicationWillFinishLaunching:(NSNotification *)n {
    (void)n;
    NSMenu *bar = [NSMenu new], *menu = [NSMenu new];
    [bar addItemWithTitle:@"" action:nil keyEquivalent:@""].submenu = menu;
    [menu addItemWithTitle:L(@"Choose a file…") action:@selector(choose:) keyEquivalent:@"o"];
    [menu addItem:NSMenuItem.separatorItem];
    [menu addItemWithTitle:L(@"Quit") action:@selector(terminate:) keyEquivalent:@"q"];
    NSApp.mainMenu = bar;
    _window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 480, 360) styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
                                            backing:NSBackingStoreBuffered defer:NO];
    _window.title = L(@"iPad Apps");
    _window.releasedWhenClosed = NO;
    _drop = [[DropView alloc] initWithFrame:NSMakeRect(20, 20, 440, 320)];
    __weak App *me = self;
    _drop.dropped = ^(NSURL *u) { [me install:u]; };
    _icon = [NSImageView new];
    [_icon.widthAnchor constraintEqualToConstant:80].active = [_icon.heightAnchor constraintEqualToConstant:80].active = YES;
    _title = label(19, NSFontWeightSemibold, NSColor.labelColor);
    _note = label(13, NSFontWeightRegular, NSColor.secondaryLabelColor);
    _bar = [NSProgressIndicator new];
    _bar.indeterminate = YES;
    [_bar.widthAnchor constraintEqualToConstant:260].active = YES;
    _choose = [NSButton buttonWithTitle:L(@"Choose a file…") target:self action:@selector(choose:)];
    _open = [NSButton buttonWithTitle:L(@"Open") target:self action:@selector(launch:)];
    _choose.controlSize = _open.controlSize = NSControlSizeLarge;
    NSStackView *buttons = [NSStackView stackViewWithViews:@[_choose, _open]];
    buttons.spacing = 12;
    NSStackView *all = [NSStackView stackViewWithViews:@[_icon, _title, _note, _bar, buttons]];
    all.orientation = NSUserInterfaceLayoutOrientationVertical;
    all.spacing = 14;
    all.translatesAutoresizingMaskIntoConstraints = NO;
    [_drop addSubview:all];
    [all.centerXAnchor constraintEqualToAnchor:_drop.centerXAnchor].active = [all.centerYAnchor constraintEqualToAnchor:_drop.centerYAnchor].active = YES;
    [_window.contentView addSubview:_drop];
    [self rest];
    [_window center];
}
- (void)applicationDidFinishLaunching:(NSNotification *)n {
    (void)n;
    [_window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    if (_waiting) { NSURL *u = _waiting; _waiting = nil; [self install:u]; }
}
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)a { (void)a; return YES; }
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)a { (void)a; return _drop.busy ? NSTerminateCancel : NSTerminateNow; }
- (void)application:(NSApplication *)a openURLs:(NSArray<NSURL *> *)urls {
    (void)a;
    if (_window.visible) [self install:urls.firstObject];
    else _waiting = urls.firstObject;
}
- (void)show:(NSString *)title note:(NSString *)note icon:(NSImage *)icon {
    _title.stringValue = title;
    _note.stringValue = note;
    _icon.symbolConfiguration = nil;
    _icon.imageScaling = NSImageScaleProportionallyUpOrDown;
    _icon.image = icon;
}
- (void)rest {
    _bar.hidden = _open.hidden = YES;
    [self show:L(@"Drop an iPad app here") note:L(@".ipa or .deb. Apps downloaded from the App Store are encrypted and cannot be installed.")
          icon:[NSImage imageWithSystemSymbolName:@"square.and.arrow.down" accessibilityDescription:nil]];
    _icon.symbolConfiguration = [NSImageSymbolConfiguration configurationWithPointSize:46 weight:NSFontWeightLight];
}
- (void)choose:(id)sender {
    (void)sender;
    if (_drop.busy) return;
    NSOpenPanel *p = [NSOpenPanel openPanel];
    NSMutableArray *types = [NSMutableArray new];
    for (NSString *k in kinds()) { UTType *t = [UTType typeWithFilenameExtension:k]; if (t) [types addObject:t]; }
    p.allowedContentTypes = types;
    [p beginSheetModalForWindow:_window completionHandler:^(NSModalResponse r) { if (r == NSModalResponseOK) [self install:p.URL]; }];
}
- (void)launch:(id)sender {
    (void)sender;
    [NSWorkspace.sharedWorkspace openApplicationAtURL:_installed configuration:[NSWorkspaceOpenConfiguration configuration] completionHandler:nil];
}
- (void)install:(NSURL *)file {
    if (!file || _drop.busy) return;
    _drop.busy = YES;
    _choose.hidden = _open.hidden = YES;
    _bar.hidden = NO;
    [_bar startAnimation:nil];
    [self show:file.lastPathComponent note:L(@"Unpacking…") icon:[NSWorkspace.sharedWorkspace iconForFile:file.path]];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSError *error = nil;
        NSURL *done = IPAInstall(file, destination(), ^(NSString *step) { dispatch_async(dispatch_get_main_queue(), ^{ self->_note.stringValue = L(step); }); }, &error);
        dispatch_async(dispatch_get_main_queue(), ^{ [self finished:done error:error]; });
    });
}
- (void)finished:(NSURL *)done error:(NSError *)error {
    _drop.busy = NO;
    [_bar stopAnimation:nil];
    _bar.hidden = YES;
    _choose.hidden = NO;
    _open.hidden = !done;
    _installed = done;
    if (done) {
        [self show:[NSString stringWithFormat:L(@"%@ is installed"), done.lastPathComponent.stringByDeletingPathExtension]
              note:L(@"You will find it in Applications. Some iPad features may not work.") icon:[NSWorkspace.sharedWorkspace iconForFile:done.path]];
        return;
    }
    NSLog(@"%@ %@", error.localizedDescription, error.userInfo[NSDebugDescriptionErrorKey]);
    [self show:L(@"This app was not installed") note:L(error.localizedDescription ?: @"This file could not be opened.")
          icon:[NSImage imageNamed:NSImageNameCaution]];
}
@end

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc >= 3 && !strcmp(argv[1], "--install")) {
            NSError *error = nil;
            NSURL *to = argc > 3 ? [NSURL fileURLWithPath:@(argv[3])] : destination();
            NSURL *done = IPAInstall([NSURL fileURLWithPath:@(argv[2])], to, ^(NSString *s) { fprintf(stderr, "%s\n", s.UTF8String); }, &error);
            if (done) printf("%s\n", done.path.UTF8String);
            else fprintf(stderr, "%s\n%s\n", error.localizedDescription.UTF8String, [error.userInfo[NSDebugDescriptionErrorKey] UTF8String] ?: "");
            return done ? 0 : 1;
        }
        NSApplication *app = NSApplication.sharedApplication;
        static App *delegate;
        app.delegate = delegate = [App new];
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        [app run];
    }
    return 0;
}
