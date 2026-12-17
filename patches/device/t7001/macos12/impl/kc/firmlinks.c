// firmlink（CONFIG_FIRMLINKS）编回 iOS 内核：照 xnu-8020 bsd/vfs/vfs_cache.c 移植。
// iOS 的 struct vnode 没有 v_fmlink，用旁路表代替（vnode → v_fmlink），v_flag 两位做快速判断：
//   VFMLINKTARGET 0x20000000（与 xnu 同位，iOS 只在 new_vnode 里清它）= 本 vnode 是 firmlink 目标
//   VFMLINK       0x40000000（xnu 未用位）= 旁路表里有本 vnode 的 v_fmlink
// 源（系统卷上的空目录）的 v_fmlink 指向目标（Data 上的同名目录），目标的指回源；两边互相持一个 O_EVTONLY usecount。
// 旁路表与 xnu 的 v_fmlink 一样由 NAME_CACHE_LOCK 保护（读共享、写独占）；v_flag 改动另持 vnode 锁。
// 跳板见 firmlinks.S，挂钩点与偏移核对见 firmlinks.py。
#include <stdint.h>

struct vnode;
typedef struct vnode *vnode_t;

extern void lck_rw_lock_exclusive(void *lck);
extern void lck_rw_lock_shared(void *lck);
extern unsigned int lck_rw_done(void *lck);
extern void lck_mtx_lock_spin(void *lck);
extern void lck_mtx_unlock(void *lck);
extern int vnode_ref_ext(vnode_t vp, int fmode, int flags);        // 未导出，地址见 firmlinks.py
extern int vnode_rele_ext(vnode_t vp, int fmode, int dont_reenter);
extern int vnode_get(vnode_t vp);
extern int vnode_put(vnode_t vp);
extern int vnode_recycle(vnode_t vp);
extern void cache_purge(vnode_t vp);
extern void vnode_update_identity(vnode_t vp, vnode_t dvp, const char *name, int name_len,
                                  uint32_t name_hashval, int flags);
extern char namecache_rw_lock[];                                   // 未导出

#define AT(p, off, T) (*(T *)((char *)(p) + (off)))
#define V_FLAG(vp)  AT(vp, 0x54, uint32_t)
#define V_LFLAG(vp) AT(vp, 0x58, uint16_t)
#define V_TYPE(vp)  AT(vp, 0x70, uint16_t)

#define VDIR            2
#define VFMLINKTARGET   0x20000000u
#define VFMLINK         0x40000000u
#define VL_TERMINATE    0x0004
#define VL_DEAD         0x0010
#define O_EVTONLY       0x8000
#define VNODE_REF_FORCE 0x1
#define VNODE_UPDATE_PURGEFIRMLINK 0x10
#define CN_FIRMLINK_NOFOLLOW 0x01000000u

#define ENOENT  2
#define ENODEV  19
#define EINVAL  22
#define ENOSPC  28

#define NAME_CACHE_LOCK()        lck_rw_lock_exclusive(namecache_rw_lock)
#define NAME_CACHE_LOCK_SHARED() lck_rw_lock_shared(namecache_rw_lock)
#define NAME_CACHE_UNLOCK()      lck_rw_done(namecache_rw_lock)

// 18 个 firmlink 两端各一项；目标被回收后源那项要等 APFS 下次重设才换掉，留足余量
#define NFMLINK 64
static struct {
    vnode_t vp;
    vnode_t link;
} fmtab[NFMLINK];

static int fm_find(vnode_t vp)
{
    for (int i = 0; i < NFMLINK; i++)
        if (fmtab[i].vp == vp)
            return i;
    return -1;
}

// vp->v_fmlink
static vnode_t fm_get(vnode_t vp)
{
    if (!(V_FLAG(vp) & VFMLINK))
        return 0;
    int i = fm_find(vp);
    return i < 0 ? 0 : fmtab[i].link;
}

static void fm_flags(vnode_t vp, uint32_t set, uint32_t clear)
{
    lck_mtx_lock_spin(vp);                    // vnode_lock_spin：v_lock 在 vnode +0
    V_FLAG(vp) = (V_FLAG(vp) & ~clear) | set;
    lck_mtx_unlock(vp);
}

// vp->v_fmlink = link（持 NAME_CACHE_LOCK 独占；新项的空位由调用方先用 fm_room 确认）
static void fm_put(vnode_t vp, vnode_t link)
{
    int i = fm_find(vp);
    if (link) {
        if (i < 0)
            i = fm_find(0);
        fmtab[i].link = link;
        fmtab[i].vp = vp;
        fm_flags(vp, VFMLINK, 0);
    } else if (i >= 0) {
        fmtab[i].vp = 0;
        fmtab[i].link = 0;
        fm_flags(vp, 0, VFMLINK);
    }
}

static int fm_room(vnode_t a, vnode_t b)
{
    int need = (fm_find(a) < 0) + (fm_find(b) < 0), have = 0;
    for (int i = 0; i < NFMLINK; i++)
        have += fmtab[i].vp == 0;
    return have >= need;
}

// vnode_setasfirmlink（KPI，APFS get_firmlink_target / 删除 firmlink 时调用）
int refract_vnode_setasfirmlink(vnode_t vp, vnode_t target_vp)
{
    vnode_t old, old_link = 0;
    int error;

    if (!vp)
        return EINVAL;

    if (target_vp) {
        if (fm_get(vp) == target_vp)          // 锁内再核对一次
            return 0;
        // 源与目标互相持 usecount + kusecount
        if ((error = vnode_ref_ext(target_vp, O_EVTONLY, VNODE_REF_FORCE)))
            return error;
        if ((error = vnode_ref_ext(vp, O_EVTONLY, VNODE_REF_FORCE))) {
            vnode_rele_ext(target_vp, O_EVTONLY, 1);
            return error;
        }
    }

    NAME_CACHE_LOCK();
    old = fm_get(vp);
    // xnu 这里直接返回 0、刚拿的引用不放；旁路表满也得退回去，一起放掉
    if (target_vp && (target_vp == old || !fm_room(vp, target_vp))) {
        NAME_CACHE_UNLOCK();
        vnode_rele_ext(vp, O_EVTONLY, 1);
        vnode_rele_ext(target_vp, O_EVTONLY, 1);
        return target_vp == old ? 0 : ENOSPC;
    }
    fm_put(vp, target_vp);
    fm_flags(vp, 0, VFMLINKTARGET);

    if (target_vp) {
        fm_put(target_vp, vp);
        fm_flags(target_vp, VFMLINKTARGET, 0);
    }
    if (old) {
        old_link = fm_get(old);
        fm_put(old, 0);
        fm_flags(old, 0, VFMLINKTARGET);
    }
    NAME_CACHE_UNLOCK();

    // xnu 在锁内 cache_purge_locked(vp)：源下面缓存的名字作废，下次查找重新走文件系统
    if (target_vp || old)
        cache_purge(vp);

    if (old) {
        vnode_rele_ext(old, O_EVTONLY, 1);
        if (old_link)
            vnode_rele_ext(old_link, O_EVTONLY, 1);
    }
    return 0;
}

// vnode_getfirmlink（KPI）：源 → 目标（带 iocount）
int refract_vnode_getfirmlink(vnode_t vp, vnode_t *target_vp)
{
    int error;

    if (!(V_FLAG(vp) & VFMLINK))
        return ENODEV;

    NAME_CACHE_LOCK_SHARED();
    vnode_t tvp = fm_get(vp);
    if (tvp && !(V_FLAG(vp) & VFMLINKTARGET) && vnode_get(tvp) == 0) {
        lck_mtx_lock_spin(tvp);
        if (V_LFLAG(tvp) & (VL_TERMINATE | VL_DEAD)) {
            lck_mtx_unlock(tvp);
            NAME_CACHE_UNLOCK();
            vnode_put(tvp);
            return ENOENT;
        }
        lck_mtx_unlock(tvp);
        *target_vp = tvp;
        error = 0;
    } else {
        *target_vp = 0;
        error = ENODEV;
    }
    NAME_CACHE_UNLOCK();
    return error;
}

// 持 NAME_CACHE_LOCK（共享即可）调用：vp 是目标时返回源（VDIR），否则 0。
// build_path 反查（源路径代替 /System/Volumes/Data/...）与 cache_lookup_path 的 ".." 用。
vnode_t refract_fmlink_source_dir(vnode_t vp)
{
    vnode_t src = (V_FLAG(vp) & VFMLINKTARGET) ? fm_get(vp) : 0;
    return src && V_TYPE(src) == VDIR ? src : 0;
}

// 持 NAME_CACHE_LOCK 调用：cache_lookup_path 命中的 vp 带 v_fmlink 且不是目标（即源）时。
// 返回要换成的目标；0 = 交给文件系统（CN_FIRMLINK_NOFOLLOW，或源不是目录）。
// xnu 对 VLNK 源另有跟随规则，firmlink 只设在目录上，这里一律交给文件系统。
vnode_t refract_fmlink_follow(vnode_t vp, uint32_t cn_flags)
{
    if ((cn_flags & CN_FIRMLINK_NOFOLLOW) || V_TYPE(vp) != VDIR)
        return 0;
    return fm_get(vp);
}

// vclean 里 VNOP_RECLAIM 之后的 vnode_update_identity(..., VNODE_UPDATE_PURGEFIRMLINK | ...)：
// iOS 版没编 PURGEFIRMLINK 那段，这里先补上再照原样调用。
void refract_fmlink_vclean(vnode_t vp, vnode_t dvp, const char *name, int name_len,
                           uint32_t name_hashval, int flags)
{
    if ((flags & VNODE_UPDATE_PURGEFIRMLINK) && (V_FLAG(vp) & VFMLINK)) {
        NAME_CACHE_LOCK();
        vnode_t old = fm_get(vp);
        fm_put(vp, 0);
        fm_flags(vp, 0, VFMLINKTARGET);
        NAME_CACHE_UNLOCK();
        if (old) {
            // vnode_rele 可能连锁释放；vnode_recycle + dont_reenter 避免重入（同 xnu）
            vnode_recycle(old);
            vnode_rele_ext(old, O_EVTONLY, 1);
        }
    }
    vnode_update_identity(vp, dvp, name, name_len, name_hashval, flags);
}
