// 13.7 的 OpenGLES 前端把它当 GLEngine 加载（路径字符串在共享缓存里改成 GLEngin2）。真正的引擎是 12.5.8 的 GLEngine（GLEngin3，re-export）。
// 前端只有三个调用会碰到后端的共享状态：gfxCreateSharedState / gfxRetainSharedStateAndHash / gfxReleaseSharedStateAndHash。
// 它们在缓存里被改成经三个槽跳转；前端总是先加载引擎再建共享状态，所以在构造函数里把槽填成 12 的实现。
//
// 这组库原版都在共享缓存里，永远不会卸载；现在是独立文件，上下文销毁时会被 dlclose 带走。dyld 只留下含 ObjC 的（AGXGLDriver、
// AGXCompilerConnectio2），把它们依赖的 libCoreFSCach2 等卸掉，下一次建上下文就跳进已释放的地址。所以链接上这些库并让自己常驻。
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>

void *gfxCreateSharedState(void);                       // 12 的 libGFXShare2.dylib
void *gfxRetainSharedStateAndHash(void);
void *gfxReleaseSharedStateAndHash(void);

__attribute__((constructor)) static void hook(void) {
    void *front = dlopen("/System/Library/Frameworks/OpenGLES.framework/libGFXShared.dylib", RTLD_NOW);
    char *anchor = front ? dlsym(front, "gfxCreateSharedState") : 0;
    if (!anchor)
        abort();
    void **slot = (void **)(anchor + SLOT_DISTANCE);    // 缓存整体滑动，代码到数据的距离不变
    slot[0] = gfxCreateSharedState;
    slot[1] = gfxRetainSharedStateAndHash;
    slot[2] = gfxReleaseSharedStateAndHash;
    Dl_info self;
    if (!dladdr((void *)hook, &self) || !dlopen(self.dli_fname, RTLD_NOW))   // 多持一次引用，不 dlclose
        abort();
}
