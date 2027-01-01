#import <Foundation/Foundation.h>
extern NSString *const IPAMarker;       // Info.plist 里的标记：这个应用是本程序装的，可以覆盖
// file：.ipa、.tipa、.zip、.deb 或 .app。转换、签名后放进 folder，返回装好的位置；失败返回 nil，error 的说明是给用户看的英文原文
NSURL *IPAInstall(NSURL *file, NSURL *folder, void (^step)(NSString *), NSError **error);
