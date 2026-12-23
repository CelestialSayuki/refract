// 画图标：棱镜把一束光折成彩色（refract = 折射）
#import <Cocoa/Cocoa.h>
int main(int c, char **v) { @autoreleasepool {
    NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL pixelsWide:1024 pixelsHigh:1024 bitsPerSample:8 samplesPerPixel:4
        hasAlpha:YES isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
    NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
    NSRect box = NSMakeRect(100, 100, 824, 824);
    NSBezierPath *p = [NSBezierPath bezierPathWithRoundedRect:box xRadius:186 yRadius:186];
    [[[NSGradient alloc] initWithStartingColor:[NSColor colorWithSRGBRed:0.07 green:0.08 blue:0.20 alpha:1]
                                   endingColor:[NSColor colorWithSRGBRed:0.24 green:0.20 blue:0.55 alpha:1]] drawInBezierPath:p angle:90];
    [p addClip];
    NSBezierPath *ray = [NSBezierPath bezierPath];
    [ray moveToPoint:NSMakePoint(60, 392)]; [ray lineToPoint:NSMakePoint(420, 520)];
    ray.lineWidth = 30; [NSColor.whiteColor setStroke]; [ray stroke];
    CGFloat hue[] = {0.0, 0.08, 0.14, 0.38, 0.55, 0.74};
    for (int i = 0; i < 6; i++) {
        NSBezierPath *b = [NSBezierPath bezierPath];
        CGFloat y0 = 556 - i * 11, y1 = 640 - i * 70;
        [b moveToPoint:NSMakePoint(590, y0)]; [b lineToPoint:NSMakePoint(960, y1)];
        [b lineToPoint:NSMakePoint(960, y1 - 72)]; [b lineToPoint:NSMakePoint(590, y0 - 12)]; [b closePath];
        [[NSColor colorWithHue:hue[i] saturation:0.75 brightness:1 alpha:0.95] setFill]; [b fill];
    }
    NSBezierPath *t = [NSBezierPath bezierPath];
    [t moveToPoint:NSMakePoint(512, 770)]; [t lineToPoint:NSMakePoint(262, 330)]; [t lineToPoint:NSMakePoint(762, 330)]; [t closePath];
    t.lineJoinStyle = NSLineJoinStyleRound; t.lineWidth = 34;
    [[NSColor colorWithSRGBRed:0.55 green:0.62 blue:1 alpha:0.30] setFill]; [t fill];
    [[NSColor colorWithWhite:1 alpha:0.96] setStroke]; [t stroke];
    [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}] writeToFile:@(v[1]) atomically:YES];
} return 0; }
