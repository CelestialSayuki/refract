// 画图标：一束白光射进晶体，折射后变宽变蓝（refract = 折射）。坐标按 512 点、原点在左上角写，画时放大一倍
#import <Cocoa/Cocoa.h>

static NSColor *rgb(unsigned hex)
{
    return [NSColor colorWithSRGBRed:(hex >> 16) / 255.0 green:(hex >> 8 & 255) / 255.0 blue:(hex & 255) / 255.0 alpha:1];
}

static NSBezierPath *polygon(const CGFloat (*points)[2], int count)
{
    NSBezierPath *path = [NSBezierPath bezierPath];
    [path moveToPoint:NSMakePoint(points[0][0], points[0][1])];
    for (int i = 1; i < count; i++)
        [path lineToPoint:NSMakePoint(points[i][0], points[i][1])];
    [path closePath];
    return path;
}

int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 2) return 1;
    NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL pixelsWide:1024 pixelsHigh:1024 bitsPerSample:8 samplesPerPixel:4
        hasAlpha:YES isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
    NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
    NSAffineTransform *flip = [NSAffineTransform transform];
    [flip translateXBy:0 yBy:1024]; [flip scaleXBy:2 yBy:-2]; [flip concat];

    NSBezierPath *box = [NSBezierPath bezierPathWithRoundedRect:NSMakeRect(40, 40, 432, 432) xRadius:100 yRadius:100];
    [NSGraphicsContext saveGraphicsState];
    [box addClip];
    [[[NSGradient alloc] initWithStartingColor:rgb(0x1b1f4b) endingColor:rgb(0x0b0d24)]
        drawFromPoint:NSMakePoint(40, 40) toPoint:NSMakePoint(472, 472) options:NSGradientDrawsBeforeStartingLocation | NSGradientDrawsAfterEndingLocation];
    [NSColor.whiteColor setFill];
    [polygon((const CGFloat[][2]){{0, 206}, {256, 248}, {256, 264}, {0, 222}}, 4) fill];                      // 入射光
    [polygon((const CGFloat[][2]){{256, 246}, {512, 330}, {512, 392}, {256, 266}}, 4) addClip];               // 折射光
    [[[NSGradient alloc] initWithColorsAndLocations:NSColor.whiteColor, 0.0, rgb(0x8fd8ff), 0.35, rgb(0x5a8bff), 1.0, nil]
        drawFromPoint:NSMakePoint(256, 0) toPoint:NSMakePoint(512, 0) options:0];
    [NSGraphicsContext restoreGraphicsState];

    NSAffineTransform *shrink = [NSAffineTransform transform];                                               // 晶体：六个面，绕着光的入射点
    [shrink translateXBy:256 yBy:256]; [shrink scaleBy:0.82]; [shrink translateXBy:-256 yBy:-256];
    [NSGraphicsContext saveGraphicsState];
    [shrink concat];
    static const struct { CGFloat p[3][2]; unsigned color; } FACES[] = {
        {{{296, 66}, {256, 256}, {196, 178}}, 0xc9d3ff}, {{{296, 66}, {336, 196}, {256, 256}}, 0x7d86ee},
        {{{196, 178}, {256, 256}, {176, 330}}, 0xe9eeff}, {{{336, 196}, {316, 334}, {256, 256}}, 0x5b52cf},
        {{{176, 330}, {256, 256}, {216, 446}}, 0x9fb6ff}, {{{316, 334}, {216, 446}, {256, 256}}, 0x6fc6ff},
    };
    for (int i = 0; i < 6; i++) {
        NSBezierPath *face = polygon(FACES[i].p, 3);
        face.lineWidth = 1.5; face.lineJoinStyle = NSLineJoinStyleRound;                                      // 描边盖住面与面之间的细缝
        [rgb(FACES[i].color) set];
        [face fill]; [face stroke];
    }
    [NSGraphicsContext restoreGraphicsState];
    [NSColor.whiteColor setFill];
    [[NSBezierPath bezierPathWithOvalInRect:NSMakeRect(247, 247, 18, 18)] fill];
    return [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}] writeToFile:@(argv[1]) atomically:YES] ? 0 : 1;
} }
