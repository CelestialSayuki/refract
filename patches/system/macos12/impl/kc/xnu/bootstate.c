/*
 * 让 panic 日志能被原厂启动链落盘：开机时清掉"本次是远程（DFU）启动"的标记。
 *
 * 系留启动都从 SecureROM DFU 进来，LLB 开机时看到 GPIO 107 是 DFU 留下的输入配置，就在启动状态寄存器
 * 置 Remote 位。该寄存器只在上电/深睡时清（LLB 靠它的 bit0 判冷启动），看门狗热复位不清，LLB 也只置不清。
 * GPIO 107 本身开机后会被 PCIe 驱动（function-debug_gpio）重新配置，清它没用；热复位后 GPIO 回默认，
 * 原生设备 panic 后也不会判 Remote，所以只需清状态寄存器那一位。于是内核 panic 后原厂 LLB + NAND iBoot 仍判 Remote，
 * 跳过 panic 提取（远程启动按设计由主机收日志），PMU key4=0xe0 没被消费，iBoot 自己断言
 * main.c:964 挂掉，日志随后被清零。正常的苹果设备从不走 DFU，不存在这个状态。
 * 2026-12-16 实测：清掉 Remote 位（当时 GPIO 也清了）后主动 panic，NAND iBoot 判 Local、原版提取写进 PANICLOG 并复位，
 * 下次开机 DumpPanic 生成 panic-full-*.panic。
 *
 * 另有调试节点（root 可写）：
 *   kern.refract_boot_scratch  启动状态寄存器（bit6=已锁存，bit5=Remote boot），root 可写
 *   kern.refract_boot_flag     与之相邻的内核 panic 标志寄存器，只读
 *   kern.refract_boot_gpio     LLB 用来判 Remote 的那只 GPIO 的配置寄存器，root 可写
 *   kern.refract_panic         root 写非 0 即 panic（走正常的看门狗复位路径）
 * 设备层没给地址时整个文件不注册任何节点。
 */
typedef unsigned int uint32_t;
typedef unsigned long size_t;
typedef unsigned long uintptr_t;

#if defined(BOOTSTATE_SCRATCH_PA) && defined(BOOTSTATE_FLAG_PA) && defined(BOOTSTATE_GPIO_PA) && \
    defined(BOOTSTATE_SCRATCH_CLEAR)

struct sysctl_oid_list;
struct sysctl_req;
struct sysctl_oid {
	struct sysctl_oid_list *oid_parent;
	void *oid_link;
	int oid_number;
	int oid_kind;
	void *oid_arg1;
	int oid_arg2;
	const char *oid_name;
	int (*oid_handler)(struct sysctl_oid *, void *, int, struct sysctl_req *);
	const char *oid_fmt;
	const char *oid_descr;
	int oid_version;
	int oid_refcnt;
};

#define CTLTYPE_INT     2
#define CTLFLAG_RD      0x80000000u
#define CTLFLAG_WR      0x40000000u
#define CTLFLAG_LOCKED  0x00800000u
#define CTLFLAG_OID2    0x00400000u
#define OID_AUTO        (-1)
#define Z_WAITOK_ZERO   4

extern struct sysctl_oid_list sysctl__kern_children;
extern void sysctl_register_oid(struct sysctl_oid *);
extern int sysctl_handle_int(struct sysctl_oid *, void *, int, struct sysctl_req *);
extern void *kalloc_data(size_t, int);
extern uintptr_t ml_io_map(uintptr_t, size_t);
extern void panic(const char *, ...);

struct req_head {
	void *p;
	int lock;
	unsigned long long oldptr;
	size_t oldlen;
	size_t oldidx;
	void *oldfunc;
	unsigned long long newptr;
};

struct bs_state {
	struct sysctl_oid oid[4];
	uintptr_t pmgr, gpio;
	int panic;
};
static struct bs_state *BS;

static volatile uint32_t *reg(int which)
{
	if (which == 0) {
		return (volatile uint32_t *)(BS->pmgr + (BOOTSTATE_SCRATCH_PA & 0xfff));
	}
	if (which == 1) {
		return (volatile uint32_t *)(BS->pmgr + (BOOTSTATE_FLAG_PA & 0xfff));
	}
	return (volatile uint32_t *)(BS->gpio + (BOOTSTATE_GPIO_PA & 0xfff));
}

static int handle_reg(struct sysctl_oid *oidp, void *arg1, int arg2, struct sysctl_req *req)
{
	(void)arg1;
	int v = (int)*reg(arg2);
	int err = sysctl_handle_int(oidp, &v, 0, req);
	if (err == 0 && ((struct req_head *)req)->newptr != 0 && (oidp->oid_kind & CTLFLAG_WR)) {
		*reg(arg2) = (uint32_t)v;
	}
	return err;
}

static int handle_panic(struct sysctl_oid *oidp, void *arg1, int arg2, struct sysctl_req *req)
{
	int err = sysctl_handle_int(oidp, arg1, arg2, req);
	if (err == 0 && ((struct req_head *)req)->newptr != 0 && BS->panic != 0) {
		panic("refract: requested test panic");
	}
	return err;
}

static void add(int i, const char *name, uint32_t access, void *arg1, int arg2,
    int (*handler)(struct sysctl_oid *, void *, int, struct sysctl_req *))
{
	struct sysctl_oid *o = &BS->oid[i];
	o->oid_parent = &sysctl__kern_children;
	o->oid_number = OID_AUTO;
	o->oid_kind = (int)(CTLTYPE_INT | access | CTLFLAG_OID2 | CTLFLAG_LOCKED);
	o->oid_arg1 = arg1;
	o->oid_arg2 = arg2;
	o->oid_name = name;
	o->oid_handler = handler;
	o->oid_fmt = "I";
	o->oid_descr = "";
	o->oid_version = 1;
	sysctl_register_oid(o);
}

void refract_bootstate_startup(void)
{
	if (BS != 0) {
		return;
	}
	BS = kalloc_data(sizeof(*BS), Z_WAITOK_ZERO);
	if (BS == 0) {
		return;
	}
	BS->pmgr = ml_io_map(BOOTSTATE_SCRATCH_PA & ~0xfffull, 0x1000);
	BS->gpio = ml_io_map(BOOTSTATE_GPIO_PA & ~0xfffull, 0x1000);
	if (BS->pmgr == 0 || BS->gpio == 0) {
		return;
	}
	*reg(0) &= ~(uint32_t)BOOTSTATE_SCRATCH_CLEAR;
	add(0, "refract_boot_scratch", CTLFLAG_RD | CTLFLAG_WR, 0, 0, handle_reg);
	add(1, "refract_boot_flag", CTLFLAG_RD, 0, 1, handle_reg);
	add(2, "refract_boot_gpio", CTLFLAG_RD | CTLFLAG_WR, 0, 2, handle_reg);
	add(3, "refract_panic", CTLFLAG_RD | CTLFLAG_WR, &BS->panic, 0, handle_panic);
}

#else

void refract_bootstate_startup(void)
{
}

#endif
