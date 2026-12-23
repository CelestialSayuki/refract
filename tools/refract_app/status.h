// "状态"页：内存、交换、处理器、GPU、温度、电池的实时读数，以及给错误报告用的诊断文本
#import "ui.h"
@interface StatusGrid : Flip                    // 六个方块；只在看得见时每 2 秒读一次
@end
NSString *StatusScrub(NSString *text);          // 去掉用户名、主机名、地址、各种编号
void StatusExport(void (^done)(NSURL *file));   // 后台生成到个人文件夹；失败 = nil
