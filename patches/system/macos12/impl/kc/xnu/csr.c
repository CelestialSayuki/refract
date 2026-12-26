/*
 * csrctl（系统调用 483）：iOS 内核没编 CONFIG_CSR，这一项返回 ENOSYS，macOS 用户态的 csr_check 因此一律
 * 视为 SIP 开启；而移植进来的 macOS kext 走的 csr_check 桩（kextport/shims.py）视为关闭。两边不一致时
 * launchd 认定 SIP 开启、用 rootless_check_trusted 核验服务 plist，macOS Sandbox 却不做 rootless 保护，
 * 于是所有系统服务都被当成非系统服务（不能认领特殊端口/事件流，notifyd 起不来）。
 * 这里按 xnu bsd/kern/kern_csr.c 的 syscall_csrctl 实现，活动配置与 kext 桩同为 CSR_CONFIG：
 * 放开除 APPLE_INTERNAL（0x10）以外的全部：那一位让 mobileassetd、securityd、appstored 等把系统当成苹果内部版
 * （mobileassetd 因此去内部服务器取资源目录）。
 */
typedef unsigned int uint32_t;
typedef unsigned long long user_addr_t;
typedef struct proc *proc_t;

#define CSR_CONFIG 0xfefu
#define CSR_SYSCALL_CHECK 0
#define CSR_SYSCALL_GET_ACTIVE_CONFIG 1
#define EPERM 1
#define EINVAL 22
#define ENOTSUP 45

extern int copyin(user_addr_t, void *, unsigned long);
extern int copyout(const void *, user_addr_t, unsigned long);

struct csrctl_args {
	uint32_t op;
	char op_pad[4];
	user_addr_t useraddr;
	user_addr_t usersize;
};

int refract_csrctl(proc_t p, struct csrctl_args *uap, int *retval)
{
	uint32_t config = 0;
	int error;
	(void)p;
	(void)retval;
	if (uap->useraddr == 0 || uap->usersize != sizeof(config)) {
		return EINVAL;
	}
	switch (uap->op) {
	case CSR_SYSCALL_CHECK:
		error = copyin(uap->useraddr, &config, sizeof(config));
		if (error == 0 && (config & ~CSR_CONFIG) != 0) {
			error = EPERM;
		}
		return error;
	case CSR_SYSCALL_GET_ACTIVE_CONFIG:
		config = CSR_CONFIG;
		return copyout(&config, uap->useraddr, sizeof(config));
	default:
		return ENOTSUP;
	}
}
