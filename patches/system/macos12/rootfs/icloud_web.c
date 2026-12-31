// 装进系统缓存空隙里的一小段代码，见 icloud_web.py。代替 -[MMWebKitController setLoadingRequest:] 的那次调用。
// 缓存里的函数离得远，bl 够不着，一律取地址再跳。
typedef __SIZE_TYPE__ size_t;
#define AT(name) ({ void *p; __asm__("adrp %0, " #name "\n add %0, %0, :lo12:" #name : "=r"(p)); p; })
#define SEND1 ((void *(*)(void *, const char *, void *))AT(objc_msgSend))
#define SEND2 ((void *(*)(void *, const char *, void *, void *))AT(objc_msgSend))
#define UTF8 0x08000100

static void *bracketed(const char *key) {           // hw.model → "<iPad5,3>"
    char text[64];
    size_t size = sizeof text - 2;                  // 返回时含结尾的 0
    text[0] = '<';
    if (((int (*)(const char *, void *, size_t *, void *, size_t))AT(sysctlbyname))(key, text + 1, &size, 0, 0) || size < 2) return 0;
    text[size] = '>';
    text[size + 1] = 0;
    return ((void *(*)(void *, const char *, unsigned))AT(CFStringCreateWithCString))(0, text, UTF8);
}

void *set_loading_request(void *self, const char *command, void *request) {
    void (*release)(void *) = AT(CFRelease);
    void *header = AT(client_info_key), *model = bracketed("hw.model"), *board = bracketed("hw.target");
    void *value = SEND1(request, AT(sel_value), header);
    if (value && model && board)
        SEND2(request, AT(sel_set_value), SEND2(value, AT(sel_replace), model, board), header);
    if (model) release(model);
    if (board) release(board);
    return SEND1(self, command, request);
}
