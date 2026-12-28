/*
 * SysV 共享内存：iOS 内核没编 SYSV_SHM，253 shmsys、262 shmat、263 shmctl、264 shmdt、265 shmget 都是 nosys。
 * 按 xnu-8020 bsd/kern/sysv_shm.c 移植（ipcperm、kern.sysv / kern.sysv.ipcs 节点用 sysv_ipc.c 的），语义同 xnu：
 *   段由 mach_make_memory_entry_64(MAP_MEM_NAMED_CREATE) 建命名内存对象（按 ANON_MAX_SIZE 分块），
 *   shmat 先 mach_vm_map 占位（PROT_NONE、INHERIT_NONE），再逐块 VM_FLAGS_OVERWRITE 映射成 INHERIT_SHARE；
 *   shmdt / 进程退出 mach_vm_deallocate；IPC_RMID 后最后一个分离才释放；kern.sysv.shm*（可读写）与 kern.sysv.ipcs.shm。
 * 与 xnu 的不同：
 *   - proc->vm_shm 在宿主里位置未知且无人维护，每进程的附着表改挂在本模块的链表里（按 proc 指针）；
 *   - 可写区只有一个指针（shm_G），其余状态在 refract_shm_startup 里 kalloc；只实现 64 位进程布局；
 *   - shmat 占位成功但覆盖映射失败时整段回收占位（xnu 只回收已映射部分，占位泄漏）；
 *   - 建段失败时把槽位复原为 FREE（xnu 留成 ALLOCATED|REMOVED，同 key 的 shmget 会永远睡下去），
 *     等待正在建的段用 msleep 让出子系统锁（xnu 用 tsleep 持锁睡）；空闲计数不一致时返回 ENOSPC（xnu panic）。
 * 生命周期挂钩（hooks.S）：refract_shm_fork(父, 子)、refract_shm_forkfree(子)、refract_shm_exit(p)、refract_shm_exec(p)。
 */
#include "sysv_ipc.h"

typedef unsigned long long user_size_t;
typedef long long user_time_t;
typedef int kern_return_t;
typedef struct ipc_port *ipc_port_t;
typedef void *vm_map_t;
typedef void *task_t;

#define EMFILE  24
#define PLOCK   36

#define KERN_SUCCESS            0
#define KERN_INVALID_ADDRESS    1
#define KERN_PROTECTION_FAILURE 2
#define KERN_NO_SPACE           3

#define VM_PROT_NONE    0
#define VM_PROT_READ    1
#define VM_PROT_WRITE   2
#define VM_PROT_DEFAULT (VM_PROT_READ | VM_PROT_WRITE)
#define VM_FLAGS_FIXED     0x0000
#define VM_FLAGS_ANYWHERE  0x0001
#define VM_FLAGS_OVERWRITE 0x4000
#define VM_INHERIT_SHARE 0
#define VM_INHERIT_NONE  2
#define MAP_MEM_NAMED_CREATE 0x020000

#define PAGE_SHIFT 14                                   /* A8X：内核页 16K */
#define PAGE_MASK  ((1ULL << PAGE_SHIFT) - 1)
#define ANON_MAX_SIZE ((1ULL << 32) - (1ULL << PAGE_SHIFT))
#define btoc(x) (((x) + PAGE_MASK) >> PAGE_SHIFT)

#define ACCESSPERMS (S_IRWXU | S_IRWXG | S_IRWXO)
#define SHM_RDONLY 010000
#define SHM_RND    020000

#define SHMSEG_FREE      0x0200
#define SHMSEG_REMOVED   0x0400
#define SHMSEG_ALLOCATED 0x0800
#define SHMSEG_WANTED    0x1000

#define SHMID_IS_VALID(x) ((x) >= 0)
#define SHMID_UNALLOCATED (-1)
#define SHMID_SENTINEL    (-2)

#define DEFAULT_SHMMAX (4 * 1024 * 1024)
#define DEFAULT_SHMMIN 1
#define DEFAULT_SHMMNI 32
#define DEFAULT_SHMSEG 8
#define DEFAULT_SHMALL 1024
#define INT32_MAX 0x7fffffff

#define IPCS_SHM_CONF 0x00000001
#define IPCS_SHM_ITER 0x00000002
#define CTLTYPE_QUAD  4

#pragma pack(4)
struct user_shmid_ds {                                  /* 64 位进程的 shmid_ds */
	struct ipc_perm shm_perm;
	user_size_t shm_segsz;
	pid_t shm_lpid;
	pid_t shm_cpid;
	short shm_nattch;
	user_time_t shm_atime;
	user_time_t shm_dtime;
	user_time_t shm_ctime;
	user_addr_t shm_internal;
};
#pragma pack()
_Static_assert(sizeof(struct user_shmid_ds) == 76, "user_shmid_ds");

struct shminfo {
	int64_t shmmax;
	int64_t shmmin;
	int64_t shmmni;
	int64_t shmseg;
	int64_t shmall;
};

struct shm_handle {
	ipc_port_t shm_object;                          /* 命名内存对象的 send right */
	uint64_t shm_handle_size;
	struct shm_handle *shm_handle_next;
};

struct shmid_kernel {
	struct user_shmid_ds u;                         /* u.shm_internal 始终为 0（xnu 用它藏句柄指针） */
	struct shm_handle *handle;
};

struct shmmap_state {
	uint64_t va;
	int shmid;
	int pad;
};

/* 代替 proc->vm_shm：每个有附着表的进程一项 */
struct shm_proc {
	struct shm_proc *next;
	proc_t p;
	int nsegs;                                      /* map[] 有 nsegs+1 项（末项 SENTINEL） */
	int pad;
	struct shmmap_state map[];
};

enum { OID_SHMMAX, OID_SHMMIN, OID_SHMMNI, OID_SHMSEG, OID_SHMALL, OID_IPCS_SHM, OID_COUNT };

struct shm_state {
	lck_mtx_t *mtx;                                 /* SYSV_SHM_SUBSYS_LOCK */
	struct shminfo info;
	struct shmid_kernel *segs;
	int inited;
	int last_free;
	int nused;
	int committed;
	struct shm_proc *procs;
	int nprocs;                                     /* 生命周期钩子的无锁快速判断 */
	struct sysctl_oid oids[OID_COUNT];
};

extern task_t current_task(void);
extern vm_map_t get_task_map(task_t);
extern uint64_t vm_map_page_mask(vm_map_t);             /* 返回 vm_map_offset_t */
extern int vm_map_page_size(vm_map_t);
extern kern_return_t mach_make_memory_entry_64(vm_map_t, uint64_t *, uint64_t, int, ipc_port_t *, ipc_port_t);
/*
 * mach_vm_map(map, &addr, size, mask, flags, port, offset, copy, cur, max, inherit)：11 个参数，后三个在栈上。
 * 宿主是 Darwin ABI（栈参数按自然大小紧排：cur@sp+0、max@sp+4、inherit@sp+8，见 mach_vm_map_external 反汇编），
 * 这里用 AAPCS64 编译（栈参数各占 8 字节），所以把 cur|max<<32 拼成第 9 个参数、inherit 作第 10 个。
 */
extern kern_return_t mach_vm_map_external(vm_map_t, uint64_t *, uint64_t, uint64_t, int, ipc_port_t, uint64_t, int,
    uint64_t prot_pair, uint64_t inherit);
extern kern_return_t mach_vm_deallocate(vm_map_t, uint64_t, uint64_t);
extern void ipc_port_release_send(ipc_port_t);          /* = mach_memory_entry_port_release（宿主未导出） */

static struct shm_state *shm_G;                         /* 唯一的可写全局（8 字节） */
#define G shm_G
#define SHM_LOCK()   lck_mtx_lock(G->mtx)
#define SHM_UNLOCK() lck_mtx_unlock(G->mtx)

static vm_map_t shm_current_map(void)
{
	return get_task_map(current_task());
}

static uint64_t shm_map_round(uint64_t size)
{
	uint64_t mask = vm_map_page_mask(shm_current_map());
	return (size + mask) & ~mask;
}

/* ---- 每进程附着表（代替 p->vm_shm），调用者持锁 ---- */
static struct shm_proc *shm_proc_find(proc_t p)
{
	struct shm_proc *sp;
	for (sp = G->procs; sp != NULL; sp = sp->next) {
		if (sp->p == p) {
			return sp;
		}
	}
	return NULL;
}

static struct shm_proc *shm_proc_alloc(proc_t p, int nsegs)
{
	struct shm_proc *sp = kalloc_data(sizeof(*sp) + (size_t)(nsegs + 1) * sizeof(struct shmmap_state), Z_WAITOK | Z_ZERO);
	if (sp == NULL) {
		return NULL;
	}
	sp->p = p;
	sp->nsegs = nsegs;
	sp->next = G->procs;
	G->procs = sp;
	__atomic_store_n(&G->nprocs, G->nprocs + 1, __ATOMIC_RELEASE);
	return sp;
}

static void shm_proc_free(struct shm_proc *sp)
{
	struct shm_proc **pp;
	for (pp = &G->procs; *pp != sp; pp = &(*pp)->next) {
	}
	*pp = sp->next;
	__atomic_store_n(&G->nprocs, G->nprocs - 1, __ATOMIC_RELEASE);
	kfree_data(sp, sizeof(*sp) + (size_t)(sp->nsegs + 1) * sizeof(struct shmmap_state));
}

/* ---- 段 ---- */
static int shminit(void)
{
	int i;
	if (G->inited) {
		return 0;
	}
	if (G->info.shmmni <= 0 || G->info.shmmni > INT32_MAX / (int64_t)sizeof(struct shmid_kernel)) {
		return ENOMEM;
	}
	G->segs = kalloc_data((size_t)G->info.shmmni * sizeof(struct shmid_kernel), Z_WAITOK | Z_ZERO);
	if (G->segs == NULL) {
		return ENOMEM;
	}
	for (i = 0; i < G->info.shmmni; i++) {
		G->segs[i].u.shm_perm.mode = SHMSEG_FREE;
		G->segs[i].u.shm_perm._seq = 0;
	}
	G->last_free = 0;
	G->nused = 0;
	G->committed = 0;
	G->inited = 1;
	return 0;
}

static int shm_find_segment_by_key(key_t key)
{
	int i;
	for (i = 0; i < G->info.shmmni; i++) {
		if ((G->segs[i].u.shm_perm.mode & SHMSEG_ALLOCATED) && G->segs[i].u.shm_perm._key == key) {
			return i;
		}
	}
	return -1;
}

static struct shmid_kernel *shm_find_segment_by_shmid(int shmid)
{
	int segnum = IPCID_TO_IX(shmid);
	struct shmid_kernel *shmseg;
	if (segnum < 0 || segnum >= G->info.shmmni) {
		return NULL;
	}
	shmseg = &G->segs[segnum];
	if ((shmseg->u.shm_perm.mode & (SHMSEG_ALLOCATED | SHMSEG_REMOVED)) != SHMSEG_ALLOCATED ||
	    shmseg->u.shm_perm._seq != IPCID_TO_SEQ(shmid)) {
		return NULL;
	}
	return shmseg;
}

static void shm_free_handles(struct shmid_kernel *shmseg)
{
	struct shm_handle *h, *next;
	for (h = shmseg->handle; h != NULL; h = next) {
		next = h->shm_handle_next;
		ipc_port_release_send(h->shm_object);
		kfree_data(h, sizeof(*h));
	}
	shmseg->handle = NULL;
}

static void shm_deallocate_segment(struct shmid_kernel *shmseg)
{
	shm_free_handles(shmseg);
	G->committed -= (int)btoc(shmseg->u.shm_segsz);
	G->nused--;
	shmseg->u.shm_perm.mode = SHMSEG_FREE;
}

static int shm_delete_mapping(struct shmmap_state *shmmap_s, int deallocate)
{
	int segnum = IPCID_TO_IX(shmmap_s->shmid);
	struct shmid_kernel *shmseg = &G->segs[segnum];

	if (deallocate) {
		vm_map_t map = shm_current_map();
		if (mach_vm_deallocate(map, shmmap_s->va, shm_map_round(shmseg->u.shm_segsz)) != KERN_SUCCESS) {
			return EINVAL;
		}
	}
	shmmap_s->shmid = SHMID_UNALLOCATED;
	shmseg->u.shm_dtime = sysv_time();
	if ((--shmseg->u.shm_nattch <= 0) && (shmseg->u.shm_perm.mode & SHMSEG_REMOVED)) {
		shm_deallocate_segment(shmseg);
		G->last_free = segnum;
	}
	return 0;
}

/* ---- 系统调用 ---- */
struct shmat_args {
	int shmid;
	char shmid_pad[4];
	user_addr_t shmaddr;
	int shmflg;
	char shmflg_pad[4];
};
struct shmctl_args {
	int shmid;
	char shmid_pad[4];
	int cmd;
	char cmd_pad[4];
	user_addr_t buf;
};
struct shmdt_args {
	user_addr_t shmaddr;
};
struct shmget_args {
	key_t key;
	char key_pad[4];
	user_size_t size;
	int shmflg;
	char shmflg_pad[4];
};
struct shmsys_args {
	uint32_t which;
	char which_pad[4];
	int a2;
	char a2_pad[4];
	int a3;
	char a3_pad[4];
	int a4;
	char a4_pad[4];
};

int refract_shmdt(proc_t p, struct shmdt_args *uap, int32_t *retval)
{
	struct shm_proc *sp;
	struct shmmap_state *shmmap_s;
	int error;

	SHM_LOCK();
	if ((error = shminit())) {
		goto out;
	}
	sp = shm_proc_find(p);
	if (sp == NULL) {
		error = EINVAL;
		goto out;
	}
	for (shmmap_s = sp->map; shmmap_s->shmid != SHMID_SENTINEL; shmmap_s++) {
		if (SHMID_IS_VALID(shmmap_s->shmid) && shmmap_s->va == uap->shmaddr) {
			break;
		}
	}
	if (!SHMID_IS_VALID(shmmap_s->shmid)) {
		error = EINVAL;
		goto out;
	}
	error = shm_delete_mapping(shmmap_s, 1);
	if (error == 0) {
		*retval = 0;
	}
out:
	SHM_UNLOCK();
	return error;
}

/* 返回值是 user_addr_t：sysent 262 的 sy_return_type 要设为 _SYSCALL_RET_ADDR_T（4） */
int refract_shmat(proc_t p, struct shmat_args *uap, int32_t *retval)
{
	struct shm_proc *sp;
	struct shmid_kernel *shmseg;
	struct shmmap_state *shmmap_s;
	struct shm_handle *h;
	vm_map_t map;
	uint64_t attach_va, shmlba, map_size, mapped_size = 0;
	int prot, vm_flags, error, reserved = 0;
	kern_return_t rv;

	SHM_LOCK();
	if ((error = shminit())) {
		goto out;
	}
	sp = shm_proc_find(p);
	if (sp == NULL) {
		int nsegs = (int)G->info.shmseg;
		if (nsegs <= 0) {
			error = EMFILE;
			goto out;
		}
		sp = shm_proc_alloc(p, nsegs);
		if (sp == NULL) {
			error = ENOMEM;
			goto out;
		}
		for (int i = 0; i < nsegs; i++) {
			sp->map[i].shmid = SHMID_UNALLOCATED;
		}
		sp->map[nsegs].shmid = SHMID_SENTINEL;
	}

	shmseg = shm_find_segment_by_shmid(uap->shmid);
	if (shmseg == NULL) {
		error = EINVAL;
		goto out;
	}
	error = refract_ipcperm(kauth_cred_get(), &shmseg->u.shm_perm,
	    (uap->shmflg & SHM_RDONLY) ? IPC_R : IPC_R | IPC_W);
	if (error) {
		goto out;
	}

	for (shmmap_s = sp->map; SHMID_IS_VALID(shmmap_s->shmid); shmmap_s++) {
	}
	if (shmmap_s->shmid != SHMID_UNALLOCATED) {
		error = EMFILE;
		goto out;
	}

	map = shm_current_map();
	map_size = shm_map_round(shmseg->u.shm_segsz);
	prot = VM_PROT_READ;
	if ((uap->shmflg & SHM_RDONLY) == 0) {
		prot |= VM_PROT_WRITE;
	}
	attach_va = uap->shmaddr;
	shmlba = (uint64_t)(int64_t)vm_map_page_size(map);   /* XXX instead of SHMLBA（同 xnu） */
	if (uap->shmflg & SHM_RND) {
		attach_va &= ~(shmlba - 1);
	} else if ((attach_va & (shmlba - 1)) != 0) {
		error = EINVAL;
		goto out;
	}
	vm_flags = uap->shmaddr ? VM_FLAGS_FIXED : VM_FLAGS_ANYWHERE;

	/* 先占位…… */
	rv = mach_vm_map_external(map, &attach_va, map_size, 0, vm_flags, NULL, 0, 0,
	    VM_PROT_NONE | ((uint64_t)VM_PROT_NONE << 32), VM_INHERIT_NONE);
	if (rv != KERN_SUCCESS) {
		goto fail;
	}
	reserved = 1;
	shmmap_s->va = attach_va;

	/* ……再把各块命名内存覆盖上去 */
	for (h = shmseg->handle; h != NULL; h = h->shm_handle_next) {
		uint64_t chunk_size = h->shm_handle_size;
		if (chunk_size > map_size - mapped_size) {
			chunk_size = map_size - mapped_size;    /* 页大小不一致时末块部分映射 */
		}
		rv = mach_vm_map_external(map, &attach_va, chunk_size, 0, VM_FLAGS_FIXED | VM_FLAGS_OVERWRITE,
		    h->shm_object, 0, 0, (uint64_t)prot | ((uint64_t)prot << 32), VM_INHERIT_SHARE);
		if (rv != KERN_SUCCESS) {
			goto fail;
		}
		mapped_size += chunk_size;
		attach_va += chunk_size;
	}

	shmmap_s->shmid = uap->shmid;
	shmseg->u.shm_lpid = proc_pid(p);
	shmseg->u.shm_atime = sysv_time();
	shmseg->u.shm_nattch++;
	retval[0] = (int32_t)shmmap_s->va;                  /* 64 位返回值：uu_rval[0..1] */
	retval[1] = (int32_t)(shmmap_s->va >> 32);
	error = 0;
	goto out;
fail:
	if (reserved) {
		(void)mach_vm_deallocate(map, shmmap_s->va, map_size);
	}
	if (rv == KERN_INVALID_ADDRESS || rv == KERN_NO_SPACE) {
		error = ENOMEM;
	} else if (rv == KERN_PROTECTION_FAILURE) {
		error = EACCES;
	} else {
		error = EINVAL;
	}
out:
	SHM_UNLOCK();
	return error;
}

int refract_shmctl(proc_t p __attribute__((unused)), struct shmctl_args *uap, int32_t *retval)
{
	kauth_cred_t cred = kauth_cred_get();
	struct shmid_kernel *shmseg;
	int error;

	SHM_LOCK();
	if ((error = shminit())) {
		goto out;
	}
	shmseg = shm_find_segment_by_shmid(uap->shmid);
	if (shmseg == NULL) {
		error = EINVAL;
		goto out;
	}
	if (uap->cmd == IPC_STAT) {
		error = refract_ipcperm(cred, &shmseg->u.shm_perm, IPC_R);
		if (error) {
			goto out;
		}
		struct user_shmid_ds ds;
		memcpy(&ds, &shmseg->u, sizeof(ds));
		ds.shm_internal = 0;                            /* 不把内核指针带给用户（同 xnu） */
		error = copyout(&ds, uap->buf, sizeof(ds));
		if (error) {
			goto out;
		}
	} else if (uap->cmd == IPC_SET) {
		struct user_shmid_ds ds;
		error = refract_ipcperm(cred, &shmseg->u.shm_perm, IPC_M);
		if (error) {
			goto out;
		}
		error = copyin(uap->buf, &ds, sizeof(ds));
		if (error) {
			goto out;
		}
		shmseg->u.shm_perm.uid = ds.shm_perm.uid;
		shmseg->u.shm_perm.gid = ds.shm_perm.gid;
		shmseg->u.shm_perm.mode = (shmseg->u.shm_perm.mode & ~ACCESSPERMS) | (ds.shm_perm.mode & ACCESSPERMS);
		shmseg->u.shm_ctime = sysv_time();
	} else if (uap->cmd == IPC_RMID) {
		error = refract_ipcperm(cred, &shmseg->u.shm_perm, IPC_M);
		if (error) {
			goto out;
		}
		shmseg->u.shm_perm._key = IPC_PRIVATE;
		shmseg->u.shm_perm.mode |= SHMSEG_REMOVED;
		if (shmseg->u.shm_nattch <= 0) {
			shm_deallocate_segment(shmseg);
			G->last_free = IPCID_TO_IX(uap->shmid);
		}
	} else {
		error = EINVAL;
		goto out;
	}
	*retval = 0;
	error = 0;
out:
	SHM_UNLOCK();
	return error;
}

static int shmget_existing(struct shmget_args *uap, int mode, int segnum, int32_t *retval)
{
	struct shmid_kernel *shmseg = &G->segs[segnum];
	int error;

	if (shmseg->u.shm_perm.mode & SHMSEG_REMOVED) {
		/* 正在建的段：等它建完再重查（msleep 让出子系统锁） */
		shmseg->u.shm_perm.mode |= SHMSEG_WANTED;
		error = msleep(shmseg, G->mtx, PLOCK | PCATCH, "shmget", NULL);
		if (error) {
			return error;
		}
		return EAGAIN;
	}
	if ((shmseg->u.shm_perm.mode & mode) != mode) {
		return EACCES;
	}
	if (uap->size && uap->size > shmseg->u.shm_segsz) {
		return EINVAL;
	}
	if ((uap->shmflg & (IPC_CREAT | IPC_EXCL)) == (IPC_CREAT | IPC_EXCL)) {
		return EEXIST;
	}
	*retval = IXSEQ_TO_IPCID(segnum, shmseg->u.shm_perm);
	return 0;
}

static int shmget_allocate_segment(proc_t p, struct shmget_args *uap, int mode, int32_t *retval)
{
	kauth_cred_t cred = kauth_cred_get();
	struct shmid_kernel *shmseg;
	struct shm_handle **next_p;
	uint64_t total_size, alloc_size, size = 0;
	kern_return_t kret = KERN_SUCCESS;
	int i, segnum;

	if (uap->size == 0 || uap->size < (user_size_t)G->info.shmmin || uap->size > (user_size_t)G->info.shmmax) {
		return EINVAL;
	}
	if (G->nused >= G->info.shmmni) {
		return ENOSPC;
	}
	if (uap->size > ~0UL - PAGE_MASK) {
		return EINVAL;
	}
	total_size = (uap->size + PAGE_MASK) & ~PAGE_MASK;
	if ((int64_t)(G->committed + btoc(total_size)) > G->info.shmall) {
		return ENOMEM;
	}
	if (G->last_free < 0) {
		for (i = 0; i < G->info.shmmni; i++) {
			if (G->segs[i].u.shm_perm.mode & SHMSEG_FREE) {
				break;
			}
		}
		if (i == G->info.shmmni) {
			return ENOSPC;                          /* xnu 这里 panic（计数不一致） */
		}
		segnum = i;
	} else {
		segnum = G->last_free;
		G->last_free = -1;
	}
	shmseg = &G->segs[segnum];

	shmseg->u.shm_perm.mode = SHMSEG_ALLOCATED | SHMSEG_REMOVED;
	shmseg->u.shm_perm._key = uap->key;
	shmseg->u.shm_perm._seq = (shmseg->u.shm_perm._seq + 1) & 0x7fff;

	next_p = &shmseg->handle;
	shmseg->handle = NULL;
	for (alloc_size = 0; alloc_size < total_size; alloc_size += size) {
		ipc_port_t mem_object = NULL;
		struct shm_handle *h;
		size = total_size - alloc_size;
		if (size > ANON_MAX_SIZE) {
			size = ANON_MAX_SIZE;
		}
		kret = mach_make_memory_entry_64(NULL, &size, 0, MAP_MEM_NAMED_CREATE | VM_PROT_DEFAULT, &mem_object, NULL);
		if (kret != KERN_SUCCESS) {
			goto fail;
		}
		h = kalloc_data(sizeof(*h), Z_WAITOK | Z_ZERO);
		if (h == NULL) {
			ipc_port_release_send(mem_object);
			kret = KERN_NO_SPACE;
			goto fail;
		}
		h->shm_object = mem_object;
		h->shm_handle_size = size;
		*next_p = h;
		next_p = &h->shm_handle_next;
	}

	shmseg->u.shm_perm.cuid = shmseg->u.shm_perm.uid = kauth_cred_getuid(cred);
	shmseg->u.shm_perm.cgid = shmseg->u.shm_perm.gid = kauth_cred_getgid(cred);
	shmseg->u.shm_perm.mode = (shmseg->u.shm_perm.mode & SHMSEG_WANTED) | (mode & ACCESSPERMS) | SHMSEG_ALLOCATED;
	shmseg->u.shm_segsz = uap->size;
	shmseg->u.shm_cpid = proc_pid(p);
	shmseg->u.shm_lpid = 0;
	shmseg->u.shm_nattch = 0;
	shmseg->u.shm_atime = shmseg->u.shm_dtime = 0;
	shmseg->u.shm_ctime = sysv_time();
	shmseg->u.shm_internal = 0;
	G->committed += (int)btoc(total_size);
	G->nused++;
	if (shmseg->u.shm_perm.mode & SHMSEG_WANTED) {
		shmseg->u.shm_perm.mode &= ~SHMSEG_WANTED;
		wakeup(shmseg);
	}
	*retval = IXSEQ_TO_IPCID(segnum, shmseg->u.shm_perm);
	return 0;
fail:
	shm_free_handles(shmseg);
	if (shmseg->u.shm_perm.mode & SHMSEG_WANTED) {
		wakeup(shmseg);
	}
	shmseg->u.shm_perm.mode = SHMSEG_FREE;
	G->last_free = segnum;
	if (kret == KERN_INVALID_ADDRESS || kret == KERN_NO_SPACE) {
		return ENOMEM;
	}
	if (kret == KERN_PROTECTION_FAILURE) {
		return EACCES;
	}
	return EINVAL;
}

int refract_shmget(proc_t p, struct shmget_args *uap, int32_t *retval)
{
	int segnum, mode, error;

	SHM_LOCK();
	if ((error = shminit())) {
		goto out;
	}
	mode = uap->shmflg & ACCESSPERMS;
	if (uap->key != IPC_PRIVATE) {
again:
		segnum = shm_find_segment_by_key(uap->key);
		if (segnum >= 0) {
			error = shmget_existing(uap, mode, segnum, retval);
			if (error == EAGAIN) {
				goto again;
			}
			goto out;
		}
		if ((uap->shmflg & IPC_CREAT) == 0) {
			error = ENOENT;
			goto out;
		}
	}
	error = shmget_allocate_segment(p, uap, mode, retval);
out:
	SHM_UNLOCK();
	return error;
}

/* shmsys(which, a2, a3, a4)：0 shmat、1 oshmctl(EINVAL)、2 shmdt、3 shmget、4 shmctl；参数从 a2 槽起 */
int refract_shmsys(proc_t p, struct shmsys_args *uap, int32_t *retval)
{
	void *args = &uap->a2;
	if (uap->which == 0) {
		return refract_shmat(p, args, retval);
	}
	if (uap->which == 2) {
		return refract_shmdt(p, args, retval);
	}
	if (uap->which == 3) {
		return refract_shmget(p, args, retval);
	}
	if (uap->which == 4) {
		return refract_shmctl(p, args, retval);
	}
	return EINVAL;
}

/* ---- 进程生命周期 ---- */

/* forkproc（procnew 挂钩点，fdt_fork 之前；xnu 在 fdt_fork 成功之后调 shmfork，失败时 forkproc_free 里撤销，
 * 这里提前做、失败由 refract_shm_forkfree 撤销，净效果相同）：子进程继承父进程的附着表，各段 nattch++。 */

void refract_shm_fork(proc_t parent, proc_t child)
{
	struct shm_proc *src, *dst;
	struct shmmap_state *s;

	if (parent == NULL || __atomic_load_n(&G->nprocs, __ATOMIC_ACQUIRE) == 0) {
		return;
	}
	SHM_LOCK();
	src = shm_proc_find(parent);
	if (src != NULL && shminit() == 0) {
		dst = shm_proc_alloc(child, src->nsegs);
		if (dst != NULL) {                              /* XXX may fail to attach shm to child（同 xnu） */
			memcpy(dst->map, src->map, (size_t)(src->nsegs + 1) * sizeof(struct shmmap_state));
			for (s = dst->map; s->shmid != SHMID_SENTINEL; s++) {
				if (SHMID_IS_VALID(s->shmid)) {
					G->segs[IPCID_TO_IX(s->shmid)].u.shm_nattch++;
				}
			}
		}
	}
	SHM_UNLOCK();
}

static void shmcleanup(proc_t p, int deallocate)
{
	struct shm_proc *sp;
	struct shmmap_state *s;

	if (__atomic_load_n(&G->nprocs, __ATOMIC_ACQUIRE) == 0) {
		return;
	}
	SHM_LOCK();
	sp = shm_proc_find(p);
	if (sp != NULL) {
		for (s = sp->map; s->shmid != SHMID_SENTINEL; s++) {
			if (SHMID_IS_VALID(s->shmid)) {
				shm_delete_mapping(s, deallocate);
			}
		}
		shm_proc_free(sp);
	}
	SHM_UNLOCK();
}

/* proc_exit（pth_proc_hashdelete 之前）：shmexit，解除映射并减附着计数 */
void refract_shm_exit(proc_t p)
{
	shmcleanup(p, current_proc() == p);
}

/* exec_mach_imgact（_aio_exec 之后）：shmexec，旧地址空间已换掉，只做记账 */
void refract_shm_exec(proc_t p)
{
	shmcleanup(p, 0);
}

/* forkproc_free：撤销 refract_shm_fork（同 xnu forkproc_free 里的 shmexec） */
void refract_shm_forkfree(proc_t p)
{
	shmcleanup(p, 0);
}

/* ---- sysctl：kern.sysv.{shmmax,shmmin,shmmni,shmseg,shmall}、kern.sysv.ipcs.shm（节点由 sysv_ipc.c 建） ---- */
static int shm_sysctl_info(struct sysctl_oid *oidp, void *arg1, int arg2, struct sysctl_req *req)
{
	int64_t *val = arg1, saved, nv;
	int error;
	(void)oidp;
	(void)arg2;

	error = SYSCTL_OUT(req, val, sizeof(int64_t));
	if (error || req->newptr == 0) {
		return error;
	}
	SHM_LOCK();
	if (G->inited && val == &G->info.shmmni) {      /* shmmni 初始化后不可改 */
		error = EPERM;
		goto out;
	}
	saved = *val;
	if ((error = SYSCTL_IN(req, val, sizeof(int64_t))) != 0) {
		goto out;
	}
	nv = *val;
	if (val == &G->info.shmmax) {
		if ((nv & (int64_t)PAGE_MASK) || nv < 0) {     /* 按页（16K）对齐 */
			error = EINVAL;
		}
	} else if (val == &G->info.shmmin) {
		if (nv < 0) {
			error = EINVAL;
		}
	} else if (nv > INT32_MAX || nv < 0) {          /* shmseg / shmmni / shmall */
		error = EINVAL;
	}
	if (error) {
		*val = saved;
	}
out:
	SHM_UNLOCK();
	return error;
}

static int shm_sysctl_ipcs(struct sysctl_oid *oidp, void *arg1, int arg2, struct sysctl_req *req)
{
	struct user_IPCS_command ipcs;
	struct user_shmid_ds ds;
	int error, cursor;
	(void)oidp;
	(void)arg1;
	(void)arg2;

	bzero(&ipcs, sizeof(ipcs));
	SHM_LOCK();
	if ((error = shminit())) {
		goto out;
	}
	if ((error = SYSCTL_IN(req, &ipcs, sizeof(ipcs))) != 0) {
		goto out;
	}
	if (ipcs.ipcs_magic != IPCS_MAGIC) {
		error = EINVAL;
		goto out;
	}
	if (ipcs.ipcs_op == IPCS_SHM_CONF) {
		if (ipcs.ipcs_datalen != sizeof(struct shminfo)) {
			error = ipcs.ipcs_cursor != 0 ? ENOMEM : ERANGE;
			goto out;
		}
		error = copyout(&G->info, ipcs.ipcs_data, sizeof(struct shminfo));
	} else if (ipcs.ipcs_op == IPCS_SHM_ITER) {
		cursor = ipcs.ipcs_cursor;
		if (cursor < 0 || cursor >= G->info.shmmni) {
			error = ERANGE;
			goto out;
		}
		if (ipcs.ipcs_datalen != (int)sizeof(ds)) {
			error = EINVAL;
			goto out;
		}
		for (; cursor < G->info.shmmni; cursor++) {
			if (G->segs[cursor].u.shm_perm.mode & SHMSEG_ALLOCATED) {
				break;
			}
		}
		if (cursor == G->info.shmmni) {
			error = ENOENT;
			goto out;
		}
		memcpy(&ds, &G->segs[cursor].u, sizeof(ds));
		ds.shm_internal = 0;
		error = copyout(&ds, ipcs.ipcs_data, sizeof(ds));
		if (!error) {
			ipcs.ipcs_cursor = cursor + 1;
			error = SYSCTL_OUT(req, &ipcs, sizeof(ipcs));
		}
	} else {
		error = EINVAL;
	}
out:
	SHM_UNLOCK();
	return error;
}

/* 启动：由 sysv_ipc.c 的 refract_sysv_startup 在建好 kern.sysv / kern.sysv.ipcs 之后调用。
 * 分配全部状态、建子系统锁、填默认参数（同 xnu），挂 sysctl。 */
void refract_shm_startup(void)
{
	const uint32_t quad = CTLTYPE_QUAD | CTLFLAG_RW | CTLFLAG_LOCKED;
	struct sysctl_oid_list *sysv = refract_sysv_children();
	struct shm_state *g;

	if (G != NULL) {
		return;
	}
	g = kalloc_data(sizeof(*g), Z_WAITOK | Z_ZERO | Z_NOFAIL);
	g->mtx = lck_mtx_alloc_init(lck_grp_alloc_init("sysv_shm_subsys_lock", NULL), NULL);
	g->info.shmmax = DEFAULT_SHMMAX;
	g->info.shmmin = DEFAULT_SHMMIN;
	g->info.shmmni = DEFAULT_SHMMNI;
	g->info.shmseg = DEFAULT_SHMSEG;
	g->info.shmall = DEFAULT_SHMALL;
	g->last_free = -1;
	G = g;

	refract_sysv_add_oid(&g->oids[OID_SHMMAX], sysv, "shmmax", quad, &g->info.shmmax, shm_sysctl_info, "Q", "shmmax");
	refract_sysv_add_oid(&g->oids[OID_SHMMIN], sysv, "shmmin", quad, &g->info.shmmin, shm_sysctl_info, "Q", "shmmin");
	refract_sysv_add_oid(&g->oids[OID_SHMMNI], sysv, "shmmni", quad, &g->info.shmmni, shm_sysctl_info, "Q", "shmmni");
	refract_sysv_add_oid(&g->oids[OID_SHMSEG], sysv, "shmseg", quad, &g->info.shmseg, shm_sysctl_info, "Q", "shmseg");
	refract_sysv_add_oid(&g->oids[OID_SHMALL], sysv, "shmall", quad, &g->info.shmall, shm_sysctl_info, "Q", "shmall");
	refract_sysv_add_oid(&g->oids[OID_IPCS_SHM], refract_sysv_ipcs_children(), "shm",
	    CTLFLAG_RW | CTLFLAG_ANYBODY | CTLFLAG_LOCKED, NULL, shm_sysctl_ipcs, "S,IPCS_shm_command",
	    "ipcs shm command interface");
}
