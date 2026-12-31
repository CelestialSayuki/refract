/*
 * macOS 11.6 的 IOSurface / IOMobileFramebuffer / IOAccelerator 框架 -> iOS 14.8 内核（A7，AGXG3）协议翻译。
 * 每个 refract_x 顶替宿主函数入口，orig_x（mac_graphics.S）重放被替换的那条指令后回到原函数。
 *
 * 与 macos12/kc/xnu/iogpu_compat.c 的区别：
 *   - A7 驱动（iOS 12 的 AGXMetalA7）直发的私有选择子是 device 0x9/0xb（getDriverInfo）、shared 0xb/0xc，不是 A8X 的那几个；
 *     用户态那 24 处要改成 +0x1000（装显卡驱动时做）。
 *   - 不要可写数据：脏区环的 consumer 与 producer 指向同一个字，用户态看环永远是空的，不需要内核记账和回收。
 */
typedef unsigned char uint8_t;
typedef unsigned int uint32_t;
typedef unsigned long long uint64_t;
typedef int IOReturn;

#define kIOReturnNoMemory    ((IOReturn)0xE00002BD)
#define kIOReturnBadArgument ((IOReturn)0xE00002C2)
#define kIOReturnUnsupported ((IOReturn)0xE00002C7)

/* xnu-7195 IOExternalMethodArguments，只列用到的 */
struct args {
	uint32_t version, selector;             /* 0x00 */
	uint8_t pad0[0x18];
	const uint64_t *scalarInput;            /* 0x20 */
	uint32_t scalarInputCount;              /* 0x28 */
	uint8_t pad1[0x2c];
	uint64_t *structureOutput;              /* 0x58 */
	uint32_t structureOutputSize;           /* 0x60 */
};
_Static_assert(__builtin_offsetof(struct args, scalarInput) == 0x20, "args");
_Static_assert(__builtin_offsetof(struct args, structureOutput) == 0x58, "args");
_Static_assert(__builtin_offsetof(struct args, structureOutputSize) == 0x60, "args");

extern int copyout(const void *, uint64_t, unsigned long);
extern void *current_task(void);
extern void *get_task_map(void *);
extern int mach_vm_allocate_external(void *, uint64_t *, uint64_t, int);

/* ---- IOSurfaceRootUserClient ---- */

/* 选择子 0（创建）：14 多一个标量，父 surface 的 ID；macOS 11 不传，当 0（没有父）。表项的标量个数同时放宽 */
extern IOReturn orig_surf_create(void *client, void *ref, struct args *args);
IOReturn refract_surf_create(void *client, void *ref, struct args *args)
{
	static const uint64_t no_parent = 0;
	const uint64_t *in = args->scalarInput;
	IOReturn ret;
	if (args->scalarInputCount > 1) {
		return kIOReturnBadArgument;
	}
	if (args->scalarInputCount == 0) {
		args->scalarInput = &no_parent;
	}
	ret = orig_surf_create(client, ref, args);
	args->scalarInput = in;
	return ret;
}

/* 选择子 0x2d（detach mode code，4 个标量）在 14 是 0x2b */
extern IOReturn orig_surf_method(void *client, uint32_t sel, struct args *args, void *d, void *t, void *r);
IOReturn refract_surf_method(void *client, uint32_t sel, struct args *args, void *d, void *t, void *r)
{
	if (sel == 0x2d) {
		args->selector = sel = 0x2b;
	}
	return orig_surf_method(client, sel, args, d, t, r);
}

/* ---- IOMobileFramebuffer ---- */

#define MAC_SWAP 0x274u
#define IOS_SWAP 0x280u

/* swap 记录：macOS 在 0x40 多 16 字节（SwapDebugInfo），iOS 尾部多 28 字节。输入缓冲只有 0x274，所以拷到栈上改 */
extern uint64_t orig_swap(void *client, const uint8_t *rec, uint32_t size);
uint64_t refract_swap(void *client, const uint8_t *rec, uint32_t size)
{
	uint8_t ios[IOS_SWAP] __attribute__((aligned(16)));
	uint32_t i;
	if (size != MAC_SWAP || rec == 0) {
		return orig_swap(client, rec, size);
	}
	for (i = 0; i < IOS_SWAP; i++) {
		uint32_t from = i < 0x40 ? i : i + 0x10;
		ios[i] = from < MAC_SWAP ? rec[from] : 0;
	}
	return orig_swap(client, ios, IOS_SWAP);
}

/* CoreAnimation 设 personality 里发布的那唯一内屏模式：空操作。iOS 的实现只管外接输出，失败 CA 会放弃这块屏 */
extern IOReturn orig_set_mode(void *fb, uint32_t color, uint32_t timing);
IOReturn refract_set_mode(void *fb, uint32_t color, uint32_t timing)
{
	return color == COLOR_ID && timing == TIMING_ID ? 0 : orig_set_mode(fb, color, timing);
}

/* ---- IOAccelerator ---- */

#define IOS_SEL 0x1000u                         /* 加了它的是驱动直发的 iOS 编号 */
#define NONE    0xff

/* macOS 5 device / 6 shared / 8 command queue -> iOS 1 / 2 / 4；其余编号两边撞车，不放行 */
extern IOReturn orig_newuc(void *accel, void *task, void *security, uint32_t type, void **handler);
IOReturn refract_newuc(void *accel, void *task, void *security, uint32_t type, void **handler)
{
	type = type == 5 ? 1 : type == 6 ? 2 : type == 8 ? 4 : 0;
	if (type == 0) {
		if (handler != 0) {
			*handler = 0;
		}
		return kIOReturnUnsupported;
	}
	return orig_newuc(accel, task, security, type, handler);
}

/* AGXDevice::getTargetAndMethodForIndex：返回 NULL = 不支持 */
extern void *orig_dev(void *client, void **target, uint32_t index);
void *refract_dev(void *client, void **target, uint32_t index)
{
	static const uint8_t map[] = { 0, 1, 2, NONE, NONE, 3, 4, 5, 6, 7 };
	if (index == IOS_SEL + 9 || index == IOS_SEL + 0xb) {
		return orig_dev(client, target, index - IOS_SEL);
	}
	if (index >= sizeof(map) || map[index] == NONE) {
		return 0;
	}
	return orig_dev(client, target, map[index]);
}

/* 脏区环 0xa：输出 {consumer/项数, producer, 环}。只有 A7 统一内存能这样做：没有要回写的东西 */
#define RING_ENTRIES 256u
#define RING_BASE    0x80u
static IOReturn dirty_setup(struct args *args)
{
	uint32_t header[2] = { 0, RING_ENTRIES };
	uint64_t base = 0, *out = args->structureOutput;
	if (out == 0 || args->structureOutputSize < 3 * sizeof(*out)) {
		return kIOReturnBadArgument;
	}
	if (mach_vm_allocate_external(get_task_map(current_task()), &base, RING_BASE + RING_ENTRIES * 16, 1 /* ANYWHERE */) != 0 ||
	    copyout(header, base, sizeof(header)) != 0) {
		return kIOReturnNoMemory;
	}
	out[0] = out[1] = base;
	out[2] = base + RING_BASE;
	args->structureOutputSize = 3 * sizeof(*out);
	return 0;
}

/* AGXSharedUserClient::externalMethod。AGX 自己占了 iOS 编号 0xb、0xc，盖住基类的同号方法：
 *   macOS 0x11（批量 purgeable，基类 0xc）直接进基类的 externalMethod；
 *   macOS 0xf（内存统计，基类 0xb）走旧式方法表，绕不过去，报不支持（只有诊断工具用）。 */
extern IOReturn orig_shared(void *client, uint32_t sel, struct args *args, void *d, void *t, void *r);
extern IOReturn base_shared(void *client, uint32_t sel, struct args *args, void *d, void *t, void *r);
IOReturn refract_shared(void *client, uint32_t sel, struct args *args, void *d, void *t, void *r)
{
	static const uint8_t map[] = { 0, 1, 2, 3, 4, NONE, NONE, 5, 6, 7, NONE, NONE, 8, 9, 0xa, NONE, NONE, NONE, NONE, 0xd };
	if (sel == 0xa) {
		return dirty_setup(args);
	}
	if (sel == 0xb) {
		return 0;
	}
	if (sel == 0x11) {
		args->selector = 0xc;
		return base_shared(client, 0xc, args, d, t, r);
	}
	if (sel == IOS_SEL + 0xb || sel == IOS_SEL + 0xc) {
		sel -= IOS_SEL;
	} else if (sel < sizeof(map) && map[sel] != NONE) {
		sel = map[sel];
	} else {
		return kIOReturnUnsupported;
	}
	args->selector = sel;
	return orig_shared(client, sel, args, d, t, r);
}
/* command queue 的 0..5 两边同号，不用挂 */
