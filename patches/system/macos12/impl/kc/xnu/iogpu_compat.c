/*
 * IOAcceleratorFamily2 协议翻译：macOS 12 的 IOAccelerator.framework 按 macOS 编号打开加速器、发选择子，
 * 宿主是 iPadOS 15 内核的 AGXG4G（A8X）。这里在 AGX 最派生类的入口把 macOS 编号换成 iOS 编号：
 *
 *   newUserClient 类型（IOGraphicsAccelerator2::newUserClient 4 参版，AGXAcceleratorG4G_A0 实际走它）：
 *     macOS 5 device / 6 shared / 8 command queue -> iOS 1 / 2 / 4；其余一律 kIOReturnUnsupported
 *     （iOS 0 是 GL context，macOS 0 是 surface、1 是 GL context，编号撞车，不放行）。
 *   选择子：>= 0x1000 表示调用方已是 iOS 编号（AGXMetalA8X 的私有调用由另一路 +0x1000），减掉原样放行；
 *     否则按 macOS -> iOS 表映射，iOS 没有的返回 kIOReturnUnsupported。
 *     device：AGXDevice 没覆盖 externalMethod（走 IOUserClient 旧式 IOExternalMethod 表），挂
 *             AGXDevice::getTargetAndMethodForIndex，返回 NULL 即 kIOReturnUnsupported。
 *             2 get_event_machine：IOAccelerator.framework（Metal 路径）传 0x258，与 iOS 同；传 0x218 的是
 *             IOGPU.framework（另一套编号，未支持），尺寸不符被 shim 拒掉，无害。
 *     shared：AGXSharedUserClient::externalMethod；macOS 0xa setup_dirty_ring / 0xb process_dirty_commands
 *             iOS 没有，在这里实现。
 *     command queue：AGXCommandQueue::externalMethod；两边编号一致（0..5）。
 *
 * 挂钩跳板（hooks.S 的 IOGPU 宏）把入口参数 x0..x5 原样传进来；返回值 bit32=1 表示不进原函数、
 * 直接以低 32 位返回，否则低 32 位是换过的类型/选择子，跳板写回对应寄存器后进原函数。
 *
 * 脏区环（macOS IOAccelerator 反汇编确认的语义）：0xa 结构输出 {u64 hdr, u64 prod, u64 ring}，
 * hdr -> {u32 consumer, u32 size(项数，2 的幂)}，prod -> u32 producer，ring 是 size 个 16 字节项；
 * 用户态写项后推进 producer，空间不够或首次就调 0xb。A8X 是统一内存，没有 managed 存储要回写，
 * 0xb 只把 consumer 追到 producer（丢弃项）。环在调用者 task 里分配用户内存，按 (client, task) 记在 kalloc 的小表里（满了淘汰最久没用的）。
 */
typedef unsigned char uint8_t;
typedef unsigned int uint32_t;
typedef unsigned long long uint64_t;
typedef unsigned long size_t;
typedef uint64_t user_addr_t;
typedef int kern_return_t;
typedef int IOReturn;
typedef struct lck_mtx lck_mtx_t;
typedef struct task *task_t;
typedef struct vm_map *vm_map_t;

#define kIOReturnSuccess      0
#define kIOReturnNoMemory     ((IOReturn)0xE00002BD)
#define kIOReturnBadArgument  ((IOReturn)0xE00002C2)
#define kIOReturnUnsupported  ((IOReturn)0xE00002C7)
#define kIOReturnNotReady     ((IOReturn)0xE00002D8)

#define Z_WAITOK 0x0000
#define Z_ZERO   0x0004
#define Z_NOFAIL 0x8000
#define VM_FLAGS_ANYWHERE 0x0001

extern int copyin(user_addr_t, void *, size_t);
extern int copyout(const void *, user_addr_t, size_t);
extern void *kalloc_data(size_t, int);
extern void *lck_grp_alloc_init(const char *, void *);
extern lck_mtx_t *lck_mtx_alloc_init(void *, void *);
extern void lck_mtx_lock(lck_mtx_t *);
extern void lck_mtx_unlock(lck_mtx_t *);
extern task_t current_task(void);
extern vm_map_t get_task_map(task_t);
extern kern_return_t mach_vm_allocate_external(vm_map_t, uint64_t *, uint64_t, int);

/* xnu-8020 IOExternalMethodArguments；偏移已对照宿主 IOUserClient::externalMethod 的访问
 * （scalarInputCount +0x28、structureInputSize +0x38、structureInputDescriptor +0x40、scalarOutputCount +0x50、
 *  structureOutputSize +0x60、structureOutputDescriptor +0x68） */
struct IOExternalMethodArguments {
	uint32_t version;                       /* 0x00 */
	uint32_t selector;                      /* 0x04 */
	uint32_t asyncWakePort;                 /* 0x08 */
	uint32_t pad0;
	uint64_t *asyncReference;               /* 0x10 */
	uint32_t asyncReferenceCount;           /* 0x18 */
	uint32_t pad1;
	const uint64_t *scalarInput;            /* 0x20 */
	uint32_t scalarInputCount;              /* 0x28 */
	uint32_t pad2;
	const void *structureInput;             /* 0x30 */
	uint32_t structureInputSize;            /* 0x38 */
	uint32_t pad3;
	void *structureInputDescriptor;         /* 0x40 */
	uint64_t *scalarOutput;                 /* 0x48 */
	uint32_t scalarOutputCount;             /* 0x50 */
	uint32_t pad4;
	void *structureOutput;                  /* 0x58 */
	uint32_t structureOutputSize;           /* 0x60 */
	uint32_t pad5;
	void *structureOutputDescriptor;        /* 0x68 */
	uint32_t structureOutputDescriptorSize; /* 0x70 */
};

_Static_assert(__builtin_offsetof(struct IOExternalMethodArguments, scalarInputCount) == 0x28, "args");
_Static_assert(__builtin_offsetof(struct IOExternalMethodArguments, structureOutput) == 0x58, "args");
_Static_assert(__builtin_offsetof(struct IOExternalMethodArguments, structureOutputSize) == 0x60, "args");

/* 跳板返回约定 */
#define PASS(v)  ((uint64_t)(uint32_t)(v))
#define RET(v)   ((1ULL << 32) | (uint64_t)(uint32_t)(v))

#define IOS_SEL      0x1000u                    /* 已是 iOS 编号 */
#define NONE         0xff
#define SEL_DIRTY_SETUP   0xa                   /* macOS shared：setup_dirty_ring */
#define SEL_DIRTY_PROCESS 0xb                   /* macOS shared：process_dirty_commands */
#define QUEUE_METHODS     6                     /* iOS IOAccelCommandQueue2 Dispatch[6]，macOS 同号 */

/* macOS IOAccelDevice2::sDeviceMethods -> iOS IOExternalMethod[8]（3 get_surface_info、4 set_stereo 没有） */
static const uint8_t device_map[] = { 0, 1, 2, NONE, NONE, 3, 4, 5, 6, 7 };
/* macOS IOAccelSharedUserClient2::sSharedMethods -> iOS IOExternalMethod[15]
 * （5 get_surface_info、6 get_resource_info、0x10 disconnect_peer、0x12 get_resource_offset 没有；0xa/0xb 本文件实现） */
static const uint8_t shared_map[] = { 0, 1, 2, 3, 4, NONE, NONE, 5, 6, 7, NONE, NONE, 8, 9, 0xa, 0xb, NONE, 0xc, NONE, 0xd, 0xe };

/* ---- 脏区环 ---- */
#define RING_ENTRIES 256u                       /* 2 的幂 */
#define RING_ENTRY   16u
#define RING_PROD    0x40u                      /* 映射内偏移：hdr 0、producer 0x40、环 0x80 */
#define RING_BASE    0x80u
#define RING_ALLOC   0x2000u
#define RING_SLOTS   128u

struct ring_slot {
	void *client;
	task_t task;
	uint64_t base;                          /* 用户地址；0 = 空位 */
	uint64_t stamp;                         /* 最近使用时刻：满了淘汰最久没用的（死进程的环不再被访问） */
};

struct iogpu_state {
	lck_mtx_t *mtx;
	uint64_t clock;
	struct ring_slot slot[RING_SLOTS];
};

static struct iogpu_state *S;                  /* 唯一可写全局，启动钩子 kalloc */

void refract_iogpu_startup(void)
{
	struct iogpu_state *s;
	if (S != 0) {
		return;
	}
	s = kalloc_data(sizeof(*s), Z_WAITOK | Z_ZERO | Z_NOFAIL);
	s->mtx = lck_mtx_alloc_init(lck_grp_alloc_init("refract_iogpu", 0), 0);
	__atomic_store_n(&S, s, __ATOMIC_RELEASE);
}

/* 调用方持锁；找到就刷新使用时刻。victim 非空时顺便给出可覆盖的位（同键优先，其次空位/最久没用） */
static struct ring_slot *ring_find(struct iogpu_state *s, void *client, task_t task, struct ring_slot **victim)
{
	struct ring_slot *e, *old = &s->slot[0];
	uint32_t i;
	for (i = 0; i < RING_SLOTS; i++) {
		e = &s->slot[i];
		if (e->base != 0 && e->client == client && e->task == task) {
			e->stamp = ++s->clock;
			if (victim != 0) {
				*victim = e;
			}
			return e;
		}
		if (e->stamp < old->stamp) {
			old = e;                    /* 空位 stamp 为 0，自然最先选中 */
		}
	}
	if (victim != 0) {
		*victim = old;
	}
	return 0;
}

/* macOS 0xa：无输入，结构输出 0x18 字节 {hdr, prod, ring} */
static IOReturn dirty_setup(void *client, struct IOExternalMethodArguments *args)
{
	struct iogpu_state *s = __atomic_load_n(&S, __ATOMIC_ACQUIRE);
	task_t task = current_task();
	struct ring_slot *e;
	uint64_t base = 0, *out;
	uint32_t hdr[2];
	IOReturn ret = kIOReturnSuccess;

	if (s == 0) {
		return kIOReturnNotReady;
	}
	if (args->structureOutput == 0 || args->structureOutputSize < 3 * sizeof(uint64_t)) {
		return kIOReturnBadArgument;
	}
	/* 每次都新分配：同一 (client, task) 指针对可能是释放后复用的新实例，旧地址不可信；
	 * 正常一个 shared 连接只建一次环，重复调用只漏掉旧环（随 task 退出回收） */
	lck_mtx_lock(s->mtx);
	(void)ring_find(s, client, task, &e);
	if (mach_vm_allocate_external(get_task_map(task), &base, RING_ALLOC, VM_FLAGS_ANYWHERE) != 0) {
		ret = kIOReturnNoMemory;
	} else {
		/* 新分配的页全零：consumer = producer = 0，只需写项数 */
		hdr[0] = 0;
		hdr[1] = RING_ENTRIES;
		if (copyout(hdr, base, sizeof(hdr)) != 0) {
			ret = kIOReturnNoMemory;
		} else {
			e->client = client;
			e->task = task;
			e->base = base;
			e->stamp = ++s->clock;
		}
	}
	lck_mtx_unlock(s->mtx);
	if (ret != kIOReturnSuccess) {
		return ret;
	}
	out = args->structureOutput;
	out[0] = base;
	out[1] = base + RING_PROD;
	out[2] = base + RING_BASE;
	args->structureOutputSize = 3 * sizeof(uint64_t);
	return kIOReturnSuccess;
}

/* macOS 0xb：无参数；统一内存无回写，consumer 追到 producer */
static IOReturn dirty_process(void *client)
{
	struct iogpu_state *s = __atomic_load_n(&S, __ATOMIC_ACQUIRE);
	struct ring_slot *e;
	uint64_t base = 0;
	uint32_t prod;

	if (s == 0) {
		return kIOReturnNotReady;
	}
	lck_mtx_lock(s->mtx);
	e = ring_find(s, client, current_task(), 0);
	if (e != 0) {
		base = e->base;
	}
	lck_mtx_unlock(s->mtx);
	if (base == 0) {
		/* 环的记录被淘汰（之后又有 RING_SLOTS 个连接建了环）或没建过。必须报错：用户态见到成功而 consumer
		 * 没动，会原地无限重试（WindowServer 主线程死循环，画面冻结）；见到失败则自己把 producer 退回
		 * consumer 并丢弃这些项，对统一内存正好无害。 */
		return kIOReturnNotReady;
	}
	if (copyin(base + RING_PROD, &prod, sizeof(prod)) != 0 || copyout(&prod, base, sizeof(prod)) != 0) {
		return kIOReturnBadArgument;
	}
	return kIOReturnSuccess;
}

/* ---- 挂钩入口 ---- */

/* IOGraphicsAccelerator2::newUserClient(this, task, securityID, type, IOUserClient **handler) */
uint64_t refract_iogpu_newuc(void *accel, void *task, void *security, uint32_t type, void **handler)
{
	(void)accel;
	(void)task;
	(void)security;
	if (type == 5) {
		return PASS(1);
	}
	if (type == 6) {
		return PASS(2);
	}
	if (type == 8) {
		return PASS(4);
	}
	if (handler != 0) {
		*handler = 0;
	}
	return RET(kIOReturnUnsupported);
}

/* AGXDevice::getTargetAndMethodForIndex(this, IOService **target, UInt32 index)：返回 NULL = 不支持 */
uint64_t refract_iogpu_dev(void *client, void **target, uint32_t index)
{
	(void)client;
	(void)target;
	if (index >= IOS_SEL) {
		return PASS(index - IOS_SEL);
	}
	if (index < sizeof(device_map) && device_map[index] != NONE) {
		return PASS(device_map[index]);
	}
	return RET(0);
}

/* AGXSharedUserClient::externalMethod(this, selector, args, dispatch, target, reference) */
uint64_t refract_iogpu_shared(void *client, uint32_t selector, struct IOExternalMethodArguments *args)
{
	uint32_t sel;
	if (selector >= IOS_SEL) {
		sel = selector - IOS_SEL;
	} else if (selector == SEL_DIRTY_SETUP) {
		return RET(dirty_setup(client, args));
	} else if (selector == SEL_DIRTY_PROCESS) {
		return RET(dirty_process(client));
	} else if (selector < sizeof(shared_map) && shared_map[selector] != NONE) {
		sel = shared_map[selector];
	} else {
		return RET(kIOReturnUnsupported);
	}
	args->selector = sel;
	return PASS(sel);
}

/* AGXCommandQueue::externalMethod(this, selector, args, dispatch, target, reference) */
uint64_t refract_iogpu_queue(void *client, uint32_t selector, struct IOExternalMethodArguments *args)
{
	uint32_t sel;
	(void)client;
	if (selector >= IOS_SEL) {
		sel = selector - IOS_SEL;
	} else if (selector < QUEUE_METHODS) {
		sel = selector;
	} else {
		return RET(kIOReturnUnsupported);
	}
	args->selector = sel;
	return PASS(sel);
}
