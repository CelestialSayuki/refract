// 设置的读写：每项一个键 "域.名字"，界面、情景（平板/电脑）、命令行都走这里
#import <Cocoa/Cocoa.h>
NSString *L(NSString *en);                      // 按系统语言翻译（strings/*.strings，键就是英文原文）
id RGet(NSString *key);                         // 当前值（没设过就是默认值）
void RSet(NSString *key, id value);             // 立即套用；要 root 的走助手，失败时发 RFailed
void RRefresh(void);                            // 重读不走偏好系统的那些（触摸、电源、SSH）
NSArray<NSString *> *RKeys(void);
NSDictionary *RProfile(NSString *name);         // tablet | computer
void RApply(NSDictionary *values);
NSString *RActiveProfile(void);                 // 都对得上才算；nil = 自定义
void RRememberOriginal(void);                   // 第一次打开时记下原样
void RRestoreOriginal(void);
void RPendingWait(void);                        // 命令行用：等助手都回了话
extern NSNotificationName const RChanged, RFailed;
