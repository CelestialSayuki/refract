// hidmapfix.dylib：注入 BTLEServer，蓝牙 LE 键盘、触控板每次重连都重新读报告描述。
//
// BTLEServer 的 HIDService 在重连时，如果 CBCharacteristic / CBDescriptor 里还留着上次的值，就直接用，不再读 Report Map
// （0x2A4B）和 Report Reference（0x2908）。有的键盘（Inateck KB01105）带两套描述，会在"鼠标"和"多点触控板"之间切换：
// 睡醒重连后发来的是手指坐标，却按旧的鼠标描述解析，光标在角落之间乱跳，重启系统或关开蓝牙才好。
// 这里在找到特征之后、原来的代码处理之前把旧值清掉，它就照第一次连接的样子全部重读，读完才建 HID 设备。
#import <CoreBluetooth/CoreBluetooth.h>
#import <objc/runtime.h>
#include <os/log.h>

@interface CBCharacteristic (Private)
- (void)setValue:(NSData *)value;
@end
@interface CBDescriptor (Private)
- (void)setValue:(id)value;
@end

static void (*sDiscovered)(id, SEL, CBPeripheral *, CBService *, NSError *);

static void discovered(id self, SEL cmd, CBPeripheral *peripheral, CBService *service, NSError *error) {
    int stale = 0;
    if (!error)
        for (CBCharacteristic *c in service.characteristics) {
            if ([c.UUID isEqual:[CBUUID UUIDWithString:@"2A4B"]] && c.value && [c respondsToSelector:@selector(setValue:)]) {
                [c setValue:nil];
                stale++;
            }
            for (CBDescriptor *d in c.descriptors)
                if ([d.UUID isEqual:[CBUUID UUIDWithString:@"2908"]] && d.value && [d respondsToSelector:@selector(setValue:)]) {
                    [d setValue:nil];
                    stale++;
                }
        }
    if (stale) os_log(OS_LOG_DEFAULT, "refract hidmapfix: reading the HID description again (%d cached values)", stale);
    sDiscovered(self, cmd, peripheral, service, error);
}

__attribute__((constructor)) static void install(void) {
    Method method = class_getInstanceMethod(objc_getClass("HIDService"), @selector(peripheral:didDiscoverCharacteristicsForService:error:));
    if (!method) return;
    sDiscovered = (void *)method_getImplementation(method);
    method_setImplementation(method, (IMP)discovered);
}
