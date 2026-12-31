// 编进 enrolltoken.dylib：让 uid 501 以外的账户也能用指纹。
//
// A8X 的 iOS sepOS 只存 uid 501 的模板，别的 uid 录到 100% 后回 67（失败）。所以发给 SEP 的 uid 一律写成 501，
// 指纹归谁由 biometrickitd 自己的名单记（identity.userID，随 TemplateList.cat 存盘），SEP 报回来时按 uuid 换回去。
// 匹配时 SEP 分不出账户，谁的手指都会报匹配，所以限定了账户的匹配报回别人的指纹时，这里改成不匹配。
// 上机试过让 SEP 自己按清单筛（BKOptionMatchSelectedIdentities，标志位 0x4000）：这一代 sepOS 不理会。
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include <os/log.h>

enum { kSEPUser = 501, kNobody = 0xffffffff };
enum { kEnroll = 0x03, kMatch = 0x04, kRemove = 0x0d, kList = 0x42, kRemoveUser = 0x48 };
// 其余开头就是 uid 的命令：拓扑、锁定状态、读写指纹设置、模板有效性、名单 uuid 和哈希、剩余名额、强制锁定
static const uint16_t kUserFirst[] = {0x11, 0x27, 0x2e, 0x2f, 0x32, 0x38, 0x3a, 0x41, 0x49};

typedef struct { uint32_t user; uint8_t uuid[16]; } Identity;
typedef struct { uint32_t flags, user; Identity extend; uint8_t rest[0x28]; } MatchCommand;
_Static_assert(sizeof(MatchCommand) == 0x44, "MatchCommand");

@interface BKIdentity : NSObject                    // BiometricKitIdentity
@property unsigned userID;
@property NSUUID *uuid;
@end
@interface BKMatchOperation : NSObject              // BiometricMatchOperation
@property unsigned userID;
@property BOOL forExtendEnrollment;
@end
@interface BKServer : NSObject                      // BiometricKitXPCServerMesa
- (NSArray<BKIdentity *> *)identities;
@end

static int (*sCommand)(id, SEL, uint16_t, uint16_t, uint16_t, const void *, size_t, void *, size_t *);
static int (*sMatch)(id, SEL, BKMatchOperation *);
static void (*sMatchResult)(id, SEL, NSData *, uint64_t);
static void (*sAdd)(id, SEL, BKIdentity *);
static id (*sFind)(id, SEL, unsigned, NSUUID *);
static uint32_t sEnrolling;                         // 正在录入的账户
static uint32_t sMatching;                          // 正在匹配的账户；不限账户或录外圈时是 0

static bool isUser(uint32_t uid) { return (int32_t)uid > 0; }      // -1 是“任何人”
static void toSEP(uint32_t *uid) { if (isUser(*uid)) *uid = kSEPUser; }

static Identity pack(BKIdentity *identity) {
    Identity out = {identity.userID};
    [identity.uuid getUUIDBytes:out.uuid];
    return out;
}

static uint32_t owner(BKServer *self, const Identity *identity) {
    for (BKIdentity *each in [self.identities copy])
        if (!memcmp(pack(each).uuid, identity->uuid, 16)) return each.userID;
    return identity->user;
}

static bool othersEnrolled(BKServer *self, uint32_t uid) {
    for (BKIdentity *each in [self.identities copy]) if (each.userID != uid) return true;
    return false;
}

static int command(BKServer *self, SEL cmd, uint16_t code, uint16_t version, uint16_t value,
                   const void *in, size_t size, void *out, size_t *outSize) {
    uint32_t uid = in && size >= 4 ? *(const uint32_t *)in : 0;
    if (code == kRemoveUser && isUser(uid) && (uid != kSEPUser || othersEnrolled(self, uid))) {    // SEP 会连别人的一起删，改成逐个删
        for (BKIdentity *each in [self.identities copy]) {
            Identity target = pack(each);
            if (target.user != uid) continue;
            target.user = kSEPUser;
            int rc = sCommand(self, cmd, kRemove, 1, 0, &target, sizeof target, NULL, NULL);
            if (rc) return rc;
        }
        return 0;
    }
    bool userFirst = code == kRemove || code == kList;
    for (size_t i = 0; i < sizeof kUserFirst / 2; i++) userFirst |= code == kUserFirst[i];
    if (!in || size < 8 - 4 * userFirst || !(userFirst || code == kEnroll || code == kMatch))
        return sCommand(self, cmd, code, version, value, in, size, out, outSize);

    NSMutableData *copy = [NSMutableData dataWithBytes:in length:size];
    uint32_t *words = copy.mutableBytes;
    if (code == kEnroll) sEnrolling = words[1];
    toSEP(&words[!userFirst]);
    if (code == kMatch && size >= sizeof(MatchCommand)) {
        MatchCommand *match = copy.mutableBytes;
        if (match->extend.user > 32) toSEP(&match->extend.user);                    // 外圈的指纹；不是外圈时这里是 ≤32 的长度或 uid
    }
    int rc = sCommand(self, cmd, code, version, value, words, size, out, outSize);
    if (code == kList && !rc && out && outSize) {                                   // 名单只留要的那个账户，否则对账会删掉别人的
        Identity *list = out;
        size_t kept = 0;
        for (size_t i = 0; i < *outSize / sizeof *list; i++) {
            Identity each = list[i];
            each.user = owner(self, &each);
            if (!isUser(uid) || each.user == uid) list[kept++] = each;
        }
        *outSize = kept * sizeof *list;
    }
    return rc;
}

static int match(BKServer *self, SEL cmd, BKMatchOperation *operation) {
    uint32_t uid = operation.userID;
    sMatching = isUser(uid) && !operation.forExtendEnrollment ? uid : 0;
    return sMatch(self, cmd, operation);
}

static void matchResult(BKServer *self, SEL cmd, NSData *result, uint64_t time) {
    if (result.length >= sizeof(Identity) && isUser(*(const uint32_t *)result.bytes)) {
        NSMutableData *copy = [result mutableCopy];
        uint32_t uid = owner(self, copy.bytes);
        if (sMatching && uid != sMatching) {
            os_log_error(OS_LOG_DEFAULT, "refract multiuser: SEP matched %u while asked for %u", uid, sMatching);
            uid = kNobody;
        }
        *(uint32_t *)copy.mutableBytes = uid;
        result = copy;
    }
    sMatchResult(self, cmd, result, time);
}

static void add(BKServer *self, SEL cmd, BKIdentity *identity) {
    if (sEnrolling && identity.userID == kSEPUser) identity.userID = sEnrolling;
    sEnrolling = 0;
    sAdd(self, cmd, identity);
}

static id find(BKServer *self, SEL cmd, unsigned uid, NSUUID *uuid) {
    id found = sFind(self, cmd, uid, uuid);
    if (found || uid != kSEPUser) return found;
    for (BKIdentity *each in [self.identities copy]) if ([each.uuid isEqual:uuid]) return each;
    return nil;
}

__attribute__((constructor)) static void install(void) {
    Class server = objc_getClass("BiometricKitXPCServerMesa");
    const struct { const char *name; IMP mine; void *original; } hooks[] = {
        {"performCommand:version:inValue:inData:inSize:outData:outSize:", (IMP)command, &sCommand},
        {"performMatchCommand:", (IMP)match, &sMatch},
        {"matchResult:timestamp:", (IMP)matchResult, &sMatchResult},
        {"addIdentityObject:", (IMP)add, &sAdd},
        {"getIdentityObjectByUserID:UUID:", (IMP)find, &sFind},
    };
    for (size_t i = 0; i < sizeof hooks / sizeof *hooks; i++) {
        Method m = class_getInstanceMethod(server, sel_registerName(hooks[i].name));
        if (m) *(IMP *)hooks[i].original = method_setImplementation(m, hooks[i].mine);
    }
}
