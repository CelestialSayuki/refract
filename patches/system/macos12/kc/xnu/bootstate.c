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
 * 设备层没给地址时什么都不做。
 */
typedef unsigned int uint32_t;
typedef unsigned long size_t;
typedef unsigned long uintptr_t;

extern uintptr_t ml_io_map(uintptr_t, size_t);

void refract_bootstate_startup(void)
{
#if defined(BOOTSTATE_SCRATCH_PA) && defined(BOOTSTATE_SCRATCH_CLEAR)
	uintptr_t page = ml_io_map(BOOTSTATE_SCRATCH_PA & ~0xfffull, 0x1000);
	if (page != 0) {
		*(volatile uint32_t *)(page + (BOOTSTATE_SCRATCH_PA & 0xfff)) &= ~(uint32_t)BOOTSTATE_SCRATCH_CLEAR;
	}
#endif
}
