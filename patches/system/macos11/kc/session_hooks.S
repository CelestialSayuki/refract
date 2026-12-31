// 审计会话的内核挂钩（宿主 xnu-7195）。寄存器由设备层 kc_sites 的 SESSION["defines"] 给出。
// hk_<名>_orig 处填回被换掉的那条指令（REPLAY 类），hk_<名>_back 处填跳回宿主的分支。
.text
.p2align 2

.macro ORIG name
.globl _hk_\name\()_orig
_hk_\name\()_orig:
    nop
.endm
.macro BACK name
.globl _hk_\name\()_back
_hk_\name\()_back:
    nop
.endm

// 新凭据带上模型的 cr_audit 并加会话引用；宿主没编 CONFIG_AUDIT，固定写默认会话。
// 模型为空（宿主只 bzero）时用默认会话。11.6 的 kauth_cred_create 不加引用而 free 总是减，这里补齐。
// 三处里 x0 都是新凭据，且另存在 \keep
.macro CRED name, keep, model:vararg
.globl _hk_\name
_hk_\name:
    ldp x8, x9, [\model]
    cbnz x8, 1f
    adrp x8, audit_default_se
    add x8, x8, :lo12:audit_default_se
    mov x9, xzr
1:  stp x8, x9, [x0, #0x80]
    mov x0, x8
    bl refract_audit_cred_ref
    mov x0, \keep
    BACK \name
.endm

CRED cred_create, CREATE_NEW, CREATE_MODEL
CRED cred_dup1, DUP1_NEW, DUP1_MODEL
CRED cred_dup2, DUP2_NEW, DUP2_MODEL

// 凭据释放（7195 把 kauth_cred_free 内联了三份），都在放开哈希锁之后；重放的那条重新写 x0
.macro CALL name, reg, func
.globl _hk_\name
_hk_\name:
    mov x0, \reg
    bl \func
    ORIG \name
    BACK \name
.endm

CALL cred_free1, FREE1_CRED, refract_audit_cred_unref
CALL cred_free2, FREE2_CRED, refract_audit_cred_unref
CALL cred_free3, FREE3_CRED, refract_audit_cred_unref
CALL procnew, FORK_CHILD, refract_audit_procnew
CALL reap, REAP_CHILD, refract_audit_procexit
CALL startup, xzr, refract_session_startup

// forkproc_free(p) 入口
.globl _hk_forkfree
_hk_forkfree:
    stp x0, x30, [sp, #-0x10]!
    bl refract_audit_procexit
    ldp x0, x30, [sp], #0x10
    ORIG forkfree
    BACK forkfree

// ipc_kobject_notify 的 no-senders 分支：会话端口（33）放掉端口持有的会话引用
.globl _hk_nosenders
_hk_nosenders:
    ldr w8, [NOTIFY_PORT]
    and w9, w8, #0x3ff
    cmp w9, #33
    b.ne 1f
    mov x0, NOTIFY_PORT
    mov w1, wzr
    bl audit_session_no_senders
.globl _hk_nosenders_done
_hk_nosenders_done:
    nop                                 // b 返回 TRUE
1:  ORIG nosenders
    BACK nosenders

// posix_spawn 端口动作：类型 2（PSPA_AU_SESSION）→ audit_session_spawnjoin，端口由它消耗
.globl _hk_spawn
_hk_spawn:
    ldur w8, [SPAWN_ACTION]
    cmp w8, #2
    b.ne 1f
    ldr x0, [SPAWN_TASK]
    ldur x1, [SPAWN_PORT]
    bl refract_audit_spawnjoin
    ldr x11, [SPAWN_ACTIONS]
    cbnz w0, 2f
.globl _hk_spawn_next
_hk_spawn_next:
    nop                                 // b 下一个端口动作
.globl _hk_spawn_fail
2:
_hk_spawn_fail:
    nop                                 // b 出错收尾（EINVAL）
1:  ORIG spawn
    BACK spawn
