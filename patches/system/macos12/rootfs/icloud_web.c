// 装进系统缓存空隙里的一小段代码，见 icloud_web.py。代替 MMWebKitViewController 通知“页面加载完”的那次调用。
// 缓存里的函数离得远，bl 够不着，一律取地址再跳。
#define AT(name) ({ void *p; __asm__("adrp %0, " #name "\n add %0, %0, :lo12:" #name : "=r"(p)); p; })
#define SEND ((void *(*)(void *, const char *, const void *))AT(objc_msgSend))

static const char RESIZE[] = "if (window.Setup && Setup.windowResize) { Setup.device = Setup.OTHER; Setup.windowResize(); }";

void finish_loading(void *delegate, const char *command, void *controller) {
    SEND(delegate, command, controller);
    void *view = SEND(SEND(controller, AT(sel_controller), 0), AT(sel_view), 0);
    void *script = ((void *(*)(void *, const char *, unsigned))AT(CFStringCreateWithCString))(0, RESIZE, 0x08000100);
    SEND(view, AT(sel_evaluate), script);
    ((void (*)(void *))AT(CFRelease))(script);
}
