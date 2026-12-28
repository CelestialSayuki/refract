/*
 * SysV IPC（sysv_ipc.c / sysv_sem.c / sysv_msg.c）共用的类型、常量与宿主接口。
 * 定义照 xnu-8020 的 bsd/sys/ipc.h、sem.h、sem_internal.h、msg.h、ipcs.h、sysctl.h；
 * 用户可见的结构按 macOS 64 位布局（user64_*）。arm64 iOS 内核上只有 64 位进程，32 位布局不实现。
 */
#ifndef REFRACT_SYSV_IPC_H
#define REFRACT_SYSV_IPC_H

typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef int int32_t;
typedef long long int64_t;
typedef unsigned long long uint64_t;
typedef unsigned long size_t;
typedef unsigned long uintptr_t;
typedef unsigned long long user_addr_t;
typedef unsigned int uid_t;
typedef unsigned int gid_t;
typedef unsigned short mode_t;
typedef int key_t;
typedef int pid_t;
typedef struct proc *proc_t;
typedef struct ucred *kauth_cred_t;
typedef void lck_mtx_t;

#define NULL ((void *)0)

/* errno（Darwin） */
#define EPERM   1
#define ENOENT  2
#define EINTR   4
#define E2BIG   7
#define ENOMEM  12
#define EACCES  13
#define EEXIST  17
#define EINVAL  22
#define EFBIG   27
#define ENOSPC  28
#define ERANGE  34
#define EAGAIN  35
#define EIDRM   90
#define ENOMSG  91

/* ipc.h */
#define IPC_CREAT   001000
#define IPC_EXCL    002000
#define IPC_NOWAIT  004000
#define IPC_PRIVATE 0
#define IPC_RMID    0
#define IPC_SET     1
#define IPC_STAT    2
#define IPC_R       000400
#define IPC_W       000200
#define IPC_M       010000
#define IPCID_TO_IX(id)  ((id) & 0xffff)
#define IPCID_TO_SEQ(id) (((id) >> 16) & 0xffff)
#define IXSEQ_TO_IPCID(ix, perm) (((perm)._seq << 16L) | ((ix) & 0xffff))

#define S_IRWXU 0000700
#define S_IRWXG 0000070
#define S_IRWXO 0000007

/* 睡眠优先级 */
#define PZERO  22
#define PCATCH 0x100

/* zalloc 标志 */
#define Z_WAITOK 0x0000
#define Z_ZERO   0x0004
#define Z_NOFAIL 0x8000

#pragma pack(4)
struct ipc_perm {
	uid_t uid;
	gid_t gid;
	uid_t cuid;
	gid_t cgid;
	mode_t mode;
	unsigned short _seq;
	key_t _key;
};
#pragma pack()
_Static_assert(sizeof(struct ipc_perm) == 24, "ipc_perm");

/* ipcs.h：kern.sysv.ipcs.* 的命令结构（64 位） */
#define IPCS_MAGIC    0x00000001
#define IPCS_SEM_CONF 0x00000010
#define IPCS_SEM_ITER 0x00000020
#define IPCS_MSG_CONF 0x00000100
#define IPCS_MSG_ITER 0x00000200
struct user_IPCS_command {
	int ipcs_magic;
	int ipcs_op;
	int ipcs_cursor;
	int ipcs_datalen;
	user_addr_t ipcs_data;
};

/* sysctl.h（xnu-8020，80 字节） */
struct sysctl_oid;
struct sysctl_oid_list {
	struct sysctl_oid *slh_first;
};
struct sysctl_req {
	proc_t p;
	int lock;
	user_addr_t oldptr;
	size_t oldlen;
	size_t oldidx;
	int (*oldfunc)(struct sysctl_req *, const void *, size_t);
	user_addr_t newptr;
	size_t newlen;
	size_t newidx;
	int (*newfunc)(struct sysctl_req *, void *, size_t);
};
typedef int sysctl_handler_t(struct sysctl_oid *, void *, int, struct sysctl_req *);
struct sysctl_oid {
	struct sysctl_oid_list *oid_parent;
	struct sysctl_oid *oid_link;
	int oid_number;
	int oid_kind;
	void *oid_arg1;
	int oid_arg2;
	const char *oid_name;
	sysctl_handler_t *oid_handler;
	const char *oid_fmt;
	const char *oid_descr;
	int oid_version;
	int oid_refcnt;
};
_Static_assert(sizeof(struct sysctl_oid) == 80, "sysctl_oid");
#define CTLTYPE_NODE    1
#define CTLTYPE_INT     2
#define CTLFLAG_RD      0x80000000u
#define CTLFLAG_WR      0x40000000u
#define CTLFLAG_RW      (CTLFLAG_RD | CTLFLAG_WR)
#define CTLFLAG_ANYBODY 0x10000000u
#define CTLFLAG_LOCKED  0x00800000u
#define CTLFLAG_OID2    0x00400000u
#define OID_AUTO        (-1)
#define KERN_SYSV       42
#define SYSCTL_OID_VERSION 1
#define SYSCTL_IN(r, p, l)  ((r)->newfunc)(r, p, l)
#define SYSCTL_OUT(r, p, l) ((r)->oldfunc)(r, p, l)

struct timeval_k {
	long tv_sec;
	int tv_usec;
};

/* ---- 宿主内核接口 ---- */
extern int copyin(user_addr_t, void *, size_t);
extern int copyout(const void *, user_addr_t, size_t);
extern void bzero(void *, size_t);
extern void *memcpy(void *, const void *, size_t);
extern void *kalloc_data(size_t, int);
extern void kfree_data(void *, size_t);
extern void *lck_grp_alloc_init(const char *, void *);
extern lck_mtx_t *lck_mtx_alloc_init(void *, void *);
extern void lck_mtx_lock(lck_mtx_t *);
extern void lck_mtx_unlock(lck_mtx_t *);
extern int msleep(void *, lck_mtx_t *, int, const char *, void *);
extern void wakeup(void *);
extern void microtime(struct timeval_k *);
extern kauth_cred_t kauth_cred_get(void);
extern uid_t kauth_cred_getuid(kauth_cred_t);
extern gid_t kauth_cred_getgid(kauth_cred_t);
extern int kauth_cred_ismember_gid(kauth_cred_t, gid_t, int *);
extern int suser(kauth_cred_t, unsigned short *);
extern int proc_pid(proc_t);
extern proc_t current_proc(void);
extern void sysctl_register_oid(struct sysctl_oid *);
extern void panic(const char *, ...) __attribute__((noreturn));
extern void unix_syscall_return(int) __attribute__((noreturn));

static inline long sysv_time(void)
{
	struct timeval_k tv;
	microtime(&tv);
	return tv.tv_sec;
}

/* 系统调用的可取消点（xnu __pthread_testcancel(1)，宿主里是内联的：uthread 与 thread 同块，uu_flag 在
 * thread + UTHREAD_UU_FLAG）：清 UT_NOTCANCELPT；已请求取消且未禁用/未处理时以 EINTR 直接返回用户态 */
#define UT_NOTCANCELPT   0x00000004
#define UT_CANCEL        0x00000008
#define UT_CANCELED      0x00000010
#define UT_CANCELDISABLE 0x00000020
static inline void sysv_testcancel(void)
{
	char *th;
	uint32_t *flag;
	__asm__ volatile ("mrs %0, tpidr_el1" : "=r"(th));
	flag = (uint32_t *)(th + UTHREAD_UU_FLAG);
	*flag &= ~UT_NOTCANCELPT;
	if ((*flag & (UT_CANCELDISABLE | UT_CANCEL | UT_CANCELED)) == UT_CANCEL) {
		unix_syscall_return(EINTR);
	}
}

/* 全部 SysV 状态的根（sysv_ipc.c 里唯一的可写全局，启动钩子 kalloc） */
struct sysv_root {
	struct sysctl_oid sysv;                 /* kern.sysv */
	struct sysctl_oid ipcs;                 /* kern.sysv.ipcs */
	struct sysctl_oid_list sysv_children;
	struct sysctl_oid_list ipcs_children;
	struct sem_state *sem;
	struct msg_state *msg;
};
extern struct sysv_root *refract_sysv;

/* sysv_ipc.c */
int refract_ipcperm(kauth_cred_t cred, struct ipc_perm *perm, int mode_req);
void refract_sysv_add_oid(struct sysctl_oid *o, struct sysctl_oid_list *parent, const char *name,
    uint32_t kind, void *arg1, sysctl_handler_t *handler, const char *fmt, const char *descr);
struct sysctl_oid_list *refract_sysv_children(void);       /* kern.sysv 的子表（shm 的 shmmax 等也挂这里） */
struct sysctl_oid_list *refract_sysv_ipcs_children(void);  /* kern.sysv.ipcs 的子表 */
void refract_sem_startup(void);
void refract_msg_startup(void);
void refract_shm_startup(void);

#endif
