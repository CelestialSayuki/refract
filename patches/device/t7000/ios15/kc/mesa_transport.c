/* Native 16H88 Mesa mailbox inside the guarded 19H422 GenericTransfer ABI. */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long u64;
typedef int i32;
typedef short i16;

#ifndef MESA_DATA
#define MESA_DATA __attribute__((section("__TEXT,__text"), aligned(4)))
#endif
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

/* 19H422 GT context: +0x80..+0xb7; owner at +0xb8 MUST remain intact.
 * Our state uses only +0x80..+0xaf; constructor/native ABI are fingerprinted. */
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
/* Addresses are linked ONLY from a checked GT v2 report, never hardcoded. */
extern i32 mesa_gt_transact_wire(void *, u32, const u8 *, u64, u8 **, u64 *, u32);
extern u64 mesa_gt_receive_dispatch(void *, void *, const u64 *, void *);

static const char log_format[] MESA_DATA = "Mesa12 cmd=%#x type=%#x ret=%#x in=%lu out=%lu\n";


static i32 normalize(MesaCommand *command, const u8 **data, u64 *size) {
    const u8 *input = *data;
    u64 length = *size;
    u16 parameter = command->parameter;
    if (command->encoding == ENROLL_PARAMETERS) {
        /* v2 appends template_domain_selector[20]: discriminator u32 + identity[16].
         * Actual 14/15 SBIO consumes the whole selector ONLY when +30 != 0;
         * zero selects the legacy/default domain and does not read +34..43.
         * The normal libBKDM1 producer zeroes this storage even in v2 mode.
         * SBIO 24e7c constructs canonical default domain {1, zero16}, and
         * 24cfc matches the native fingerprint/default class. That explicit
         * default domain also projects to native12's unqualified enroll30.
         * Named/nondefault domains change capacity/domain selection: reject. */
        if (length != 0x44) return BAD_ARGUMENT;
        u32 selector = *(const u32 *)(input + 0x30);
        if (selector) {
            if (selector != 1) return UNSUPPORTED;
            for (u32 i = 0x34; i < 0x44; ++i) if (input[i]) return UNSUPPORTED;
        }
        length = 0x30;
    } else if (command->encoding == MATCH_PARAMETERS) {
        /* This is the short-session union arm, NOT the 20-byte session arm.
         * Both 12/15 read ACM type/length at +0xc/+0x10, data at +0x14.
         * Native type 0x2b consumes input+8, 0x2c bytes. */
        if (length != 0x44) return BAD_ARGUMENT;
        input += 8;
        length = 0x2c;
    } else if (command->encoding == SESSION_PARAMETERS) {
        /* The other union arm is identical in 12 and 15: session[20], ACM[40].
         * Both callers have ALREADY advanced input by 8; do not do so twice. */
        if (length != 0x3c) return BAD_ARGUMENT;
    }
    if (command->encoding == PARAMETER || command->encoding == SESSION) {
        if (length < 4) return BAD_ARGUMENT;
        u32 value = *(const u32 *)input;
        if (value > 0xffff) return BAD_ARGUMENT;
        parameter = value;
        if (command->encoding == SESSION) {
            if (value != 1 && value != 2 && value != 3 && value != 5) return UNSUPPORTED;
            --parameter;
        }
        input += 4;
        length -= 4;
    }
    command->parameter = parameter;
    if (command->encoding != SUBCOMMAND) command->encoding = RAW;
    *data = input;
    *size = length;
    return 0;
}


/* IOBiometricFamily expiry callers carry context ID in data (not cookie type).
 * 14/15 0x26 clears unlock token, 0x72 additionally resets retained biometric
 * authorization; native12's existing combined revoke operation is type2c.
 * All three native12 expiry handlers use it for the same events. The native12
 * handler returns WITHOUT a reply on success: do NOT transact/wait or invent an
 * ACK. Return the REAL endpoint enqueue status; receiver still errors on an
 * unexpected error reply. No Mesa-local access to shared GT state/quarantine. */
i32 mesa_send_message(void *object, u32 operation, u32 parameter, u32 data) {
    if (!object) return BAD_ARGUMENT;
    if (operation != 0x26 && operation != 0x72) return UNSUPPORTED;
    if (parameter) return BAD_ARGUMENT;
    /* Native12 receives a signed16 ID. -1 is the all-context sentinel; NEVER
     * turn a positive 65535 or arbitrary modern u32 ID into revoke-all. */
    if ((u32)(i32)(i16)data != data) return UNSUPPORTED;
    /* Native12 non-16/17/18 dispatch resets its chunk context. Serialize this
     * header-only send against GT transactions WITHOUT reading GT State. The
     * proved lock computes a deadline from milliseconds; 0 is nonblocking.
     * This is NOT a nested lock around transact_wire (which owns its lock). */
    void *lock = *(void **)((u8 *)object + 0x38);
    if (!lock) return OFFLINE;
    i32 status = mesa_lock(lock, 0);
    if (status) return status;
    void *endpoint = mesa_get_endpoint(object);
    if (!endpoint) { mesa_unlock(lock); return OFFLINE; }
    typedef i32 (*Send)(void *, const u64 *, void *, u32);
    Send send = *(Send *)(*(u8 **)endpoint + 0xe8);
    u64 word = 8 | (0x2cUL << 8) | ((u64)(u16)data << 16);
    status = send(endpoint, &word, 0, 1);
    mesa_unlock(lock);
    mesa_log(log_format, operation, 0x2c, (u32)status, (u64)data, 0UL);
    return status;
}

i32 mesa_notification(void *object, const u64 *message, void *callback) {
    (void)object;
    if (!message || !callback) return BAD_ARGUMENT;
    u64 word = *message;
    if ((u8)word != 8) return INVALID_REPLY;
    u8 type = word >> 8;
    if (type != 0x0e && type != 0x26 && type != 0x3e) return UNSUPPORTED;
    u8 translated = type == 0x0e ? 1 : (type == 0x3e ? 2 : 3);
    /* Endpoint and all parameter/length/payload bits stay EXACTLY intact. */
    word = (word & ~(0xffUL << 8)) | ((u64)translated << 8);
    typedef i32 (*Notify)(void *, u64);
    Notify notify = *(Notify *)((u8 *)callback + 0x10);
    return notify(callback, word);
}

i32 mesa_receive(void *object, void *context, const u64 *message, void *callback) {
    u64 handled = mesa_gt_receive_dispatch(object, context, message, callback);
    if (handled >> 32) return (i32)handled;
    if (!message || !callback) return BAD_ARGUMENT;
    u64 word = *message;
    if ((u8)word != 8) return INVALID_REPLY;
    u8 type = word >> 8;
    if (type == 0x0e || type == 0x26 || type == 0x3e)
        return mesa_notification(object, message, callback);
    /* handled=0 is NOT permission to run the old, differently laid out state
     * machine. The shared engine may have retired/quarantined a late reply.
     * Only the three proved notifications can bypass it; unknown notifications
     * and orphaned packets must fail, without changing marker/state/quarantine. */
    return UNSUPPORTED;
}

i32 mesa_transact(void *object, u32 operation, const u8 *input, u64 length,
                  u8 **output, u64 *output_length, u32 flags) {
    if (!object || (output == 0) != (output_length == 0) || (length && !input) || length > MAX_TRANSFER)
        return BAD_ARGUMENT;
    if (output) { *output = 0; *output_length = 0; }
    u32 requested = operation;
    u64 requested_length = length;
    /* The legacy driver starts without the newer initSbioCommunication handshake. */
    if (operation == 0x73) return 0;
    MesaCommand command = { 0, RAW, 0 };
    if (operation < sizeof(commands) / sizeof(commands[0])) command = commands[operation];
    if (flags & COOKIE_CONTEXT) {
        u16 message_type = flags;
        if (message_type > 10 || (flags & 0x3fff0000U)) return BAD_ARGUMENT;
        if (flags & COOKIE_QUERY) command.type = 0x4b;
        else if (operation == 0 || operation == 0x4a || operation == 0x4c ||
                 operation == 0x4e || operation == 0x51 || operation == 0x52 ||
                 operation == 0x77) command.type = 0x4c;
        else if (operation == 0x49 || operation == 0x4b || operation == 0x4d ||
                 operation == 0x4f || operation == 0x53 || operation == 0x76)
            command.type = 0x4d;
        else return UNSUPPORTED;
        /* The 12 send ABI is (u8 type, u16 parameter, opaque body). Preserve
         * all 15-known subtypes 0..10. New 8/9/10 use the same getter/setter/
         * query roles; native SEP refusal is propagated, NEVER fabricated. */
        command.encoding = RAW;
        command.parameter = message_type;
    } else if (flags) {
        /* All checked Mesa callers pass zero native GT flags. Do not silently
         * turn an unproved modern flag (including query without context) into
         * a successful ordinary operation. */
        return UNSUPPORTED;
    }
    if (!command.type) return UNSUPPORTED;
    i32 converted = normalize(&command, &input, &length);
    if (converted) return converted;
    /* Shared engine exclusively owns +80..af/+b0 marker and quarantine +b4.
     * Mesa must NOT lock, zero that state or touch the original owner +b8. */
    u32 descriptor = command.type | ((u32)command.parameter << 8);
    if (command.encoding == SUBCOMMAND) descriptor |= 1U << 24;
    u8 *reply = 0;
    u64 received = 0;
    i32 error = mesa_gt_transact_wire(object, descriptor, input, length,
        output ? &reply : 0, output ? &received : 0, 0);
    if (!error && output) {
        *output = reply;
        *output_length = received;
        reply = 0;
    }
    if (reply) mesa_free(reply, received);
    mesa_log(log_format, requested, command.type, (u32)error, requested_length, received);
    return error;
}

/* 15's Mesa also uses transactToIOMD. Preserve its descriptor/writeBytes ABI;
 * never leave that path speaking the modern GT 0xfc protocol. */
i32 mesa_transact_iomd(void *object, u32 operation, const u8 *input, u64 length,
                      void *descriptor, u32 *written, u32 flags) {
    if (written) *written = 0;
    if (!descriptor) return BAD_ARGUMENT;
    u8 *output = 0;
    u64 received = 0;
    i32 status = mesa_transact(object, operation, input, length, &output, &received, flags);
    if (!status && received) {
        typedef u64 (*Write)(void *, u64, const void *, u64);
        typedef u64 (*Length)(void *);
        Length capacity = *(Length *)(*(u8 **)descriptor + 0xb0);
        Write write = *(Write *)(*(u8 **)descriptor + 0xd0);
        u64 count = received <= capacity(descriptor) ? write(descriptor, 0, output, received) : 0;
        if (written) *written = count;
        if (count != received) status = BAD_ARGUMENT;
    }
    if (output) mesa_free(output, received);
    return status;
}
