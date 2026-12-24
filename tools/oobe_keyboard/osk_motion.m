// 键盘和浮动按钮的动画：交给 Core Animation，不靠主线程逐帧推进（同 rotate_overlay.m）。
// 以前动的是 NSWindow 的 alphaValue 和 frame（window.animator），每一帧都要主线程醒来给 WindowServer 发一次；弹出键盘时
// 主线程正忙着铺图层、发区域，前台应用也在忙，一晚到就掉帧。现在窗口透明度固定为 1，动的是内容图层：先把模型值设成
// 终值，再加一个从当前呈现值出发的显式动画，提交后逐帧插值、合成都由渲染服务做，结束或被移除时停在终值，不会跳回。
// 图层出不了窗口边界，位移动画期间窗口临时放大到容得下整段路程，结束就收回（见各调用处）。
#import "osk.h"

void OSKLayerAnimate(CALayer *layer, NSString *keyPath, id from, id to, NSTimeInterval seconds, CAMediaTimingFunctionName curve) {
    [layer setValue:to forKeyPath:keyPath];
    CABasicAnimation *a = [CABasicAnimation animationWithKeyPath:keyPath];
    a.fromValue = from;
    a.toValue = to;
    a.duration = seconds;
    a.timingFunction = [CAMediaTimingFunction functionWithName:curve];
    [layer addAnimation:a forKey:keyPath];          // 同名的顶掉进行中的那个
}

id OSKLayerNow(CALayer *layer, NSString *keyPath) {
    // 没有动画在跑就看模型值：呈现层是上一次提交的样子，刚摆好、还没提交的起点在那里读不到
    CALayer *seen = [layer animationForKey:keyPath] ? layer.presentationLayer : nil;
    return [seen ?: layer valueForKeyPath:keyPath];
}

void OSKMotion(NSTimeInterval seconds, void (^changes)(void), void (^done)(void)) {
    __block BOOL finished = NO;
    void (^once)(void) = ^{
        if (finished) return;
        finished = YES;
        done();
    };
    [CATransaction begin];
    CATransaction.disableActions = YES;
    CATransaction.completionBlock = once;
    changes();
    [CATransaction commit];
    [CATransaction flush];                          // 立即送出，不等这一轮主循环结束
    // 窗口不在屏上、熄屏时完成回调可能不来：到点自己收尾。收尾要收回放大的窗口，漏了键盘会停在半截状态
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)((seconds + 0.3) * NSEC_PER_SEC)), dispatch_get_main_queue(), once);
}

// 改窗口大小和挪图层必须同一帧生效，否则内容会闪跳一下。AppKit 文档：要窗口和图层的改动原子生效，就放进动画组
void OSKAtomically(void (^changes)(void)) {
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
        c.duration = 0;
        c.allowsImplicitAnimation = NO;
        [CATransaction begin];
        CATransaction.disableActions = YES;
        changes();
        [CATransaction commit];
    } completionHandler:nil];
}
