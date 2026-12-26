/*
 * NVRAM common 分区给睡眠 ART 预留空间（J81 只有 2032 字节，写满后睡眠存 ART 失败，AppleSEPManager panic
 * "capturing sleep ART"）。挂在 IONVRAMCHRPHandler 写 common 分区的容量比较上（hooks.S hk_nvram_reserve），
 * 原比较是"已用 - 旧条目 + 新条目 <= 分区大小"，这里只改右边的上限：
 *   上限 = 分区大小 - max(0, 预留 - ART 现占)
 * 删除、不变大的更新、com.apple.System.* 与 auto-boot 仍按整个分区算。超限时原代码返回 kIOReturnNoSpace。
 * 预留 0x180：J81 实测 ART 148 字节，写成条目 197～200 字节；148 字节最坏转义后的条目 322 字节。
 */
typedef unsigned int uint32_t;
typedef struct OSObject OSObject;

#define ART "com.apple.System.sep.art"
#define SYSTEM_PREFIX "com.apple.System."
#define ART_RESERVE 0x180u

extern int strcmp(const char *, const char *);
extern int strncmp(const char *, const char *, unsigned long);
extern OSObject *os_dictionary_get(const void *dict, const char *key) __asm__("ZNK12OSDictionary9getObjectEPKc");
/* 内核自己算条目占用（"名=转义后的值\0"）的函数；buf 为空时只算长度 */
extern int nvram_entry_size(char *buf, uint32_t *len, const char *name, OSObject *value);

uint32_t refract_nvram_limit(const char *handler, const char *name, uint32_t old_len, uint32_t new_len)
{
	uint32_t size = *(const uint32_t *)(handler + 0x38);       /* common 分区大小 */
	const void *dict = **(const void *const *const *)(handler + 0x48);
	OSObject *art;
	uint32_t used = 0;

	if (new_len <= old_len || strcmp(name, "auto-boot") == 0 ||
	    strncmp(name, SYSTEM_PREFIX, sizeof(SYSTEM_PREFIX) - 1) == 0) {
		return size;
	}
	art = os_dictionary_get(dict, ART);
	if (art != 0 && !nvram_entry_size(0, &used, ART, art)) {
		used = 0;
	}
	return used < ART_RESERVE ? size - (ART_RESERVE - used) : size;
}
