// bkenrollfix.dylib：注入 TouchID.prefPane 宿主（系统偏好设置），用方法交换拦截
//   -[BKUIFingerprintEnrollViewController setProperty:forKey:]
// 当 key==@"credset" 时：从 enrollVC.delegate 的 ctp 取登录明文 → spawn bktok 生成
//   AuthToken(16B) → 改成 setProperty:token forKey:@"authtoken"，跳过 credset。
// A8X 的 SEP 拒 CredentialSet(0x101)，只认 AuthToken(type1)。bktok 在 GUI 会话里跑，继承 asid。
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#import <objc/message.h>

static NSString *const kBktokPath = @"/usr/libexec/refract-bktok";

static void bkfix_log(NSString *s) {
    NSString *line = [NSString stringWithFormat:@"[bkenrollfix] %@\n", s];
    [[line dataUsingEncoding:NSUTF8StringEncoding]
        writeToFile:@"/private/var/tmp/bkenrollfix.log" options:0 error:nil];
    fputs(line.UTF8String, stderr);
}
static void bkfix_append(NSString *s) {
    NSString *line = [NSString stringWithFormat:@"[bkenrollfix] %@\n", s];
    NSFileHandle *fh = [NSFileHandle fileHandleForWritingAtPath:@"/private/var/tmp/bkenrollfix.log"];
    if (!fh) { bkfix_log(s); return; }
    [fh seekToEndOfFile];
    [fh writeData:[line dataUsingEncoding:NSUTF8StringEncoding]];
    [fh closeFile];
    fputs(line.UTF8String, stderr);
}

// 用登录明文 spawn bktok 生成 AuthToken，返回 16 字节 NSData（失败返回 nil）
static NSData *mint_token(NSString *plaintext) {
    @try {
        NSTask *t = [NSTask new];
        t.launchPath = kBktokPath;
        NSPipe *inp = [NSPipe pipe], *outp = [NSPipe pipe];
        t.standardInput = inp; t.standardOutput = outp;
        t.standardError = [NSPipe pipe];
        [t launch];
        NSData *pw = [plaintext dataUsingEncoding:NSUTF8StringEncoding];
        [inp.fileHandleForWriting writeData:pw];
        [inp.fileHandleForWriting closeFile];
        NSData *tok = [outp.fileHandleForReading readDataToEndOfFile];
        [t waitUntilExit];
        bkfix_append([NSString stringWithFormat:@"bktok 退出码 %d，令牌 %lu 字节",
                      t.terminationStatus, (unsigned long)tok.length]);
        if (t.terminationStatus == 0 && tok.length >= 16 && tok.length <= 32) return tok;
    } @catch (NSException *e) {
        bkfix_append([NSString stringWithFormat:@"spawn bktok 异常 %@", e.reason]);
    }
    return nil;
}

// 安全调 [obj sel]（无参、返回 id），不响应则 nil
static id msg0(id obj, SEL sel) {
    if (obj && [obj respondsToSelector:sel])
        return ((id(*)(id,SEL))objc_msgSend)(obj, sel);
    return nil;
}

// 在 obj 上取 ctp 明文（非空 NSString 才算）
static NSString *ctp_of(id obj) {
    id v = msg0(obj, NSSelectorFromString(@"ctp"));
    if ([v isKindOfClass:[NSString class]] && [(NSString *)v length]) return v;
    return nil;
}

// 从 enrollVC 找持有 ctp 明文的对象。实测 ctp 在 enrollVC.delegate.parentController 上
// （prefPane 0x10c88：setCtp: 的接收者是 [controller parentController]，controller 即 enrollVC 的 delegate）。
static NSString *fetch_plaintext(id enrollVC) {
    id delegate = msg0(enrollVC, NSSelectorFromString(@"delegate"));
    bkfix_append([NSString stringWithFormat:@"enrollVC=%@ delegate=%@",
                  NSStringFromClass([enrollVC class]),
                  delegate ? NSStringFromClass([delegate class]) : @"(nil)"]);
    SEL selParent = NSSelectorFromString(@"parentController");
    id cands[4] = {msg0(delegate, selParent), delegate,
                   msg0(enrollVC, selParent), enrollVC};
    for (int i = 0; i < 4; i++) {
        NSString *p = ctp_of(cands[i]);
        if (p) {
            bkfix_append([NSString stringWithFormat:@"从 %@ 取到 ctp 明文(%lu 字符)",
                          NSStringFromClass([cands[i] class]), (unsigned long)[p length]]);
            return p;
        }
    }
    bkfix_append([NSString stringWithFormat:@"未找到 ctp 明文（delegate.parentController=%@）",
                  NSStringFromClass([msg0(delegate, selParent) class])]);
    return nil;
}

static IMP orig_setProperty = NULL;

static void hook_setProperty(id self, SEL _cmd, id value, id key) {
    @try {
        if ([key isKindOfClass:[NSString class]] && [(NSString *)key isEqualToString:@"credset"]) {
            bkfix_append(@"拦到 setProperty:forKey:@\"credset\"");
            NSString *pt = fetch_plaintext(self);
            if (pt) {
                NSData *tok = mint_token(pt);
                if (tok) {
                    bkfix_append(@"改发 authtoken，跳过 credset");
                    ((void(*)(id,SEL,id,id))orig_setProperty)(self, _cmd, tok, @"authtoken");
                    return;
                }
            }
            bkfix_append(@"取令牌失败，回退原 credset");
        }
    } @catch (NSException *e) {
        bkfix_append([NSString stringWithFormat:@"hook 异常 %@，回退", e.reason]);
    }
    ((void(*)(id,SEL,id,id))orig_setProperty)(self, _cmd, value, key);
}

// 对 enrollVC 的真实类动态交换 setProperty:forKey:（只做一次）
static void swizzle_setProperty_on(Class cls) {
    static Class done = nil;
    if (!cls || cls == done) return;
    SEL sel = NSSelectorFromString(@"setProperty:forKey:");
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) { bkfix_append([NSString stringWithFormat:@"%@ 无 setProperty:forKey:",
                            NSStringFromClass(cls)]); return; }
    orig_setProperty = method_getImplementation(m);
    method_setImplementation(m, (IMP)hook_setProperty);
    done = cls;
    bkfix_append([NSString stringWithFormat:@"已交换 -[%@ setProperty:forKey:]",
                  NSStringFromClass(cls)]);
}

static IMP orig_getEnrollVC = NULL;

// hook -[BiometricKitUI getEnrollUIViewController:bundleName:]：拿到真实 enrollVC 类并 swizzle
static id hook_getEnrollVC(id self, SEL _cmd, int a, id bundleName) {
    id vc = ((id(*)(id,SEL,int,id))orig_getEnrollVC)(self, _cmd, a, bundleName);
    @try {
        if (vc) swizzle_setProperty_on(object_getClass(vc));
    } @catch (NSException *e) {
        bkfix_append([NSString stringWithFormat:@"swizzle 异常 %@", e.reason]);
    }
    return vc;
}

__attribute__((constructor))
static void bkenrollfix_init(void) {
    bkfix_log(@"已加载");
    Class f = objc_getClass("BiometricKitUI");
    if (!f) { bkfix_append(@"找不到 BiometricKitUI 类"); return; }
    SEL sel = NSSelectorFromString(@"getEnrollUIViewController:bundleName:");
    Method m = class_getInstanceMethod(f, sel);
    if (!m) { bkfix_append(@"找不到 getEnrollUIViewController:bundleName:"); return; }
    orig_getEnrollVC = method_getImplementation(m);
    method_setImplementation(m, (IMP)hook_getEnrollVC);
    bkfix_append(@"已交换 getEnrollUIViewController:bundleName:");
}
