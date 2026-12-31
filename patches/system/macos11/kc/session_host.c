/*
 * macos12/kc/xnu/audit_session.c 用到、而 iOS 14.8（xnu-7195）没有或形式不同的内核接口。
 * 对照 macOS 11.6 自己的内核（同为 xnu-7195，编了 CONFIG_AUDIT）写成。
 */
typedef unsigned int uint32_t;
typedef unsigned long size_t;
typedef struct proc *proc_t;
typedef struct ucred *kauth_cred_t;
typedef struct ipc_port *ipc_port_t;

#define PROC_UCRED_MLOCK 0xe0
#define PROC_UCRED       0xf0
#define IO_BITS_KOTYPE   0x3ffu
#define Z_ZERO           0x4

struct cred_block { void *isa; int flags, reserved; kauth_cred_t (*invoke)(struct cred_block *, kauth_cred_t); };

extern void *memset(void *, int, size_t);
extern void *IOMalloc(size_t);
extern void IOFree(void *, size_t);
extern void lck_mtx_lock(void *);
extern void lck_mtx_unlock(void *);
extern void kauth_cred_ref(kauth_cred_t);
extern void kauth_cred_unref(kauth_cred_t *);
extern void ipc_port_dealloc_special(ipc_port_t);
extern char refract_data_start[], refract_data_end[];

/* 可写状态在 __DATA 段尾，开机内容不保证：bsd_init 造第一个凭据之前（单线程，只走一次）整体清零。
 * 不看魔数：热重启后内存里可能还留着上次的。 */
void refract_session_startup(void)
{
	memset(refract_data_start, 0, (size_t)(refract_data_end - refract_data_start));
}

/* Z_NOWAIT 不支持：唯一的用处（audit_sdev_append）只持有可睡眠的互斥锁 */
void *kalloc_data(size_t size, int flags)
{
	void *p = IOMalloc(size);
	if (p && (flags & Z_ZERO)) {
		memset(p, 0, size);
	}
	return p;
}

void kfree_data(void *p, size_t size) { IOFree(p, size); }

/* 同 11.6 的 audit_session_join_internal：全程持 p_ucred_mlock。block 吃掉进程对旧凭据的引用、
 * 返回带引用的新凭据；只换审计会话，uid/gid 没变，不用 PROC_UPDATE_CREDS_ONPROC。
 * 总是返回真：11.6 不管凭据变没变都重盖 token（会话原地改 auid 时凭据指针不变，token 却要更新）。 */
int kauth_cred_proc_update(proc_t p, int setugid, struct cred_block *b)
{
	void *lock = (char *)p + PROC_UCRED_MLOCK;
	kauth_cred_t volatile *slot = (kauth_cred_t volatile *)((char *)p + PROC_UCRED);
	kauth_cred_t old;
	(void)setugid;
	lck_mtx_lock(lock);
	old = *slot;
	kauth_cred_ref(old);
	*slot = b->invoke(b, old);
	lck_mtx_unlock(lock);
	kauth_cred_unref(&old);
	return 1;
}

/* 11.6 的 audit_session_portdestroy：清类型和对象，再 ipc_port_dealloc_special（它自己加锁） */
void ipc_port_lock(ipc_port_t port) { (void)port; }
void ipc_kobject_dealloc_port_and_unlock(ipc_port_t port, uint32_t mscount, int type)
{
	(void)mscount;
	(void)type;
	*(volatile uint32_t *)port &= ~IO_BITS_KOTYPE;
	*(void *volatile *)((char *)port + PORT_KOBJECT) = 0;
	ipc_port_dealloc_special(port);
}
