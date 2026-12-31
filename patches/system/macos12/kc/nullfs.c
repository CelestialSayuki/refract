/* nullfs（NULLFS）编回 iOS 内核：照 xnu-8020 bsd/miscfs/nullfs 移植（APSL 2.0），见 nullfs.py。
 *
 * 只读地把一个目录镜像到挂载点的 d/<原名> 下：挂载点根和 d 是虚拟目录（special），d 里只有原目录一项。
 *
 * 和原版的差别：
 * - 没有编译期的指针表（没地方登记滑动），vfsops、操作表在第一次 vfs_fsadd 时现填；
 * - VNOP_* 多数没有独立函数，按操作表直接分发（内核自带的 bindfs 也是这样编的）；
 * - NULLM_UNVEIL 不支持，回 ENOTSUP：只有 M 系列 Mac 装 iOS App 时才用；
 * - 找被镜像目录的上级：v_parent 没有时原版按编号取，这里按路径取；
 * - 挂载失败时先回收根节点再释放挂载数据（原版顺序反了，回收时会用到已释放的内存）。 */
#include <stddef.h>
#include <stdint.h>

typedef struct vnode *vnode_t;
typedef struct mount *mount_t;
typedef struct uio *uio_t;
typedef void *vfs_context_t;
typedef int (*vop_t)(void *);
struct lock;

/* ---- 常量，值取自 macOS SDK 的 Kernel.framework ---- */
enum { EPERM = 1, ENOENT = 2, EIO = 5, EBUSY = 16, EINVAL = 22, EROFS = 30, ERANGE = 34, EMSGSIZE = 40, ENOTSUP = 45,
       ENOATTR = 93, EOPNOTSUPP = 102, EJUSTRETURN = -2 };
enum { VREG = 1, VDIR = 2, VT_NULL = 9, FT_NULLFS = 22 };
enum { DELETE = 2, RENAME = 3, CREATE = 1 };
enum { DT_DIR = 4, NAME_MAX = 255, MAXPATHLEN = 1024, BLKDEV_IOSIZE = 2048, UF_HIDDEN = 0x8000, S_IFDIR = 0040000 };
enum { M_TEMP = 80, Z_WAITOK = 0, Z_ZERO = 4, Z_NOFAIL = 0x8000 };
enum { FORCECLOSE = 2, VNFS_ADDFSREF = 4, VNODE_READDIR_EXTENDED = 1, VNODE_READDIR_REQSEEKOFF = 2 };
enum { MNT_RDONLY = 0x1, MNT_NOEXEC = 0x4, MNT_NOSUID = 0x8, MNT_QUARANTINE = 0x400, MNT_LOCAL = 0x1000,
       MNT_ROOTFS = 0x4000, MNT_FORCE = 0x80000, MNT_DONTBROWSE = 0x100000, MNT_IGNORE_OWNERSHIP = 0x200000,
       MNT_MULTILABEL = 0x4000000 };
enum { VFS_TBLTHREADSAFE = 1, VFS_TBLFSNODELOCK = 2, VFS_TBL64BITREADY = 0x20 };
enum { UPL_IOSYNC = 1, UPL_NOCOMMIT = 2, UPL_COMMIT_FREE_ON_EMPTY = 1, UPL_ABORT_ERROR = 4, UPL_ABORT_FREE_ON_EMPTY = 8,
       IO_SYNC = 4, UIO_SYSSPACE = 2, UIO_READ = 0 };
enum { ATTR_VOL_NAME = 0x2000, ATTR_VOL_CAPABILITIES = 0x20000, ATTR_VOL_ATTRIBUTES = 0x40000000 };
enum { FORMAT = 0, INTERFACES = 1, CAP_PERSISTENTOBJECTIDS = 0x1, CAP_CASE_SENSITIVE = 0x100, CAP_FAST_STATFS = 0x400,
       CAP_HIDDEN_FILES = 0x2000, CAP_PATH_FROM_ID = 0x4000, CAP_INT_UNSUPPORTED = 0x3fb };

/* ---- KPI 结构 ---- */
struct timespec { int64_t tv_sec, tv_nsec; };
typedef struct { int32_t val[2]; } fsid_t;
typedef struct { uint32_t capabilities[4], valid[4]; } vol_capabilities_t;
typedef struct { uint32_t validattr[5], nativeattr[5]; } vol_attributes_t;    /* common, vol, dir, file, fork */

#pragma pack(4)
struct vfs_attr {
	uint64_t f_supported, f_active, f_counts[4];
	uint32_t f_bsize;
	size_t f_iosize;
	uint64_t f_blocks, f_bfree, f_bavail, f_bused, f_files, f_ffree;
	fsid_t f_fsid;
	uint32_t f_owner;
	vol_capabilities_t f_capabilities;
	vol_attributes_t f_attributes;
	struct timespec f_create_time, f_modify_time, f_access_time, f_backup_time;
	uint32_t f_fssubtype;
	char *f_vol_name;
	uint8_t f_rest[36];
};
struct vfsstatfs {
	uint32_t f_bsize;
	size_t f_iosize;
	uint64_t f_blocks, f_bfree, f_bavail, f_bused, f_files, f_ffree;
	fsid_t f_fsid;
	uint32_t f_owner;
	uint64_t f_flags;
	char f_fstypename[16], f_mntonname[MAXPATHLEN], f_mntfromname[MAXPATHLEN];
	uint32_t f_fssubtype;
	void *f_reserved[2];
};
#pragma pack()

struct vnode_attr {
	uint64_t va_supported, va_active;
	int va_vaflags, va_rdev;
	uint64_t va_nlink, va_total_size, va_total_alloc, va_data_size, va_data_alloc;
	uint32_t va_iosize, va_uid, va_gid;
	uint16_t va_mode;
	uint32_t va_flags;
	void *va_acl;
	struct timespec va_create_time, va_access_time, va_modify_time, va_change_time, va_backup_time;
	uint64_t va_fileid, va_linkid, va_parentid;
	uint32_t va_fsid;
	uint64_t va_filerev;
	uint32_t va_gen, va_encoding, va_type;
	void *va_name;
	uint8_t va_uuids[32];
	uint64_t va_nchildren, va_dirlinkcount;
	void *va_base_acl;
	struct timespec va_addedtime;
	uint32_t va_misc[7];
	uint8_t va_finderinfo[32];
	uint64_t va_rsrc_length, va_rsrc_alloc;
	fsid_t va_fsid64;
	uint64_t va_rest[16];
};
struct vnode_fsparam {
	mount_t vnfs_mp;
	uint32_t vnfs_vtype;
	const char *vnfs_str;
	vnode_t vnfs_dvp;
	void *vnfs_fsnode;
	vop_t *vnfs_vops;
	int vnfs_markroot, vnfs_marksystem, vnfs_rdev;
	int64_t vnfs_filesize;
	struct componentname *vnfs_cnp;
	uint32_t vnfs_flags;
};
struct componentname {
	uint32_t cn_nameiop, cn_flags;
	void *cn_reserved[2];
	char *cn_pnbuf;
	int cn_pnlen;
	char *cn_nameptr;
	int cn_namelen;
	uint32_t cn_hash, cn_consume;
};
struct vnodeop_desc { int vdesc_offset; };
struct vnodeopv_entry_desc { struct vnodeop_desc *opve_op; vop_t opve_impl; };
struct vnodeopv_desc { vop_t **opv_desc_vector_p; struct vnodeopv_entry_desc *opv_desc_ops; };
struct vfsops {
	int (*vfs_mount)(mount_t, vnode_t, uint64_t, vfs_context_t);
	int (*vfs_start)(mount_t, int, vfs_context_t);
	int (*vfs_unmount)(mount_t, int, vfs_context_t);
	int (*vfs_root)(mount_t, vnode_t *, vfs_context_t);
	void *vfs_quotactl;
	int (*vfs_getattr)(mount_t, struct vfs_attr *, vfs_context_t);
	int (*vfs_sync)(mount_t, int, vfs_context_t);
	void *vfs_vget, *vfs_fhtovp, *vfs_vptofh;
	int (*vfs_init)(void *);
	void *vfs_rest[9];
};
struct vfs_fsentry {
	struct vfsops *vfe_vfsops;
	int vfe_vopcnt;
	struct vnodeopv_desc **vfe_opvdescs;
	int vfe_fstypenum;
	char vfe_fsname[15];
	uint32_t vfe_flags;
	void *vfe_reserv[2];
};
struct dirent {
	uint32_t d_ino;
	uint16_t d_reclen;
	uint8_t d_type, d_namlen;
	char d_name[NAME_MAX + 1];
};

struct vnop_lookup_args { void *a_desc; vnode_t a_dvp, *a_vpp; struct componentname *a_cnp; vfs_context_t a_context; };
struct vnop_getattr_args { void *a_desc; vnode_t a_vp; struct vnode_attr *a_vap; vfs_context_t a_context; };
struct vnop_open_args { void *a_desc; vnode_t a_vp; int a_mode; vfs_context_t a_context; };
struct vnop_close_args { void *a_desc; vnode_t a_vp; int a_fflag; vfs_context_t a_context; };
struct vnop_readdir_args { void *a_desc; vnode_t a_vp; uio_t a_uio; int a_flags, *a_eofflag, *a_numdirent; vfs_context_t a_context; };
struct vnop_readlink_args { void *a_desc; vnode_t a_vp; uio_t a_uio; vfs_context_t a_context; };
struct vnop_mmap_args { void *a_desc; vnode_t a_vp; int a_fflags; vfs_context_t a_context; };
struct vnop_mnomap_args { void *a_desc; vnode_t a_vp; vfs_context_t a_context; };
struct vnop_reclaim_args { void *a_desc; vnode_t a_vp; vfs_context_t a_context; };
struct vnop_getxattr_args { void *a_desc; vnode_t a_vp; const char *a_name; uio_t a_uio; size_t *a_size; int a_options; vfs_context_t a_context; };
struct vnop_listxattr_args { void *a_desc; vnode_t a_vp; uio_t a_uio; size_t *a_size; int a_options; vfs_context_t a_context; };
struct vnop_read_args { void *a_desc; vnode_t a_vp; uio_t a_uio; int a_ioflag; vfs_context_t a_context; };
struct vnop_pagein_args { void *a_desc; vnode_t a_vp; void *a_pl; uint32_t a_pl_offset; int64_t a_f_offset; size_t a_size; int a_flags; vfs_context_t a_context; };

/* ---- 内核函数（都是导出的）---- */
extern struct vnodeop_desc vnop_default_desc, vnop_getattr_desc, vnop_open_desc, vnop_close_desc, vnop_inactive_desc,
    vnop_reclaim_desc, vnop_lookup_desc, vnop_readdir_desc, vnop_readlink_desc, vnop_pathconf_desc, vnop_fsync_desc,
    vnop_mmap_desc, vnop_mnomap_desc, vnop_getxattr_desc, vnop_pagein_desc, vnop_read_desc, vnop_listxattr_desc;
extern int desiredvnodes;
extern int page_mask;
extern void *memset(void *, int, size_t);
extern size_t strlen(const char *);
extern size_t strlcpy(char *, const char *, size_t);
extern int strcmp(const char *, const char *);
extern void *kalloc_data(size_t, int);
extern void kfree_data(void *, size_t);
extern void *hashinit(int, int, unsigned long *);
extern struct lock *lck_mtx_alloc_init(void *, void *);
extern void lck_mtx_free(struct lock *, void *);
extern void *lck_grp_alloc_init(const char *, void *);
extern void lck_mtx_lock(struct lock *), lck_mtx_unlock(struct lock *);
extern int copyin(uint64_t, void *, size_t), copyinstr(uint64_t, void *, size_t, size_t *);
extern int IOCurrentTaskHasEntitlement(const char *);
extern int vfs_context_suser(vfs_context_t);
extern int vfs_getattr(mount_t, struct vfs_attr *, vfs_context_t);
extern uint64_t vfs_flags(mount_t);
extern void vfs_setflags(mount_t, uint64_t);
extern int vfs_isupdate(mount_t);
extern void *vfs_fsprivate(mount_t);
extern void vfs_setfsprivate(mount_t, void *);
extern void vfs_getnewfsid(mount_t), vfs_setlocklocal(mount_t);
extern struct vfsstatfs *vfs_statfs(mount_t);
extern vnode_t vfs_vnodecovered(mount_t);
extern int vnode_lookup(const char *, int, vnode_t *, vfs_context_t);
extern int vnode_get(vnode_t), vnode_put(vnode_t), vnode_ref(vnode_t);
extern void vnode_rele(vnode_t);
extern int vnode_getwithref(vnode_t), vnode_getwithvid(vnode_t, uint32_t);
extern uint32_t vnode_vid(vnode_t);
extern int vnode_recycle(vnode_t), vnode_isinuse(vnode_t, int);
extern int vflush(mount_t, vnode_t, int);
extern mount_t vnode_mount(vnode_t);
extern int vnode_vtype(vnode_t);
extern void *vnode_fsnode(vnode_t);
extern void vnode_clearfsnode(vnode_t), vnode_settag(vnode_t, int);
extern int vnode_removefsref(vnode_t);
extern vnode_t vnode_parent(vnode_t);
extern int vnode_create(uint32_t, uint32_t, void *, vnode_t *);
extern int vnode_getattr(vnode_t, struct vnode_attr *, vfs_context_t);
extern int vnode_isreg(vnode_t), vnode_islnk(vnode_t);
extern const char *vnode_getname_printable(vnode_t);
extern void vnode_putname_printable(const char *);
extern int vn_getpath(vnode_t, char *, int *);
extern void cache_purge(vnode_t);
extern int VNOP_READ(vnode_t, uio_t, int, vfs_context_t);
extern int VNOP_GETXATTR(vnode_t, const char *, uio_t, size_t *, int, vfs_context_t);
extern uio_t uio_create(int, int64_t, int, int);
extern int uio_addiov(uio_t, uint64_t, uint64_t);
extern void uio_free(uio_t);
extern int64_t uio_resid(uio_t), uio_offset(uio_t);
extern void uio_setoffset(uio_t, int64_t);
extern int uiomove(const char *, int, uio_t);
extern int64_t ubc_getsize(vnode_t);
extern int ubc_setsize(vnode_t, int64_t);
extern int ubc_upl_map(void *, uintptr_t *), ubc_upl_unmap(void *);
extern int ubc_upl_commit_range(void *, uint32_t, uint32_t, int), ubc_upl_abort_range(void *, uint32_t, uint32_t, int);
extern __attribute__((noreturn)) void panic(const char *, ...);
extern int refract_vfs_fsadd_orig(struct vfs_fsentry *, void *);         /* nullfs.S */

#define VATTR_va_nlink       (1ull << 1)
#define VATTR_va_rdev        (1ull << 0)
#define VATTR_va_total_size  (1ull << 2)
#define VATTR_va_data_size   (1ull << 4)
#define VATTR_va_data_alloc  (1ull << 5)
#define VATTR_va_iosize      (1ull << 6)
#define VATTR_va_uid         (1ull << 7)
#define VATTR_va_gid         (1ull << 8)
#define VATTR_va_mode        (1ull << 9)
#define VATTR_va_flags       (1ull << 10)
#define VATTR_va_create_time (1ull << 12)
#define VATTR_va_access_time (1ull << 13)
#define VATTR_va_modify_time (1ull << 14)
#define VATTR_va_fileid      (1ull << 17)
#define VATTR_va_linkid      (1ull << 18)
#define VATTR_va_parentid    (1ull << 19)
#define VATTR_va_fsid        (1ull << 20)
#define VATTR_va_filerev     (1ull << 21)
#define VATTR_va_gen         (1ull << 22)
#define VATTR_va_type        (1ull << 24)
#define VATTR_va_fsid64      (1ull << 41)
#define VATTR_ACTIVE(v, a)   ((v)->va_active & VATTR_##a)
#define VATTR_RETURN(v, a, x) do { (v)->a = (x); (v)->va_supported |= VATTR_##a; } while (0)

#define VFSATTR_f_bsize        (1ull << 4)
#define VFSATTR_f_iosize       (1ull << 5)
#define VFSATTR_f_blocks       (1ull << 6)
#define VFSATTR_f_bfree        (1ull << 7)
#define VFSATTR_f_bavail       (1ull << 8)
#define VFSATTR_f_bused        (1ull << 9)
#define VFSATTR_f_files        (1ull << 10)
#define VFSATTR_f_ffree        (1ull << 11)
#define VFSATTR_f_owner        (1ull << 13)
#define VFSATTR_f_capabilities (1ull << 14)
#define VFSATTR_f_attributes   (1ull << 15)
#define VFSATTR_f_create_time  (1ull << 16)
#define VFSATTR_f_modify_time  (1ull << 17)
#define VFSATTR_f_access_time  (1ull << 18)
#define VFSATTR_f_fssubtype    (1ull << 20)
#define VFSATTR_f_vol_name     (1ull << 21)
#define VFSATTR_ACTIVE(v, a)    ((v)->f_active & VFSATTR_##a)
#define VFSATTR_SUPPORTED(v, a) ((v)->f_supported & VFSATTR_##a)
#define VFSATTR_RETURN(v, a, x) do { if (VFSATTR_ACTIVE(v, a)) { (v)->a = (x); (v)->f_supported |= VFSATTR_##a; } } while (0)

/* ---- nullfs.h ---- */
#define NULLFS_ENTITLEMENT "com.apple.private.nullfs_allow"
enum { NULLM_CASEINSENSITIVE = 2, NULLM_UNVEIL = 4 };
enum { NULL_FLAG_HASHED = 1 };
enum { NULL_ROOT_INO = 2, NULL_SECOND_INO = 3, NULL_THIRD_INO = 4 };

struct null_mount {
	vnode_t nullm_rootvp;            /* 挂载点根 */
	vnode_t nullm_secondvp;          /* d */
	vnode_t nullm_lowerrootvp;       /* 被镜像的目录 */
	uint32_t nullm_lowerrootvid;
	struct lock *nullm_lock;         /* 保护 rootvp、secondvp */
	uint64_t nullm_flags;
};
struct null_node {
	struct null_node *next, **prev;
	vnode_t null_lowervp;            /* 持一个 usecount */
	vnode_t null_vnode;
	uint32_t null_lowervid, null_myvid, null_flags;
};

#define MOUNTTONULLMOUNT(mp) ((struct null_mount *)vfs_fsprivate(mp))
#define VTONULL(vp)          ((struct null_node *)vnode_fsnode(vp))
#define NULLVPTOLOWERVP(vp)  (VTONULL(vp)->null_lowervp)
#define NULLVPTOLOWERVID(vp) (VTONULL(vp)->null_lowervid)

static struct vfsops nullfs_vfsops;
static vop_t *nullfs_vnodeop_p;
static struct null_node **null_node_hashtbl;
static unsigned long null_hash_mask;
static void *null_lck_grp;
static struct lock *null_hashmtx;
static int nullfs_registered;

/* VNOP_*：vp->v_op[操作编号](&args)。偏移由 nullfs.py 对着 bindfs 核对 */
#define DISPATCH(vp, desc, args) \
	((*(vop_t **)((char *)(vp) + V_OP))[(desc).vdesc_offset](args))

static void *zalloc_data(size_t size)
{
	return kalloc_data(size, Z_WAITOK | Z_ZERO | Z_NOFAIL);
}

/* 放掉 usecount。原版先用未导出的 vnode_getalways 拿 iocount；下层卷已被强制卸载时拿不到，直接放 */
static void null_rele(vnode_t vp)
{
	int error = vnode_getwithref(vp);
	vnode_rele(vp);
	if (error == 0)
		vnode_put(vp);
}

/* ---- null_subr.c ---- */
static struct null_node **null_nhash(vnode_t vp)
{
	return &null_node_hashtbl[(((uintptr_t)vp >> 9) + (uintptr_t)vnode_mount(vp)) & null_hash_mask];
}

static int nullfs_init(void *vfsp)
{
	(void)vfsp;
	null_lck_grp = lck_grp_alloc_init("com.apple.filesystems.nullfs", 0);
	null_hashmtx = lck_mtx_alloc_init(null_lck_grp, 0);
	null_node_hashtbl = hashinit(desiredvnodes / 10, M_TEMP, &null_hash_mask);
	return 0;
}

/* 找 lowervp 对应的节点，持 null_hashmtx。ENOENT：没有；EIO：下层节点已被回收 */
static int null_find(mount_t mp, vnode_t lowervp, vnode_t *vpp, uint32_t *vid)
{
	for (struct null_node *a = *null_nhash(lowervp); a; a = a->next) {
		if (a->null_lowervp != lowervp || vnode_mount(a->null_vnode) != mp)
			continue;
		if (a->null_lowervid != vnode_vid(lowervp))
			return EIO;
		*vpp = a->null_vnode;
		*vid = a->null_myvid;
		return 0;
	}
	return ENOENT;
}

static int null_hashget(mount_t mp, vnode_t lowervp, vnode_t *vpp)
{
	vnode_t vp = 0;
	uint32_t vid = 0;
	lck_mtx_lock(null_hashmtx);
	int error = null_find(mp, lowervp, &vp, &vid);
	lck_mtx_unlock(null_hashmtx);
	if (error == 0 && (error = vnode_getwithvid(vp, vid)) == 0)
		*vpp = vp;
	return error;
}

/* 没有就把 xp 放进去；已经有了就在 *vpp 返回那个（带 iocount） */
static int null_hashins(mount_t mp, struct null_node *xp, vnode_t *vpp)
{
	vnode_t ovp = 0;
	uint32_t vid = 0;
	lck_mtx_lock(null_hashmtx);
	int error = null_find(mp, xp->null_lowervp, &ovp, &vid);
	if (error == ENOENT) {
		struct null_node **head = null_nhash(xp->null_lowervp);
		if ((xp->next = *head))
			xp->next->prev = &xp->next;
		*head = xp;
		xp->prev = head;
		xp->null_flags |= NULL_FLAG_HASHED;
		error = 0;
	}
	lck_mtx_unlock(null_hashmtx);
	if (ovp && (error = vnode_getwithvid(ovp, vid)) == 0)
		*vpp = ovp;
	return error;
}

static void null_hashrem(struct null_node *xp)
{
	lck_mtx_lock(null_hashmtx);
	if (xp->next)
		xp->next->prev = xp->prev;
	*xp->prev = xp->next;
	lck_mtx_unlock(null_hashmtx);
}

static int null_getnewvnode(mount_t mp, vnode_t lowervp, vnode_t dvp, vnode_t *vpp, struct componentname *cnp, int root)
{
	struct null_node *xp = zalloc_data(sizeof(*xp));
	if (lowervp) {
		xp->null_lowervp = lowervp;
		xp->null_lowervid = vnode_vid(lowervp);
	}
	struct vnode_fsparam param = {
		.vnfs_mp = mp, .vnfs_vtype = lowervp ? (uint32_t)vnode_vtype(lowervp) : VDIR, .vnfs_str = "nullfs",
		.vnfs_dvp = dvp, .vnfs_fsnode = xp, .vnfs_vops = nullfs_vnodeop_p, .vnfs_markroot = root,
		.vnfs_cnp = cnp, .vnfs_flags = VNFS_ADDFSREF,
	};
	int error = vnode_create(0, sizeof(param), &param, vpp);
	if (error) {
		kfree_data(xp, sizeof(*xp));
		return error;
	}
	xp->null_vnode = *vpp;
	xp->null_myvid = vnode_vid(*vpp);
	vnode_settag(*vpp, VT_NULL);
	return 0;
}

/* lowervp 要带 iocount；*vpp 带 iocount 返回 */
static int null_nodeget(mount_t mp, vnode_t lowervp, vnode_t dvp, vnode_t *vpp, struct componentname *cnp, int root)
{
	vnode_t vp;
	int error = null_hashget(mp, lowervp, vpp);
	if (error != ENOENT)
		return error;
	if ((error = vnode_ref(lowervp)))
		return error;
	if ((error = null_getnewvnode(mp, lowervp, dvp, &vp, cnp, root))) {
		vnode_rele(lowervp);
		return error;
	}
	error = null_hashins(mp, VTONULL(vp), vpp);
	if (error || *vpp) {                 /* 别的线程抢先了：回收时 reclaim 会放掉 lowervp */
		vnode_recycle(vp);
		vnode_put(vp);
		return error;
	}
	*vpp = vp;
	return 0;
}

/* ---- null_vnops.c ---- */
static int nullfs_isspecialvp(vnode_t vp)              /* 持 nullm_lock */
{
	struct null_mount *nmp = MOUNTTONULLMOUNT(vnode_mount(vp));
	return vp == nmp->nullm_rootvp || vp == nmp->nullm_secondvp;
}

static int nullfs_checkspecialvp(vnode_t vp)
{
	struct null_mount *nmp = MOUNTTONULLMOUNT(vnode_mount(vp));
	lck_mtx_lock(nmp->nullm_lock);
	int result = nullfs_isspecialvp(vp);
	lck_mtx_unlock(nmp->nullm_lock);
	return result;
}

static int nullfs_default(void *args)
{
	(void)args;
	return ENOTSUP;
}

static void null_fix_fsid(vnode_t vp, struct vnode_attr *vap)
{
	fsid_t fsid = vfs_statfs(vnode_mount(vp))->f_fsid;
	if (VATTR_ACTIVE(vap, va_fsid))
		VATTR_RETURN(vap, va_fsid, (uint32_t)fsid.val[0]);
	if (VATTR_ACTIVE(vap, va_fsid64))
		VATTR_RETURN(vap, va_fsid64, fsid);
}

static int nullfs_special_getattr(struct vnop_getattr_args *args)
{
	mount_t mp = vnode_mount(args->a_vp);
	struct null_mount *nmp = MOUNTTONULLMOUNT(mp);
	struct vnode_attr *vap = args->a_vap, root;
	uint64_t ino = args->a_vp == nmp->nullm_secondvp ? NULL_SECOND_INO : NULL_ROOT_INO;
	vnode_t checkvp = nmp->nullm_lowerrootvp;

	memset(&root, 0, sizeof(root));
	root.va_active = VATTR_va_uid | VATTR_va_gid | VATTR_va_create_time | VATTR_va_modify_time | VATTR_va_access_time;
	/* 下层卷被强制卸载时改用挂载点盖住的目录 */
	if (vnode_getwithvid(checkvp, nmp->nullm_lowerrootvid)) {
		checkvp = vfs_vnodecovered(mp);
		if (!checkvp)
			return EIO;
	}
	int error = vnode_getattr(checkvp, &root, args->a_context);
	vnode_put(checkvp);
	if (error)
		return error;

	VATTR_RETURN(vap, va_type, (uint32_t)vnode_vtype(args->a_vp));
	VATTR_RETURN(vap, va_rdev, 0);
	VATTR_RETURN(vap, va_nlink, 3);
	VATTR_RETURN(vap, va_total_size, 0);
	VATTR_RETURN(vap, va_data_size, 0);
	VATTR_RETURN(vap, va_data_alloc, 0);
	VATTR_RETURN(vap, va_iosize, (uint32_t)vfs_statfs(mp)->f_iosize);
	VATTR_RETURN(vap, va_fileid, ino);
	VATTR_RETURN(vap, va_linkid, ino);
	null_fix_fsid(args->a_vp, vap);
	VATTR_RETURN(vap, va_filerev, 0);
	VATTR_RETURN(vap, va_gen, 0);
	VATTR_RETURN(vap, va_flags, UF_HIDDEN);
	if (ino == NULL_SECOND_INO)
		VATTR_RETURN(vap, va_parentid, NULL_ROOT_INO);
	if (VATTR_ACTIVE(vap, va_mode))
		VATTR_RETURN(vap, va_mode, S_IFDIR | 0555);
	if (VATTR_ACTIVE(vap, va_uid))
		VATTR_RETURN(vap, va_uid, root.va_uid);
	if (VATTR_ACTIVE(vap, va_gid))
		VATTR_RETURN(vap, va_gid, root.va_gid);
	if (VATTR_ACTIVE(vap, va_create_time))
		VATTR_RETURN(vap, va_create_time, root.va_create_time);
	if (VATTR_ACTIVE(vap, va_modify_time))
		VATTR_RETURN(vap, va_modify_time, root.va_modify_time);
	if (VATTR_ACTIVE(vap, va_access_time))
		VATTR_RETURN(vap, va_access_time, root.va_access_time);
	return 0;
}

static int nullfs_getattr(struct vnop_getattr_args *args)
{
	if (nullfs_checkspecialvp(args->a_vp))
		return nullfs_special_getattr(args);
	vnode_t lvp = NULLVPTOLOWERVP(args->a_vp);
	int error = vnode_getwithref(lvp);
	if (error)
		return error;
	struct vnop_getattr_args a = { &vnop_getattr_desc, lvp, args->a_vap, args->a_context };
	error = DISPATCH(lvp, vnop_getattr_desc, &a);
	vnode_put(lvp);
	if (error == 0)
		null_fix_fsid(args->a_vp, args->a_vap);
	return error;
}

static int nullfs_open(struct vnop_open_args *args)
{
	if (nullfs_checkspecialvp(args->a_vp))
		return 0;
	vnode_t lvp = NULLVPTOLOWERVP(args->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		struct vnop_open_args a = { &vnop_open_desc, lvp, args->a_mode, args->a_context };
		error = DISPATCH(lvp, vnop_open_desc, &a);
		vnode_put(lvp);
	}
	return error;
}

static int nullfs_close(struct vnop_close_args *args)
{
	if (nullfs_checkspecialvp(args->a_vp))
		return 0;
	vnode_t lvp = NULLVPTOLOWERVP(args->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		struct vnop_close_args a = { &vnop_close_desc, lvp, args->a_fflag, args->a_context };
		error = DISPATCH(lvp, vnop_close_desc, &a);
		vnode_put(lvp);
	}
	return error;
}

static int null_vnop_lookup(vnode_t dvp, vnode_t *vpp, struct componentname *cnp, vfs_context_t ctx)
{
	struct vnop_lookup_args a = { &vnop_lookup_desc, dvp, vpp, cnp, ctx };
	return DISPATCH(dvp, vnop_lookup_desc, &a);
}

/* lvp 的上级目录，带 iocount */
static __attribute__((noinline)) int null_get_lowerparent(vnode_t lvp, vnode_t *dvpp, vfs_context_t ctx)
{
	vnode_t dvp = vnode_parent(lvp);
	if (dvp) {
		int error = vnode_get(dvp);
		if (error == 0)
			*dvpp = dvp;
		return error;
	}
	int length = MAXPATHLEN;
	char *path = zalloc_data(MAXPATHLEN);
	int error = vn_getpath(lvp, path, &length);
	if (error == 0) {
		size_t end = strlen(path);
		while (end > 1 && path[end - 1] != '/')
			end--;
		path[end > 1 ? end - 1 : 1] = 0;
		error = vnode_lookup(path, 0, dvpp, ctx);
	}
	kfree_data(path, MAXPATHLEN);
	return error;
}

static int is_dot(const struct componentname *cnp)
{
	return cnp->cn_namelen == 1 && cnp->cn_nameptr[0] == '.';
}

static int is_dotdot(const struct componentname *cnp)
{
	return cnp->cn_namelen == 2 && cnp->cn_nameptr[0] == '.' && cnp->cn_nameptr[1] == '.';
}

/* 进来时持 nullm_lock，返回前放掉 */
static int null_special_lookup(struct vnop_lookup_args *ap)
{
	struct componentname *cnp = ap->a_cnp;
	vnode_t dvp = ap->a_dvp, ldvp = 0, lvp = 0, vp = 0;
	mount_t mp = vnode_mount(dvp);
	struct null_mount *nmp = MOUNTTONULLMOUNT(mp);
	int error;

	if (dvp == nmp->nullm_rootvp) {
		if (is_dot(cnp) || is_dotdot(cnp)) {
			vp = dvp;
			lck_mtx_unlock(nmp->nullm_lock);
			error = vnode_get(vp);
			goto end;
		}
		if (cnp->cn_namelen != 1 || !(cnp->cn_nameptr[0] == 'd' ||
		    ((nmp->nullm_flags & NULLM_CASEINSENSITIVE) && cnp->cn_nameptr[0] == 'D'))) {
			lck_mtx_unlock(nmp->nullm_lock);
			return ENOENT;
		}
		if ((vp = nmp->nullm_secondvp)) {
			lck_mtx_unlock(nmp->nullm_lock);
			error = vnode_get(vp);
			goto end;
		}
		lck_mtx_unlock(nmp->nullm_lock);     /* 建节点时不能持锁 */
		if ((error = null_getnewvnode(mp, 0, dvp, &vp, cnp, 0)))
			return error;
		lck_mtx_lock(nmp->nullm_lock);
		if (!nmp->nullm_secondvp) {
			nmp->nullm_secondvp = vp;
			lck_mtx_unlock(nmp->nullm_lock);
		} else {
			vnode_t extra = vp;
			vp = nmp->nullm_secondvp;
			lck_mtx_unlock(nmp->nullm_lock);
			vnode_recycle(extra);
			vnode_put(extra);
			error = vnode_get(vp);
		}
		goto end;
	}

	/* dvp 是 d */
	if (is_dot(cnp) || is_dotdot(cnp)) {
		vp = is_dot(cnp) ? dvp : nmp->nullm_rootvp;
		lck_mtx_unlock(nmp->nullm_lock);
		error = vnode_get(vp);
		goto end;
	}
	lck_mtx_unlock(nmp->nullm_lock);
	if ((error = vnode_getwithvid(nmp->nullm_lowerrootvp, nmp->nullm_lowerrootvid)))
		return error;
	/* 大小写、Unicode 交给下层：在上级目录里按这个名字查，查到的正是被镜像的目录才算 */
	error = null_get_lowerparent(nmp->nullm_lowerrootvp, &ldvp, ap->a_context);
	if (error == 0) {
		error = null_vnop_lookup(ldvp, &lvp, cnp, ap->a_context);
		vnode_put(ldvp);
		if (error == 0) {
			error = lvp == nmp->nullm_lowerrootvp ? null_nodeget(mp, lvp, dvp, &vp, cnp, 0) : ENOENT;
			vnode_put(lvp);
		}
	}
	vnode_put(nmp->nullm_lowerrootvp);
end:
	if (error == 0)
		*ap->a_vpp = vp;
	return error;
}

static int null_lookup(struct vnop_lookup_args *ap)
{
	struct componentname *cnp = ap->a_cnp;
	vnode_t dvp = ap->a_dvp, vp = 0, lvp = 0, ldvp;
	mount_t mp = vnode_mount(dvp);
	struct null_mount *nmp = MOUNTTONULLMOUNT(mp);
	int error;

	if (cnp->cn_nameiop == DELETE || cnp->cn_nameiop == RENAME || cnp->cn_nameiop == CREATE)
		return EROFS;
	lck_mtx_lock(nmp->nullm_lock);
	if (nullfs_isspecialvp(dvp))
		return null_special_lookup(ap);
	lck_mtx_unlock(nmp->nullm_lock);

	if (is_dot(cnp) || is_dotdot(cnp)) {
		vp = is_dot(cnp) ? dvp : vnode_parent(dvp);
		error = vp ? vnode_get(vp) : ENOENT;
		if (error == 0)
			*ap->a_vpp = vp;
		return error;
	}

	ldvp = NULLVPTOLOWERVP(dvp);
	if ((error = vnode_getwithref(ldvp)))
		return error;
	error = null_vnop_lookup(ldvp, &lvp, cnp, ap->a_context);
	vnode_put(ldvp);
	if ((error == 0 || error == EJUSTRETURN) && lvp) {
		if (ldvp == lvp) {
			vp = dvp;
			error = vnode_get(vp);
		} else {
			error = null_nodeget(mp, lvp, dvp, &vp, cnp, 0);
		}
		if (error == 0)
			*ap->a_vpp = vp;
		vnode_put(lvp);
	}
	return error;
}

static int null_nothing(void *args)                    /* inactive、fsync */
{
	(void)args;
	return 0;
}

static int nullfs_pathconf(void *args)
{
	(void)args;
	return EINVAL;
}

static int null_reclaim(struct vnop_reclaim_args *ap)
{
	vnode_t vp = ap->a_vp;
	struct null_node *xp = VTONULL(vp);
	struct null_mount *nmp = MOUNTTONULLMOUNT(vnode_mount(vp));

	lck_mtx_lock(nmp->nullm_lock);
	vnode_removefsref(vp);
	if (xp->null_lowervp) {                            /* 根和 d 没有下层 */
		if (xp->null_flags & NULL_FLAG_HASHED)
			null_hashrem(xp);
		vnode_rele(xp->null_lowervp);
	}
	if (vp == nmp->nullm_rootvp)
		nmp->nullm_rootvp = 0;
	else if (vp == nmp->nullm_secondvp)
		nmp->nullm_secondvp = 0;
	lck_mtx_unlock(nmp->nullm_lock);

	cache_purge(vp);
	vnode_clearfsnode(vp);
	kfree_data(xp, sizeof(*xp));
	return 0;
}

static int store_entry_special(uint32_t ino, const char *name, uio_t uio)
{
	struct dirent e;
	size_t length = strlen(name);
	if (length + 1 > NAME_MAX)
		return EINVAL;
	memset(&e, 0, sizeof(e));
	e.d_ino = ino;
	e.d_type = DT_DIR;
	e.d_namlen = (uint8_t)length;
	e.d_reclen = (uint16_t)(sizeof(e) - NAME_MAX + ((length + 1 + 3) & ~3ul));
	if (uio_resid(uio) < e.d_reclen)
		return EMSGSIZE;
	strlcpy(e.d_name, name, NAME_MAX);
	return uiomove((const char *)&e, e.d_reclen, uio);
}

/* 进来时持 nullm_lock，返回前放掉 */
static int nullfs_special_readdir(struct vnop_readdir_args *ap)
{
	struct null_mount *nmp = MOUNTTONULLMOUNT(vnode_mount(ap->a_vp));
	int isroot = ap->a_vp == nmp->nullm_rootvp;
	lck_mtx_unlock(nmp->nullm_lock);
	if (ap->a_flags & (VNODE_READDIR_EXTENDED | VNODE_READDIR_REQSEEKOFF))
		return EINVAL;

	int64_t offset = uio_offset(ap->a_uio);
	int error = ERANGE, items = 0;
	for (; offset >= 0 && offset < 3; offset++, items++) {
		if (offset == 0) {
			error = store_entry_special(isroot ? NULL_ROOT_INO : NULL_SECOND_INO, ".", ap->a_uio);
		} else if (offset == 1) {
			error = store_entry_special(NULL_ROOT_INO, "..", ap->a_uio);
		} else if (isroot) {
			error = store_entry_special(NULL_SECOND_INO, "d", ap->a_uio);
		} else {
			if (vnode_getwithvid(nmp->nullm_lowerrootvp, nmp->nullm_lowerrootvid)) {
				error = 0;                         /* 下层没了：d 显示为空 */
				break;
			}
			const char *name = vnode_getname_printable(nmp->nullm_lowerrootvp);
			error = store_entry_special(NULL_THIRD_INO, name, ap->a_uio);
			vnode_putname_printable(name);
			vnode_put(nmp->nullm_lowerrootvp);
		}
		if (error)
			break;
	}
	if (error == EMSGSIZE)                             /* 缓冲区满了：下次从 offset 接着读 */
		error = 0;
	uio_setoffset(ap->a_uio, offset);
	if (ap->a_numdirent)
		*ap->a_numdirent = items;
	return error;
}

static int nullfs_readdir(struct vnop_readdir_args *ap)
{
	struct null_mount *nmp = MOUNTTONULLMOUNT(vnode_mount(ap->a_vp));
	lck_mtx_lock(nmp->nullm_lock);
	if (nullfs_isspecialvp(ap->a_vp))
		return nullfs_special_readdir(ap);
	lck_mtx_unlock(nmp->nullm_lock);

	vnode_t lvp = NULLVPTOLOWERVP(ap->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		struct vnop_readdir_args a = { &vnop_readdir_desc, lvp, ap->a_uio, ap->a_flags, ap->a_eofflag, ap->a_numdirent, ap->a_context };
		error = DISPATCH(lvp, vnop_readdir_desc, &a);
		vnode_put(lvp);
	}
	return error;
}

static int nullfs_readlink(struct vnop_readlink_args *ap)
{
	if (nullfs_checkspecialvp(ap->a_vp))
		return ENOTSUP;
	vnode_t lvp = NULLVPTOLOWERVP(ap->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		struct vnop_readlink_args a = { &vnop_readlink_desc, lvp, ap->a_uio, ap->a_context };
		error = DISPATCH(lvp, vnop_readlink_desc, &a);
		vnode_put(lvp);
	}
	return error;
}

static int nullfs_mmap(struct vnop_mmap_args *args)
{
	if (nullfs_checkspecialvp(args->a_vp))
		return 0;
	vnode_t lvp = NULLVPTOLOWERVP(args->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		struct vnop_mmap_args a = { &vnop_mmap_desc, lvp, args->a_fflags, args->a_context };
		error = DISPATCH(lvp, vnop_mmap_desc, &a);
		vnode_put(lvp);
	}
	return error;
}

static int nullfs_mnomap(struct vnop_mnomap_args *args)
{
	if (nullfs_checkspecialvp(args->a_vp))
		return 0;
	vnode_t lvp = NULLVPTOLOWERVP(args->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		struct vnop_mnomap_args a = { &vnop_mnomap_desc, lvp, args->a_context };
		error = DISPATCH(lvp, vnop_mnomap_desc, &a);
		vnode_put(lvp);
	}
	return error;
}

static int nullfs_getxattr(struct vnop_getxattr_args *args)
{
	if (nullfs_checkspecialvp(args->a_vp))
		return ENOATTR;
	vnode_t lvp = NULLVPTOLOWERVP(args->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		error = VNOP_GETXATTR(lvp, args->a_name, args->a_uio, args->a_size, args->a_options, args->a_context);
		vnode_put(lvp);
	}
	return error;
}

static int nullfs_listxattr(struct vnop_listxattr_args *args)
{
	if (nullfs_checkspecialvp(args->a_vp))
		return 0;
	vnode_t lvp = NULLVPTOLOWERVP(args->a_vp);
	int error = vnode_getwithref(lvp);
	if (error == 0) {
		struct vnop_listxattr_args a = { &vnop_listxattr_desc, lvp, args->a_uio, args->a_size, args->a_options, args->a_context };
		error = DISPATCH(lvp, vnop_listxattr_desc, &a);
		vnode_put(lvp);
	}
	return error;
}

static int nullfs_pagein(struct vnop_pagein_args *ap)
{
	enum { ABORT = UPL_ABORT_ERROR | UPL_ABORT_FREE_ON_EMPTY };
	vnode_t vp = ap->a_vp, lvp = NULLVPTOLOWERVP(vp);
	int64_t size = (int64_t)ap->a_size, remaining = 0;
	int commit = (ap->a_flags & UPL_NOCOMMIT) == 0, error = EIO;

	if (vnode_vtype(vp) != VREG)
		return ENOTSUP;
	if (vnode_getwithvid(lvp, NULLVPTOLOWERVID(vp))) {
		if (commit)
			ubc_upl_abort_range(ap->a_pl, ap->a_pl_offset, (uint32_t)size, ABORT);
		return error;
	}

	uio_t uio = uio_create(1, ap->a_f_offset, UIO_SYSSPACE, UIO_READ);
	if (uio) {
		uintptr_t address;
		if (ubc_upl_map(ap->a_pl, &address))
			panic("nullfs_pagein: ubc_upl_map() failed");
		address += ap->a_pl_offset;
		error = uio_addiov(uio, address, (uint64_t)size);
		if (error == 0) {
			int64_t lowersize = ubc_getsize(lvp);
			if (lowersize != ubc_getsize(vp))
				(void)ubc_setsize(vp, lowersize);
			error = VNOP_READ(lvp, uio, (ap->a_flags & UPL_IOSYNC) ? IO_SYNC : 0, ap->a_context);
			remaining = uio_resid(uio);
			if (remaining > 0 && remaining <= size)   /* 没读到的补零 */
				memset((void *)(address + (uintptr_t)(size - remaining)), 0, (size_t)remaining);
		}
		if (ubc_upl_unmap(ap->a_pl))
			panic("nullfs_pagein: ubc_upl_unmap() failed");
		uio_free(uio);
	}
	if (commit) {
		if (error == 0 && remaining >= 0 && remaining <= size) {
			int64_t done = (size - remaining + page_mask) & ~(int64_t)page_mask;
			if (done > size)
				done = size;
			if (done)
				ubc_upl_commit_range(ap->a_pl, ap->a_pl_offset, (uint32_t)done, UPL_COMMIT_FREE_ON_EMPTY);
			if (remaining && size > done)
				ubc_upl_abort_range(ap->a_pl, ap->a_pl_offset + (uint32_t)done, (uint32_t)(size - done), ABORT);
		} else {
			ubc_upl_abort_range(ap->a_pl, ap->a_pl_offset, (uint32_t)size, ABORT);
		}
	}
	vnode_put(lvp);
	return error;
}

static int nullfs_read(struct vnop_read_args *ap)
{
	if (nullfs_checkspecialvp(ap->a_vp))
		return ENOTSUP;
	vnode_t lvp = NULLVPTOLOWERVP(ap->a_vp);
	if (vnode_getwithvid(lvp, NULLVPTOLOWERVID(ap->a_vp)))
		return EIO;
	int error = 0;
	if (!vnode_isreg(lvp) && !vnode_islnk(lvp))
		error = EPERM;
	else if (uio_resid(ap->a_uio))
		error = VNOP_READ(lvp, ap->a_uio, ap->a_ioflag, ap->a_context);
	vnode_put(lvp);
	return error;
}

/* vnode_getbackingvnode（KPI）：没编 NULLFS 的内核里恒为 ENOENT */
int refract_vnode_getbackingvnode(vnode_t vp, vnode_t *out)
{
	if (out)
		*out = 0;
	if (!out || !vp)
		return EINVAL;
	if (strcmp(vfs_statfs(vnode_mount(vp))->f_fstypename, "nullfs") || nullfs_checkspecialvp(vp))
		return ENOENT;
	vnode_t lvp = NULLVPTOLOWERVP(vp);
	int error = vnode_getwithvid(lvp, NULLVPTOLOWERVID(vp));
	if (error == 0)
		*out = lvp;
	return error;
}

/* ---- null_vfsops.c ---- */
static int nullfs_lowerattr(vnode_t lowerrootvp, struct vfs_attr *vfa, vfs_context_t ctx)
{
	memset(vfa, 0, sizeof(*vfa));
	vfa->f_active = VFSATTR_f_bsize | VFSATTR_f_iosize | VFSATTR_f_blocks | VFSATTR_f_bfree | VFSATTR_f_bavail |
	    VFSATTR_f_bused | VFSATTR_f_files | VFSATTR_f_ffree | VFSATTR_f_capabilities;
	return vfs_getattr(vnode_mount(lowerrootvp), vfa, ctx);
}

static __attribute__((noinline)) int nullfs_mount(mount_t mp, vnode_t devvp, uint64_t user_data, vfs_context_t ctx)
{
	struct vfsstatfs *sp = vfs_statfs(mp);
	struct null_mount *xmp = 0;
	vnode_t lowerrootvp = 0, vp = 0;
	struct vfs_attr vfa;
	uint64_t conf;
	size_t count;
	char *path;
	int error;
	(void)devvp;

	if (vfs_flags(mp) & MNT_ROOTFS)
		return EOPNOTSUPP;
	if (vfs_isupdate(mp))
		return ENOTSUP;
	if (!IOCurrentTaskHasEntitlement(NULLFS_ENTITLEMENT))
		return EPERM;
	/* 参数：struct null_mount_conf { uint64_t flags; }，后面跟着被镜像目录的路径 */
	if ((error = copyin(user_data, &conf, sizeof(conf))))
		return error;
	if (conf & NULLM_UNVEIL)
		return ENOTSUP;
	path = zalloc_data(MAXPATHLEN);
	if ((error = copyinstr(user_data + sizeof(conf), path, MAXPATHLEN - 1, &count)))
		goto error;
	if ((error = vnode_lookup(path, 0, &lowerrootvp, ctx)))
		goto error;
	/* iocount 换成 usecount，卸载时放掉 */
	error = vnode_ref(lowerrootvp);
	vnode_put(lowerrootvp);
	if (error) {
		lowerrootvp = 0;
		goto error;
	}

	xmp = zalloc_data(sizeof(*xmp));
	xmp->nullm_lowerrootvp = lowerrootvp;
	xmp->nullm_lowerrootvid = vnode_vid(lowerrootvp);
	xmp->nullm_lock = lck_mtx_alloc_init(null_lck_grp, 0);
	xmp->nullm_flags = NULLM_CASEINSENSITIVE;
	vfs_setfsprivate(mp, xmp);

	if ((error = nullfs_lowerattr(lowerrootvp, &vfa, ctx)))
		goto error;
	if ((error = null_getnewvnode(mp, 0, 0, &vp, 0, 1)))
		goto error;
	vnode_ref(vp);
	vnode_put(vp);
	xmp->nullm_rootvp = vp;

	uint64_t flags = vfs_flags(mp) & ~(uint64_t)(MNT_IGNORE_OWNERSHIP | MNT_LOCAL);
	flags |= vfs_flags(vnode_mount(lowerrootvp)) & (MNT_LOCAL | MNT_QUARANTINE | MNT_IGNORE_OWNERSHIP | MNT_NOEXEC);
	flags |= MNT_DONTBROWSE | MNT_MULTILABEL | MNT_NOSUID | MNT_RDONLY;
	vfs_setflags(mp, flags);
	vfs_getnewfsid(mp);
	vfs_setlocklocal(mp);

	strlcpy(sp->f_mntfromname, path, sizeof(sp->f_mntfromname));
	sp->f_flags = flags;
#define FILL(name, otherwise) sp->name = VFSATTR_SUPPORTED(&vfa, name) ? vfa.name : (otherwise)
	FILL(f_bsize, BLKDEV_IOSIZE);
	FILL(f_iosize, BLKDEV_IOSIZE);
	FILL(f_blocks, 4711 * 4711);
	FILL(f_bfree, 0);
	FILL(f_bavail, 0);
	FILL(f_bused, 4711);
	FILL(f_files, 4711);
	FILL(f_ffree, 0);
#undef FILL
	if (VFSATTR_SUPPORTED(&vfa, f_capabilities) &&
	    (vfa.f_capabilities.capabilities[FORMAT] & vfa.f_capabilities.valid[FORMAT] & CAP_CASE_SENSITIVE))
		xmp->nullm_flags &= ~(uint64_t)NULLM_CASEINSENSITIVE;
	kfree_data(path, MAXPATHLEN);
	return 0;

error:
	kfree_data(path, MAXPATHLEN);
	if (xmp) {
		vfs_setfsprivate(mp, 0);
		lck_mtx_free(xmp->nullm_lock, null_lck_grp);
		kfree_data(xmp, sizeof(*xmp));
	}
	if (lowerrootvp)
		null_rele(lowerrootvp);
	return error;
}

static int nullfs_unmount(mount_t mp, int mntflags, vfs_context_t ctx)
{
	if (!IOCurrentTaskHasEntitlement(NULLFS_ENTITLEMENT) && vfs_context_suser(ctx) != 0)
		return EPERM;
	int flags = (mntflags & MNT_FORCE) ? FORCECLOSE : 0;
	struct null_mount *nmp = MOUNTTONULLMOUNT(mp);
	vnode_t vp = nmp->nullm_rootvp;

	int error = vnode_getwithref(vp);
	if (error)
		return error;
	error = vflush(mp, vp, flags);
	if (error == 0 && flags == 0 && vnode_isinuse(vp, 1))
		error = EBUSY;
	if (error) {
		vnode_put(vp);
		return error;
	}
	vnode_rele(vp);                                    /* 挂载时持的 */
	vnode_put(vp);
	(void)vflush(mp, 0, FORCECLOSE);                   /* 收掉根节点 */

	vfs_setfsprivate(mp, 0);
	null_rele(nmp->nullm_lowerrootvp);
	lck_mtx_free(nmp->nullm_lock, null_lck_grp);
	kfree_data(nmp, sizeof(*nmp));
	vfs_setflags(mp, vfs_flags(mp) & ~(uint64_t)MNT_LOCAL);
	return 0;
}

static int nullfs_start(mount_t mp, int flags, vfs_context_t ctx)
{
	(void)mp, (void)flags, (void)ctx;
	return 0;
}

static int nullfs_root(mount_t mp, vnode_t *vpp, vfs_context_t ctx)
{
	(void)ctx;
	vnode_t vp = MOUNTTONULLMOUNT(mp)->nullm_rootvp;
	int error = vnode_get(vp);
	if (error == 0)
		*vpp = vp;
	return error;
}

static int nullfs_vfs_getattr(mount_t mp, struct vfs_attr *vfap, vfs_context_t ctx)
{
	struct null_mount *nmp = MOUNTTONULLMOUNT(mp);
	struct vfsstatfs *sp = vfs_statfs(mp);
	struct timespec zero = { 0, 0 };
	struct vfs_attr vfa;
	vol_capabilities_t cap = { { CAP_FAST_STATFS | CAP_HIDDEN_FILES }, { CAP_FAST_STATFS | CAP_HIDDEN_FILES } };

	if (nullfs_lowerattr(nmp->nullm_lowerrootvp, &vfa, ctx) == 0 && VFSATTR_SUPPORTED(&vfa, f_capabilities)) {
		cap = vfa.f_capabilities;
		cap.capabilities[FORMAT] = (cap.capabilities[FORMAT] & ~(uint32_t)(CAP_PERSISTENTOBJECTIDS | CAP_PATH_FROM_ID)) | CAP_HIDDEN_FILES;
		cap.valid[FORMAT] = (cap.valid[FORMAT] & ~(uint32_t)(CAP_PERSISTENTOBJECTIDS | CAP_PATH_FROM_ID)) | CAP_HIDDEN_FILES;
		cap.capabilities[INTERFACES] = 0;
		cap.valid[INTERFACES] &= ~(uint32_t)CAP_INT_UNSUPPORTED;
	}
	VFSATTR_RETURN(vfap, f_create_time, zero);
	VFSATTR_RETURN(vfap, f_modify_time, zero);
	VFSATTR_RETURN(vfap, f_access_time, zero);
	VFSATTR_RETURN(vfap, f_bsize, sp->f_bsize);
	VFSATTR_RETURN(vfap, f_iosize, sp->f_iosize);
	VFSATTR_RETURN(vfap, f_owner, 0);
	VFSATTR_RETURN(vfap, f_blocks, sp->f_blocks);
	VFSATTR_RETURN(vfap, f_bfree, sp->f_bfree);
	VFSATTR_RETURN(vfap, f_bavail, sp->f_bavail);
	VFSATTR_RETURN(vfap, f_bused, sp->f_bused);
	VFSATTR_RETURN(vfap, f_files, sp->f_files);
	VFSATTR_RETURN(vfap, f_ffree, sp->f_ffree);
	VFSATTR_RETURN(vfap, f_fssubtype, 0);
	VFSATTR_RETURN(vfap, f_capabilities, cap);
	if (VFSATTR_ACTIVE(vfap, f_attributes)) {
		memset(&vfap->f_attributes, 0, sizeof(vfap->f_attributes));
		vfap->f_attributes.validattr[1] = vfap->f_attributes.nativeattr[1] =
		    ATTR_VOL_NAME | ATTR_VOL_CAPABILITIES | ATTR_VOL_ATTRIBUTES;
		vfap->f_supported |= VFSATTR_f_attributes;
	}
	if (VFSATTR_ACTIVE(vfap, f_vol_name)) {            /* 卷名就是挂载点的目录名 */
		vnode_t covered = vfs_vnodecovered(mp);
		if (covered) {
			const char *name = vnode_getname_printable(covered);
			strlcpy(vfap->f_vol_name, name, MAXPATHLEN);
			vnode_putname_printable(name);
			vfap->f_supported |= VFSATTR_f_vol_name;
			vnode_put(covered);
		}
	}
	return 0;
}

static int nullfs_sync(mount_t mp, int waitfor, vfs_context_t ctx)
{
	(void)mp, (void)waitfor, (void)ctx;
	return 0;
}

/* 第一个文件系统（apfs）登记时顺带登记 nullfs：这时 vfsinit 已经做完 */
static __attribute__((noinline)) void nullfs_register(void)
{
	/* 逐项赋值：写成初始化列表会编成带绝对指针的常量表 */
	struct vnodeopv_entry_desc entries[18], *e = entries;
#define OP(desc, function) (e->opve_op = &(desc), e->opve_impl = (vop_t)(function), e++)
	OP(vnop_default_desc, nullfs_default);
	OP(vnop_getattr_desc, nullfs_getattr);
	OP(vnop_open_desc, nullfs_open);
	OP(vnop_close_desc, nullfs_close);
	OP(vnop_inactive_desc, null_nothing);
	OP(vnop_reclaim_desc, null_reclaim);
	OP(vnop_lookup_desc, null_lookup);
	OP(vnop_readdir_desc, nullfs_readdir);
	OP(vnop_readlink_desc, nullfs_readlink);
	OP(vnop_pathconf_desc, nullfs_pathconf);
	OP(vnop_fsync_desc, null_nothing);
	OP(vnop_mmap_desc, nullfs_mmap);
	OP(vnop_mnomap_desc, nullfs_mnomap);
	OP(vnop_getxattr_desc, nullfs_getxattr);
	OP(vnop_pagein_desc, nullfs_pagein);
	OP(vnop_read_desc, nullfs_read);
	OP(vnop_listxattr_desc, nullfs_listxattr);
#undef OP
	e->opve_op = 0;
	e->opve_impl = 0;
	struct vnodeopv_desc desc = { &nullfs_vnodeop_p, entries }, *descs[] = { &desc };
	struct vfs_fsentry entry = {
		.vfe_vfsops = &nullfs_vfsops, .vfe_vopcnt = 1, .vfe_opvdescs = descs, .vfe_fstypenum = FT_NULLFS,
		.vfe_fsname = "nullfs", .vfe_flags = VFS_TBLTHREADSAFE | VFS_TBLFSNODELOCK | VFS_TBL64BITREADY,
	};
	void *handle;

	nullfs_vfsops.vfs_mount = nullfs_mount;
	nullfs_vfsops.vfs_start = nullfs_start;
	nullfs_vfsops.vfs_unmount = nullfs_unmount;
	nullfs_vfsops.vfs_root = nullfs_root;
	nullfs_vfsops.vfs_getattr = nullfs_vfs_getattr;
	nullfs_vfsops.vfs_sync = nullfs_sync;
	nullfs_vfsops.vfs_init = nullfs_init;
	refract_vfs_fsadd_orig(&entry, &handle);
}

int refract_vfs_fsadd(struct vfs_fsentry *entry, void *handle)
{
	if (!__atomic_exchange_n(&nullfs_registered, 1, __ATOMIC_ACQ_REL))
		nullfs_register();
	return refract_vfs_fsadd_orig(entry, handle);
}
