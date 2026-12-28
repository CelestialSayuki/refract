/* 13～15 的 mesa_transport.c 共用：类型、错误码、传输状态和内核函数。 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long u64;
typedef int i32;
typedef short i16;

#define MESA_DATA __attribute__((section("__TEXT,__text"), aligned(4)))
#include "mesa_commands.h"

enum { IDLE, DIRECT_REPLY, SENDING, RECEIVING, COMPLETE };
enum { PHASE = 255, OWNED = 256 };
#define BAD_ARGUMENT ((i32)0xe00002c2)
#define UNSUPPORTED ((i32)0xe00002c7)
#define OFFLINE ((i32)0xe00002c9)
#define NO_MEMORY ((i32)0xe00002bd)
#define INVALID_REPLY 22
#define CHUNK 0x1000
#define MAX_TRANSFER 0x4b000
#define COOKIE_CONTEXT 0x80000000U
#define COOKIE_QUERY 0x40000000U

/* The existing GenericTransfer state occupies +0x80..+0xaf on 14.8; +0xb0 retains its owner.
 * iOS 13.7's AppleBiometricSEP state is 0x28 bytes, so its build drops the two unused words. */
typedef struct {
    u8 *data;
    u64 total, offset;
    u16 sequence, command;
#ifndef MESA_COMPACT_STATE
    u32 requested;
#endif
    i32 status;
    u32 flags;
    u32 wire;
#ifndef MESA_COMPACT_STATE
    u32 reserved;
#endif
} Transfer;
#ifdef MESA_COMPACT_STATE
_Static_assert(sizeof(Transfer) == 0x28, "AppleBiometricSEP state size");
#else
_Static_assert(sizeof(Transfer) == 0x30, "GenericTransfer state size");
#endif

extern void *mesa_get_endpoint(void *);
extern i32 mesa_lock(void *, u32);
extern void mesa_unlock(void *);
extern i32 mesa_wait(void *, u32);
extern void mesa_wake(void *);
extern void *mesa_alloc(u64);
extern void mesa_free(void *, u64);
extern void mesa_copy(void *, const void *, u64);
extern void mesa_zero(void *, int, u64);
extern void mesa_log(const char *, ...);

static const char log_format[] MESA_DATA = "Mesa12 cmd=%#x type=%#x ret=%#x in=%lu out=%lu\n";
