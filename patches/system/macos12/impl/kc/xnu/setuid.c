/*
 * setuid/setgid 可执行文件：移植自 xnu bsd/kern/kern_exec.c exec_handle_sugid 里 CONFIG_SETUID 那段。
 * iOS 内核没编 CONFIG_SETUID，VSUID/VSGID 判定、P_SUGID、端口重置、svuid/svgid 都还在，
 * 只缺把 euid/egid 换成文件属主这一步；挂在 handle_mac_transition 标号处（三条入口），
 * 宿主回移的 proc_update_label 是 (p, setugid, block)，block 返回派生出的凭据。
 * mount 强制 MNT_NOSUID（SECURE_KERNEL && !CONFIG_MNT_SUID）由构建脚本按字改掉。
 */
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef struct proc *proc_t;
typedef struct ucred *kauth_cred_t;

#define VSUID 0x800
#define VSGID 0x400
#define KAUTH_UID_NONE ((uint32_t)-101)
#define KAUTH_GID_NONE ((uint32_t)-101)

extern kauth_cred_t kauth_cred_setresuid(kauth_cred_t, uint32_t, uint32_t, uint32_t, uint32_t);
extern kauth_cred_t kauth_cred_setresgid(kauth_cred_t, uint32_t, uint32_t, uint32_t);
extern int kauth_cred_proc_update(proc_t, int, void *);

struct id_block {
	void *isa;
	int flags;
	int reserved;
	kauth_cred_t (*invoke)(struct id_block *, kauth_cred_t);
	const void *descriptor;
	uint32_t id;
};

static kauth_cred_t setuid_invoke(struct id_block *b, kauth_cred_t cur)
{
	return kauth_cred_setresuid(cur, KAUTH_UID_NONE, b->id, b->id, KAUTH_UID_NONE);
}

static kauth_cred_t setgid_invoke(struct id_block *b, kauth_cred_t cur)
{
	return kauth_cred_setresgid(cur, KAUTH_GID_NONE, b->id, b->id);
}

static void update(proc_t p, kauth_cred_t (*invoke)(struct id_block *, kauth_cred_t), uint32_t id)
{
	struct id_block b = {0};
	b.invoke = invoke;
	b.id = id;
	kauth_cred_proc_update(p, 0, &b);
}

/* va 是 imgp->ip_origvattr */
void refract_exec_setuid(proc_t p, const char *va)
{
	uint16_t mode = *(const uint16_t *)(va + VA_MODE);
	if (mode & VSUID) {
		update(p, setuid_invoke, *(const uint32_t *)(va + VA_UID));
	}
	if (mode & VSGID) {
		update(p, setgid_invoke, *(const uint32_t *)(va + VA_GID));
	}
}
