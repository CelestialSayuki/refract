/*
 * sendfile（系统调用 337）：iOS 内核没编 SENDFILE，这一项是 nosys（ENOSYS）。
 * 按 xnu-8020 bsd/kern/uipc_syscalls.c 的 sendfile 实现：参数检查顺序与错误码、hdtr 头尾（照 xnu 走
 * writev_nocancel）、*nbytes 为 0 时发到文件尾、文件大小取一次快照、出参写已发送字节数（含头尾，出错也写）都同 xnu。
 * 文件数据不走 xnu 的 mbuf 散布读 + pru_send：改成内核临时缓冲，fo_read（与 xnu 同一个 vn_read，FOF_OFFSET，
 * 上下文凭据取 fg_cred）读出，再用 sosend 发出（sosend 自己处理 sblock、可写空间、SS_NBIO、
 * SS_CANTSENDMORE/so_error、socket 过滤器与 MAC 检查）。
 * 宿主结构只碰 fileproc/fileglob 的三个字段（偏移见下，均由 read_nocancel/dofileread/fp_getfvp 的反汇编确认）。
 */
typedef unsigned char uint8_t;
typedef int int32_t;
typedef unsigned int uint32_t;
typedef long long int64_t;
typedef unsigned long long uint64_t;
typedef unsigned long size_t;
typedef long long off_t;
typedef long long user_ssize_t;
typedef unsigned long long user_addr_t;
typedef struct proc *proc_t;
typedef struct vnode *vnode_t;
typedef struct socket *socket_t;
typedef struct uio *uio_t;
typedef struct ucred *kauth_cred_t;
typedef struct thread *thread_t;
typedef struct fileproc fileproc_t;

#define EINTR        4
#define EBADF        9
#define EINVAL       22
#define EAGAIN       35
#define EWOULDBLOCK  EAGAIN
#define ENOTSUP      45
#define ENOBUFS      55
#define ENOTCONN     57
#define ERESTART     (-1)

#define FREAD        0x1
#define FOF_OFFSET   0x1
#define SOCK_STREAM  1
#define UIO_SYSSPACE 2
#define UIO_READ     0
#define UIO_WRITE    1
#define Z_WAITOK     0x0000

/* 每轮最多读/发 64KB（xnu 每轮上限 SFUIOBUFS 页、受 sbspace 约束；sosend 自己按发送缓冲区空间切分） */
#define SF_CHUNK     (64 * 1024)

/*
 * 宿主 fileproc/fileglob（xnu-8020 file_internal.h，A8X 无 PAC）：
 *   fileproc.fp_glob  +0x10   fp_getfvp: ldr x8,[fp,#0x10]; ldr x8,[x8,#0x38]（fg_data）
 *   fileglob.fg_flag  +0x10   read_nocancel: ldr x8,[fp,#0x10]; ldrb w8,[x8,#0x10]; tbnz w8,#0（FREAD）
 *   fileglob.fg_cred  +0x20   read_nocancel: ldr x9,[x9,#0x20] 存进 vfs_context.vc_ucred
 *   fileglob.fg_ops   +0x28   dofileread: ldr x8,[glob,#0x28]; ldr x8,[x8,#8]; blr x8（fo_read）
 */
#define FP_GLOB(fp)    (*(char **)((char *)(fp) + 0x10))
#define FG_FLAG(fg)    (*(uint32_t *)((fg) + 0x10))
#define FG_CRED(fg)    (*(kauth_cred_t *)((fg) + 0x20))
#define FG_OPS(fg)     (*(char **)((fg) + 0x28))
typedef int (*fo_rw_t)(fileproc_t *, uio_t, int, void *);
#define FO_READ(ops)   (*(fo_rw_t *)((ops) + 8))

struct vfs_context {            /* vfs_context_ucred: ldr x0,[x0,#8] */
	thread_t     vc_thread;
	kauth_cred_t vc_ucred;
};

/* KPI 结构 vnode_attr（sys/vnode.h），只用到前缀；整体按上限留足空间 */
#define VNODE_ATTR_va_data_size (1ULL << 4)
union vattr_buf {
	struct {
		uint64_t va_supported;
		uint64_t va_active;
		int      va_vaflags;
		int32_t  va_rdev;
		uint64_t va_nlink;
		uint64_t va_total_size;
		uint64_t va_total_alloc;
		uint64_t va_data_size;
	} va;
	uint64_t pad[96];               /* 768 字节，xnu-8020 的 struct vnode_attr 约 0x1e0 */
};

struct user64_sf_hdtr {
	uint64_t headers;
	int      hdr_cnt;
	int      hdr_pad;
	uint64_t trailers;
	int      trl_cnt;
	int      trl_pad;
};
struct user32_sf_hdtr {
	uint32_t headers;
	int      hdr_cnt;
	uint32_t trailers;
	int      trl_cnt;
};

struct sendfile_args {
	int fd;
	char fd_pad[4];
	int s;
	char s_pad[4];
	off_t offset;
	user_addr_t nbytes;
	user_addr_t hdtr;
	int flags;
	char flags_pad[4];
};

struct writev_nocancel_args {
	int fd;
	char fd_pad[4];
	user_addr_t iovp;
	int iovcnt;
	char iovcnt_pad[4];
};

extern int fp_getfvp(proc_t, int, fileproc_t **, vnode_t *);
extern int file_socket(int, socket_t *);
extern int file_drop(int);
extern int vnode_isreg(vnode_t);
extern int vnode_getattr(vnode_t, void *, void *);
extern void *vfs_context_current(void);
extern thread_t vfs_context_thread(void *);
extern int sock_gettype(socket_t, int *, int *, int *);
extern int sock_isconnected(socket_t);
extern int sosend(socket_t, void *, uio_t, void *, void *, int);
extern int proc_is64bit(proc_t);
extern int copyin(user_addr_t, void *, size_t);
extern int copyout(const void *, user_addr_t, size_t);
extern uio_t uio_create(int, off_t, int, int);
extern void uio_reset(uio_t, off_t, int, int);
extern int uio_addiov(uio_t, user_addr_t, user_addr_t);
extern user_ssize_t uio_resid(uio_t);
extern void uio_free(uio_t);
extern void *kalloc_data(size_t, int);
extern void kfree_data(void *, size_t);
/* 宿主未导出：sysent[412] 的 sy_call（writev_nocancel），见汇报 */
extern int writev_nocancel(proc_t, struct writev_nocancel_args *, user_ssize_t *);

static int
sf_writev(proc_t p, int s, user_addr_t iovp, int iovcnt, off_t *sbytes)
{
	struct writev_nocancel_args nuap;
	user_ssize_t n = 0;
	int error;

	__builtin_memset(&nuap, 0, sizeof(nuap));
	nuap.fd = s;
	nuap.iovp = iovp;
	nuap.iovcnt = iovcnt;
	error = writev_nocancel(p, &nuap, &n);
	if (error == 0) {
		*sbytes += n;
	}
	return error;
}

static int
vnode_size(vnode_t vp, off_t *sizep, void *ctx)
{
	union vattr_buf va;
	int error;

	__builtin_memset(&va, 0, sizeof(va));      /* VATTR_INIT */
	va.va.va_active = VNODE_ATTR_va_data_size;  /* VATTR_WANTED(va_data_size) */
	error = vnode_getattr(vp, &va, ctx);
	if (!error) {
		*sizep = (off_t)va.va.va_data_size;
	}
	return error;
}

int refract_sendfile(proc_t p, struct sendfile_args *uap, int *retval)
{
	fileproc_t *fp;
	vnode_t vp;
	socket_t so;
	struct vfs_context context;
	user_addr_t hd_headers = 0, hd_trailers = 0;
	int hd_hdr_cnt = 0, hd_trl_cnt = 0;
	off_t off, xfsize, nbytes = 0, sbytes = 0, file_size;
	uio_t auio = (uio_t)0;
	char *buf = (char *)0;
	int error, type = 0;

	(void)retval;
	if ((error = fp_getfvp(p, uap->fd, &fp, &vp))) {
		goto done;
	}
	if ((FG_FLAG(FP_GLOB(fp)) & FREAD) == 0) {
		error = EBADF;
		goto done1;
	}
	if (vnode_isreg(vp) == 0) {
		error = ENOTSUP;
		goto done1;
	}
	error = file_socket(uap->s, &so);
	if (error) {
		goto done1;
	}
	if (so == (socket_t)0) {
		error = EBADF;
		goto done2;
	}
	sock_gettype(so, (int *)0, &type, (int *)0);
	if (type != SOCK_STREAM) {
		error = EINVAL;
		goto done2;
	}
	if (!sock_isconnected(so)) {
		error = ENOTCONN;
		goto done2;
	}
	if (uap->offset < 0) {
		error = EINVAL;
		goto done2;
	}
	if (uap->nbytes == 0) {
		error = EINVAL;
		goto done2;
	}
	if (uap->flags != 0) {
		error = EINVAL;
		goto done2;
	}

	context.vc_thread = vfs_context_thread(vfs_context_current());
	context.vc_ucred = FG_CRED(FP_GLOB(fp));

	error = copyin(uap->nbytes, &nbytes, sizeof(off_t));
	if (error) {
		goto done2;
	}

	if (uap->hdtr != 0) {
		if (proc_is64bit(p)) {
			struct user64_sf_hdtr h;
			__builtin_memset(&h, 0, sizeof(h));
			error = copyin(uap->hdtr, &h, sizeof(h));
			hd_headers = h.headers;
			hd_hdr_cnt = h.hdr_cnt;
			hd_trailers = h.trailers;
			hd_trl_cnt = h.trl_cnt;
		} else {
			struct user32_sf_hdtr h;
			__builtin_memset(&h, 0, sizeof(h));
			error = copyin(uap->hdtr, &h, sizeof(h));
			hd_headers = h.headers;
			hd_hdr_cnt = h.hdr_cnt;
			hd_trailers = h.trailers;
			hd_trl_cnt = h.trl_cnt;
		}
		if (error) {
			goto done2;
		}
		if (hd_headers != 0) {
			error = sf_writev(p, uap->s, hd_headers, hd_hdr_cnt, &sbytes);
			if (error) {
				goto done2;
			}
		}
	}

	if ((error = vnode_size(vp, &file_size, vfs_context_current())) != 0) {
		goto done2;
	}

	buf = kalloc_data(SF_CHUNK, Z_WAITOK);
	auio = uio_create(1, 0, UIO_SYSSPACE, UIO_READ);
	if (buf == (char *)0 || auio == (uio_t)0) {
		error = ENOBUFS;
		goto done2;
	}

	for (off = uap->offset;; off += xfsize, sbytes += xfsize) {
		user_ssize_t got;

		/* 与 xnu 相同的截断顺序：本轮上限、调用方 nbytes（含已发头部）、文件尾快照 */
		xfsize = SF_CHUNK;
		if (nbytes && xfsize > (nbytes - sbytes)) {
			xfsize = nbytes - sbytes;
		}
		if (xfsize <= 0) {
			break;
		}
		if (off + xfsize > file_size) {
			xfsize = file_size - off;
		}
		if (xfsize <= 0) {
			break;
		}

		uio_reset(auio, off, UIO_SYSSPACE, UIO_READ);
		uio_addiov(auio, (user_addr_t)buf, (user_addr_t)xfsize);
		error = FO_READ(FG_OPS(FP_GLOB(fp)))(fp, auio, FOF_OFFSET, &context);
		if (error != 0) {
			if (uio_resid(auio) != xfsize && (error == ERESTART ||
			    error == EINTR || error == EWOULDBLOCK)) {
				error = 0;
			} else {
				goto done2;
			}
		}
		xfsize -= uio_resid(auio);
		if (xfsize == 0) {
			break;              /* EOF */
		}

		uio_reset(auio, 0, UIO_SYSSPACE, UIO_WRITE);
		uio_addiov(auio, (user_addr_t)buf, (user_addr_t)xfsize);
		error = sosend(so, (void *)0, auio, (void *)0, (void *)0, 0);
		got = xfsize - uio_resid(auio);         /* 过滤器吞掉（EJUSTRETURN）sosend 内部按已发处理 */
		if (error) {
			/* 非阻塞写满（EAGAIN）、被信号打断、EPIPE 等：已发出的部分照样计入 *nbytes */
			sbytes += got;
			goto done2;
		}
		xfsize = got;
	}

	if (uap->hdtr != 0 && hd_trailers != 0) {
		error = sf_writev(p, uap->s, hd_trailers, hd_trl_cnt, &sbytes);
		if (error) {
			goto done2;
		}
	}
done2:
	if (auio != (uio_t)0) {
		uio_free(auio);
	}
	if (buf != (char *)0) {
		kfree_data(buf, SF_CHUNK);
	}
	file_drop(uap->s);
done1:
	file_drop(uap->fd);
done:
	if (uap->nbytes != 0) {
		copyout(&sbytes, uap->nbytes, sizeof(off_t));
	}
	return error;
}
