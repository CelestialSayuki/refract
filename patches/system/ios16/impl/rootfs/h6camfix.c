/* 15 的 H6ISP.mediacapture 有两个 flat-namespace 导入在 iOS 16 的 dyld cache 里没有符号
   （_CPLMasterImportSourceFromPHAssetImportSource 与
     _$s10Foundation4DateV7NewsUI2E10startOfDay3forAcA8CalendarV_tF），dlopen 会报 symbol not found。
   桩函数返回 0（实测这两条路径不会被调到），由 camera.py 给 H6ISP 加 LC_LOAD_DYLIB 引入。 */
void *CPLMasterImportSourceFromPHAssetImportSource(void) { return 0; }

void *h6camfix_startOfDay(void)
    __asm("_$s10Foundation4DateV7NewsUI2E10startOfDay3forAcA8CalendarV_tF");
void *h6camfix_startOfDay(void) { return 0; }
