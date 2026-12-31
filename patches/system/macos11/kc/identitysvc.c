/*
 * identitysvc：iOS 内核没有这个调用（ENOSYS），opendirectoryd 登记失败就不停重试，它和 logd 各占满一个核（上机实测）。
 * 内核里没有代码会向它提交请求：登记等一律成功，取工作的线程睡到被信号打断。
 * shortcut: 不记登记者 pid 和缓存大小（要可写数据）；用到时换成 macos12/kc/xnu/identitysvc.c。
 */
typedef unsigned int uint32_t;
typedef unsigned long long user_addr_t;
typedef struct proc *proc_t;

#define KAUTH_EXTLOOKUP_WORKER (1 << 1)
#define KAUTH_GET_CACHE_SIZES  (1 << 3)
#define KAUTH_CACHE_MAX_DEFAULT 250
#define PZERO  22
#define PCATCH 0x100
#define EPERM  1

struct identitysvc_args { int opcode; int pad; user_addr_t message; };

extern int copyout(const void *, user_addr_t, unsigned long);
extern struct ucred *proc_ucred(proc_t);
extern int kauth_cred_issuser(struct ucred *);
extern int msleep(const void *, void *, int, const char *, void *);

int refract_identitysvc(proc_t p, struct identitysvc_args *uap, int *retval)
{
	static const uint32_t sizes[2] = { KAUTH_CACHE_MAX_DEFAULT, KAUTH_CACHE_MAX_DEFAULT };
	if (!kauth_cred_issuser(proc_ucred(p))) {
		return EPERM;
	}
	if (uap->opcode & KAUTH_GET_CACHE_SIZES) {
		return copyout(sizes, uap->message, sizeof(sizes));
	}
	if (uap->opcode & KAUTH_EXTLOOKUP_WORKER) {
		return msleep(sizes, 0, PZERO | PCATCH, "GRGetWork", 0);
	}
	return 0;
}
