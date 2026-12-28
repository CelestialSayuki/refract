/*
 * identitysvc（系统调用 293）：iOS 内核没编 CONFIG_EXT_RESOLVER，这一项是 nosys（ENOSYS）。
 * macOS 的 opendirectoryd 开机注册为内核身份解析服务（KAUTH_EXTLOOKUP_REGISTER），失败就立刻重试，
 * 统一日志一秒几千条 "Fatal error registering for Kernel identity service requests"，logd 跟着满载，
 * 把 WindowServer 饿到被 watchdogd 判定初始化超时。
 * 按 xnu bsd/kern/kern_credential.c 的 identitysvc 实现接口：注册/注销、缓存大小、清缓存照常；
 * 这个内核里没有任何代码向外部解析器提交请求（kauth 的 GUID/SID 查询走的是内核内建路径），
 * 所以取工作（KAUTH_EXTLOOKUP_WORKER）没有请求可给：可中断地睡眠，与 macOS 上请求队列为空时相同；
 * 交结果（KAUTH_EXTLOOKUP_RESULT）没有对应请求，按 xnu 的处理忽略。
 */
typedef unsigned int uint32_t;
typedef unsigned long long user_addr_t;
typedef struct proc *proc_t;
typedef struct ucred *kauth_cred_t;

#define KAUTH_EXTLOOKUP_REGISTER    0
#define KAUTH_EXTLOOKUP_RESULT      (1 << 0)
#define KAUTH_EXTLOOKUP_WORKER      (1 << 1)
#define KAUTH_EXTLOOKUP_DEREGISTER  (1 << 2)
#define KAUTH_GET_CACHE_SIZES       (1 << 3)
#define KAUTH_SET_CACHE_SIZES       (1 << 4)
#define KAUTH_CLEAR_CACHES          (1 << 5)
#define PCATCH 0x100
#define PZERO  22
#define EPERM  1
#define EINVAL 22

struct kauth_cache_sizes {
	uint32_t kcs_group_size;
	uint32_t kcs_id_size;
};

struct identitysvc_args {
	int opcode;
	char opcode_pad[4];
	user_addr_t message;
};

extern int copyin(user_addr_t, void *, unsigned long);
extern int copyout(const void *, user_addr_t, unsigned long);
extern kauth_cred_t proc_ucred(proc_t);
extern int kauth_cred_issuser(kauth_cred_t);
extern int msleep(void *, void *, int, const char *, void *);

static int identity_resolver_pid;
static struct kauth_cache_sizes identity_cache;     /* 可写区开机清零：0 表示默认值 */
#define KAUTH_CACHE_MAX_DEFAULT 250                     /* xnu KAUTH_*_CACHE_MAX_DEFAULT */
static int identity_no_work;

extern int proc_pid(proc_t);

int refract_identitysvc(proc_t p, struct identitysvc_args *uap, int *retval)
{
	int opcode = uap->opcode;
	int error = 0;
	(void)retval;
	if (!kauth_cred_issuser(proc_ucred(p))) {
		return EPERM;
	}
	if (opcode == KAUTH_EXTLOOKUP_DEREGISTER) {
		if (identity_resolver_pid == proc_pid(p)) {
			identity_resolver_pid = 0;
		}
		return 0;
	}
	if (opcode == KAUTH_EXTLOOKUP_REGISTER) {
		identity_resolver_pid = proc_pid(p);
		return 0;
	}
	if (opcode & (KAUTH_GET_CACHE_SIZES | KAUTH_SET_CACHE_SIZES)) {
		struct kauth_cache_sizes sz;
		if (uap->message == 0) {
			return EINVAL;
		}
		if (opcode & KAUTH_SET_CACHE_SIZES) {
			error = copyin(uap->message, &sz, sizeof(sz));
			if (error) {
				return error;
			}
			identity_cache = sz;
		} else {
			sz = identity_cache;
			if (sz.kcs_group_size == 0) {
				sz.kcs_group_size = KAUTH_CACHE_MAX_DEFAULT;
			}
			if (sz.kcs_id_size == 0) {
				sz.kcs_id_size = KAUTH_CACHE_MAX_DEFAULT;
			}
			error = copyout(&sz, uap->message, sizeof(sz));
		}
		return error;
	}
	if (opcode & KAUTH_CLEAR_CACHES) {
		return 0;
	}
	if (identity_resolver_pid != proc_pid(p)) {
		return EPERM;
	}
	if (opcode & KAUTH_EXTLOOKUP_WORKER) {
		/* 没有请求会到来：睡到被信号打断（进程退出/重注册时） */
		return msleep(&identity_no_work, (void *)0, PZERO | PCATCH, "GRGetWork", (void *)0);
	}
	return 0;
}
