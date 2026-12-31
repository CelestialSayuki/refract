/*
 * macOS 的串口蓝牙驱动一匹配就独占串口，而芯片固件要由用户态 BlueTool 先从同一个串口灌进去。
 * 驱动的 personality 多要求一个属性（见 kextport/build.py 的 LATE），灌完固件后由这个调用（只许 root）加上并重新匹配。
 * 可重复调用：分类里已有驱动时 IOKit 不会再匹配一次。
 */
typedef struct proc *proc_t;
typedef void *object_t;
#define EPERM     1
#define ENXIO     6
#define ETIMEDOUT 60

extern struct ucred *proc_ucred(proc_t);
extern int kauth_cred_issuser(struct ucred *);
/* 内核符号表去掉了前导下划线（kcc） */
extern object_t service_matching(const char *, object_t) __asm("ZN9IOService15serviceMatchingEPKcP12OSDictionary");
extern object_t name_matching(const char *, object_t) __asm("ZN9IOService12nameMatchingEPKcP12OSDictionary");
extern object_t wait_matching(object_t, unsigned long long) __asm("ZN9IOService22waitForMatchingServiceEP12OSDictionaryy");
extern _Bool set_property(object_t, const char *, _Bool) __asm("ZN15IORegistryEntry11setPropertyEPKcb");
extern void register_service(object_t, unsigned int) __asm("ZN9IOService15registerServiceEj");

int refract_bluetooth_ready(proc_t p, void *uap, int *retval)
{
	object_t match, port;
	(void)uap;
	(void)retval;
	if (!kauth_cred_issuser(proc_ucred(p))) {
		return EPERM;
	}
	match = service_matching("IORS232SerialStreamSync", 0);
	if (match == 0 || name_matching("bluetooth", match) == 0) {
		return ENXIO;
	}
	port = wait_matching(match, 5000000000ull);          /* shortcut: match 与 port 不释放，每次开机只调一次 */
	if (port == 0) {
		return ETIMEDOUT;
	}
	set_property(port, "refract-bluetooth-ready", 1);
	register_service(port, 0);
	return 0;
}
