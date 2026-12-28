/*
 * SysV IPC 公共部分：ipcperm（xnu bsd/kern/sysv_ipc.c）与 kern.sysv / kern.sysv.ipcs 两个 sysctl 节点
 * （xnu 里定义在 sysv_shm.c）。iOS 内核没编 SYSV_SEM/SYSV_MSG/SYSV_SHM，这些都不存在。
 * 启动钩子 refract_sysv_startup 建节点后依次初始化信号量与消息队列。
 * 可写全局只有 refract_sysv 一个指针（8 字节 .bss）：节点 oid、信号量与消息队列的状态都挂在它下面，
 * 启动时 kalloc（oid 要常驻，注册后不释放）。
 */
#include "sysv_ipc.h"

extern struct sysctl_oid_list sysctl__kern_children;

struct sysv_root *refract_sysv;
#define N refract_sysv

/*
 * xnu ipcperm：超级用户全给；属主/创建者按属主位（IPC_M 只给他们）；其余人按组位/其他位，
 * 组身份同时看 gid 与 cgid。
 */
int refract_ipcperm(kauth_cred_t cred, struct ipc_perm *perm, int mode_req)
{
	uid_t uid = kauth_cred_getuid(cred);
	int want_mod_controlinfo = (mode_req & IPC_M);
	int is_member;
	mode_t mode_owner = (perm->mode & S_IRWXU);
	mode_t mode_group = (mode_t)((perm->mode & S_IRWXG) << 3);
	mode_t mode_world = (mode_t)((perm->mode & S_IRWXO) << 6);

	if (!suser(cred, NULL)) {
		return 0;
	}
	if (uid == perm->cuid || uid == perm->uid) {
		if (want_mod_controlinfo) {
			return 0;
		}
		return (mode_req & mode_owner) == mode_req ? 0 : EACCES;
	} else if (want_mod_controlinfo) {
		return EPERM;
	}
	if ((mode_req & mode_group & mode_world) == mode_req) {
		return 0;
	}
	if ((mode_req & mode_group) != mode_req) {
		if ((!kauth_cred_ismember_gid(cred, perm->gid, &is_member) && is_member) &&
		    ((perm->gid == perm->cgid) ||
		    (!kauth_cred_ismember_gid(cred, perm->cgid, &is_member) && is_member))) {
			return EACCES;
		}
		return (mode_req & mode_world) != mode_req ? EACCES : 0;
	}
	if ((!kauth_cred_ismember_gid(cred, perm->gid, &is_member) && is_member) ||
	    ((perm->gid != perm->cgid) &&
	    (!kauth_cred_ismember_gid(cred, perm->cgid, &is_member) && is_member))) {
		return 0;
	}
	return (mode_req & mode_world) != mode_req ? EACCES : 0;
}

void refract_sysv_add_oid(struct sysctl_oid *o, struct sysctl_oid_list *parent, const char *name,
    uint32_t kind, void *arg1, sysctl_handler_t *handler, const char *fmt, const char *descr)
{
	o->oid_parent = parent;
	o->oid_number = (parent == &sysctl__kern_children) ? KERN_SYSV : OID_AUTO;
	o->oid_kind = (int)(kind | CTLFLAG_OID2);
	o->oid_arg1 = arg1;
	o->oid_name = name;
	o->oid_handler = handler;
	o->oid_fmt = fmt;
	o->oid_descr = descr;
	o->oid_version = SYSCTL_OID_VERSION;
	sysctl_register_oid(o);
}

struct sysctl_oid_list *refract_sysv_children(void)
{
	return &N->sysv_children;
}

struct sysctl_oid_list *refract_sysv_ipcs_children(void)
{
	return &N->ipcs_children;
}

void refract_sysv_startup(void)
{
	if (N != NULL) {
		return;
	}
	N = kalloc_data(sizeof(*N), Z_WAITOK | Z_ZERO | Z_NOFAIL);
	refract_sysv_add_oid(&N->sysv, &sysctl__kern_children, "sysv",
	    CTLTYPE_NODE | CTLFLAG_RW | CTLFLAG_LOCKED | CTLFLAG_ANYBODY, &N->sysv_children, NULL, "N", "SYSV");
	refract_sysv_add_oid(&N->ipcs, &N->sysv_children, "ipcs",
	    CTLTYPE_NODE | CTLFLAG_RW | CTLFLAG_LOCKED | CTLFLAG_ANYBODY, &N->ipcs_children, NULL, "N", "SYSVIPCS");
	refract_sem_startup();
	refract_msg_startup();
	refract_shm_startup();
}
