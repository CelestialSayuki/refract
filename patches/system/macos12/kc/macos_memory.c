/* 内存不够时怎么处理，照 macOS 的 xnu 写（iOS 版没有编进来的那几段），见 macos_memory.py。
 * 函数名后面注的是 xnu-8020 里对应的函数。 */
#include <stdbool.h>
#include <stdint.h>

#define FIELD(object, type, offset) (*(type *)((char *)(object) + (offset)))
#define TASK(p)          FIELD(p, void *, 0x10)
#define PID(p)           FIELD(p, int, 0x68)
#define REFCOUNT(p)      FIELD(p, uint32_t, 0x274)
#define COMM(p)          ((uint64_t)(p) + 0x370)
#define PCACTION(p)      FIELD(p, uint32_t, 0x3a8)
#define NEXT(p)          FIELD(p, void *, 0x4b8)
#define PREV(p)          FIELD(p, void **, 0x4c0)
#define STATE(p)         FIELD(p, uint32_t, 0x4c8)
#define EFFECTIVE(p)     FIELD(p, int32_t, 0x4cc)
#define REQUESTED(p)     FIELD(p, int32_t, 0x4d0)
#define DIRTY(p)         FIELD(p, uint32_t, 0x4d8)
#define IDLE_DEADLINE(p) FIELD(p, uint64_t, 0x4e8)
#define IDLE_START(p)    FIELD(p, uint64_t, 0x4f0)
#define IDLE_DELTA(p)    FIELD(p, uint64_t, 0x4f8)
#define RELAUNCH(p)      FIELD(p, uint32_t, 0x50c)
#define LEDGER(task)     FIELD(task, void *, 0x310)
#define BSD_INFO(task)   FIELD(task, void *, 0x378)

#define REF_EXITED       0x2                       /* p_refcount：已退出 */
#define DIRTY_TRACK      0x1
#define DIRTY_IDLE_EXIT  0x2
#define DIRTY_IS_DIRTY   0x18
#define DIRTY_TERMINATED 0x20
#define STATE_ERROR      0x8
#define STATE_TERMINATED 0x20
#define STATE_MANAGED    0x800
#define STATE_INTERNAL   0x1000
#define STATE_SKIP       0x80000
#define RELAUNCH_HIGH    0x4
#define PC_SUSPEND       2
#define PC_KILL          3

#define REASON_JETSAM    1
#define IDLE_EXIT        9                         /* 结束原因：空闲退出 */
#define SPACE_SHORTAGE   12                        /* 压缩器没空间 */
#define LOW_SWAP         13
#define NOTE_LOW_SWAP    0x8
#define HINT_LOW_SWAP    4
#define BANDS            22
#define IDLE             0
#define TICKS            24000000                  /* mach_absolute_time 每秒 */

struct band { void *first, **last; int count, relaunch_high; };
struct thread_state { uint8_t head[4]; uint32_t wakeup; uint8_t rest[16]; };
_Static_assert(sizeof(struct band) == 0x18 && sizeof(struct thread_state) == 0x18, "layout");

extern void lck_mtx_lock(void *), lck_mtx_unlock(void *);
extern void refract_print(const char *format, uint64_t a, uint64_t b, uint64_t c);       /* 内核的 printf，见 macos_memory.S */
extern uint64_t mach_absolute_time(void);
extern void delay_for_interval(uint32_t interval, uint32_t scale), task_suspend(void *), knote(void *list, long hint);
extern int ledger_get_entries(void *ledger, int entry, int64_t *credit, int64_t *debit);
extern void *proc_ref(void *p, int locked), *os_reason_create(uint32_t space, uint64_t code);
extern void proc_rele(void *), os_reason_free(void *), psignal_sigkill_with_reason(void *p, void *reason);
extern int memorystatus_do_kill(void *p, uint32_t cause, void *reason, uint64_t *footprint);
extern int vm_swap_low_on_space(void), thread_wakeup_prim(void *event, int one, int result);

extern uint8_t proc_list_mlock[], memorystatus_klist_mutex[];
extern struct band memstat_bucket[BANDS];
extern void *memorystatus_klist;
extern struct thread_state *jetsam_threads;
extern uint32_t active_jetsam_threads;
extern volatile uint32_t memorystatus_vm_pressure_level, kill_under_pressure_cause;
extern const int internal_compressed;
extern volatile uint32_t pages_compressed, pages_compressed_incore, pages_compressed_nearing_limit;
extern volatile uint32_t segments, segments_swapped, segments_swapped_sparse, segments_nearing_limit;
extern const uint8_t freezer_incore_cseg_acct;
extern volatile uint32_t swap_files, swap_files_limit, swap_segments, swap_segments_used, swap_hiwater;
extern volatile uint32_t action_state;             /* 位 0：正在处理；其余：上次处理的时间（开机后的秒数） */

static int64_t compressed_bytes(void *p)           /* get_task_compressed */
{
    int64_t credit = 0, debit = 0;
    return ledger_get_entries(LEDGER(TASK(p)), internal_compressed, &credit, &debit) ? 0 : credit - debit;
}

static void kill_low_swap(void *p)
{
    psignal_sigkill_with_reason(p, os_reason_create(REASON_JETSAM, LOW_SWAP));
}

static void control(void *p)                       /* proc_dopcontrol：由用户态事先标好每个 App 该停还是该杀 */
{
    uint8_t *lock = (uint8_t *)p + 0x58;
    lck_mtx_lock(lock);
    uint32_t action = PCACTION(p) & 3, done = PCACTION(p) >> 16 & 3;
    if (!done)
        PCACTION(p) = action | action << 16;
    lck_mtx_unlock(lock);
    if (done)
        return;
    refract_print("low swap: %s pid %d (%s)\n",
                  (uint64_t)(action == PC_KILL ? "killing" : action == PC_SUSPEND ? "suspending" : "throttling"),
                  (uint64_t)PID(p), COMM(p));
    if (action == PC_SUSPEND)
        task_suspend(TASK(p));
    else if (action == PC_KILL)
        kill_low_swap(p);
}

static bool no_paging_space_action(uint32_t *last)
{
    uint32_t now = (uint32_t)(mach_absolute_time() / TICKS);
    if (now <= *last + 5)
        return false;

    void *largest = 0, *controlled = 0;
    int64_t largest_size = 0, controlled_size = 0;
    lck_mtx_lock(proc_list_mlock);
    for (int i = 0; i < BANDS; i++)
        for (void *p = memstat_bucket[i].first; p; p = NEXT(p)) {
            int64_t size = compressed_bytes(p);
            if (!(PCACTION(p) & 3)) {
                if (size > largest_size)
                    largest = p, largest_size = size;
            } else if (!(PCACTION(p) >> 16 & 3) && size > controlled_size)
                controlled = p, controlled_size = size;
        }
    if (largest)
        largest = proc_ref(largest, true);
    if (controlled)
        controlled = proc_ref(controlled, true);
    int idle = memstat_bucket[IDLE].count;
    lck_mtx_unlock(proc_list_mlock);

    bool notify = false;
    *last = now;
    /* 左边是字节、右边是页，xnu 原样如此 */
    if (largest && (uint64_t)largest_size > (uint64_t)pages_compressed * 50 / 100) {
        refract_print("low swap: killing largest compressed process with pid %d (%s) and size %llu MB\n",
                      (uint64_t)PID(largest), COMM(largest), (uint64_t)largest_size >> 20);
        kill_low_swap(largest);
    } else if (idle > 0) {                         /* memorystatus_kill_on_VM_compressor_space_shortage */
        kill_under_pressure_cause = SPACE_SHORTAGE;
        for (uint32_t i = 0, n = __atomic_load_n(&active_jetsam_threads, __ATOMIC_ACQUIRE); i < n; i++)
            thread_wakeup_prim(&jetsam_threads[i].wakeup, 0, 0);
        notify = true;
    } else if (controlled) {
        control(controlled);
        notify = true;
    } else
        refract_print("low swap: unable to find any eligible processes to take action on\n", 0, 0, 0);
    if (largest)
        proc_rele(largest);
    if (controlled)
        proc_rele(controlled);
    return notify;
}

static void send_low_swap_note(void)               /* memorystatus_send_low_swap_note */
{
    lck_mtx_lock(memorystatus_klist_mutex);
    for (void *kn = memorystatus_klist; kn; kn = FIELD(kn, void *, 0x18))
        if (FIELD(kn, uint32_t, 0x54) & NOTE_LOW_SWAP) {
            knote(&memorystatus_klist, HINT_LOW_SWAP);
            break;
        }
    lck_mtx_unlock(memorystatus_klist_mutex);
}

static void take_paging_space_action(void)         /* vm_compressor_take_paging_space_action */
{
    uint32_t state = action_state, last = state >> 1;
    if (state & 1 || !__atomic_compare_exchange_n(&action_state, &state, state | 1, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED))
        return;
    if (no_paging_space_action(&last))
        send_low_swap_note();
    __atomic_store_n(&action_state, last << 1, __ATOMIC_RELEASE);
}

/* compressor_needs_to_swap 判定该换出之后。macOS 的交换文件最多 100 个，靠建不出新文件判断用尽；
 * 这里的上限小（kc.swap_files），文件数到顶、剩下的也不多时同样算用尽。 */
void refract_swap_room(void)
{
    bool full = swap_files >= swap_files_limit && swap_segments - swap_segments_used < swap_hiwater / 8;
    if (full || vm_swap_low_on_space())
        take_paging_space_action();
}

/* c_seg_allocate 开头，条件是 vm_compressor_low_on_space */
void refract_segment_room(void)
{
    uint32_t pages = pages_compressed, count = segments;
    if (freezer_incore_cseg_acct) {
        pages = pages_compressed_incore;
        count -= segments_swapped + segments_swapped_sparse;
    }
    if (pages > pages_compressed_nearing_limit || count > segments_nearing_limit)
        take_paging_space_action();
}

static bool kill_idle_exit_proc(void)
{
    uint64_t now = mach_absolute_time(), footprint;
    void *victim = 0;
    lck_mtx_lock(proc_list_mlock);
    for (void *p = memstat_bucket[IDLE].first; p; p = NEXT(p))
        if ((DIRTY(p) & (DIRTY_IDLE_EXIT | DIRTY_IS_DIRTY | DIRTY_TERMINATED)) == DIRTY_IDLE_EXIT && now >= IDLE_DEADLINE(p)) {
            DIRTY(p) |= DIRTY_TERMINATED;
            victim = proc_ref(p, true);
            break;
        }
    lck_mtx_unlock(proc_list_mlock);
    if (!victim)
        return false;
    refract_print("memorystatus: killing_idle_process pid %d [%s]\n", (uint64_t)PID(victim), COMM(victim), 0);
    int killed = memorystatus_do_kill(victim, IDLE_EXIT, os_reason_create(REASON_JETSAM, IDLE_EXIT), &footprint);
    proc_rele(victim);
    return killed != 0;
}

/* memorystatus_update_vm_pressure 开头：有内存压力时，先让自己声明过可以空闲退出的后台服务退出 */
void refract_idle_exit(void)
{
    for (int i = 0; i < 100 && memorystatus_vm_pressure_level && kill_idle_exit_proc(); i++)
        delay_for_interval(1000, 1000000);
}

/* App Nap 的开始和结束：memorystatus_update_priority_for_appnap */
void refract_app_nap(void *task, bool nap)
{
    void *p = BSD_INFO(task);
    if (!p || DIRTY(p) & DIRTY_TRACK || STATE(p) & (STATE_INTERNAL | STATE_MANAGED))
        return;
    lck_mtx_lock(proc_list_mlock);
    int32_t from = EFFECTIVE(p), to = nap ? IDLE : REQUESTED(p);
    if (!(REFCOUNT(p) & REF_EXITED) && !(STATE(p) & (STATE_ERROR | STATE_TERMINATED | STATE_SKIP)) && (nap || from == IDLE)) {
        struct band *old = &memstat_bucket[from], *new = &memstat_bucket[to];
        int high = RELAUNCH(p) & RELAUNCH_HIGH ? 1 : 0;
        if (NEXT(p))
            PREV(NEXT(p)) = PREV(p);
        else
            old->last = PREV(p);
        *PREV(p) = NEXT(p);
        old->count--, old->relaunch_high -= high;
        NEXT(p) = 0;
        PREV(p) = new->last;
        *new->last = p;
        new->last = &NEXT(p);
        new->count++, new->relaunch_high += high;
        uint64_t now = mach_absolute_time();
        if (from != to && from == IDLE) {
            if (now > IDLE_START(p))
                IDLE_DELTA(p) = now - IDLE_START(p);
        } else if (from != to && to == IDLE)
            IDLE_START(p) = now;
        EFFECTIVE(p) = to;
    }
    lck_mtx_unlock(proc_list_mlock);
}
