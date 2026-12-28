/* rootless、rootful 两个核对程序共用：读 root 所有的 JSON 绑定文件，取卷的 UUID，查系统卷有没有快照。 */
#pragma once
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/attr.h>
#include <sys/mount.h>
#include <sys/snapshot.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <unistd.h>
#define JSMN_STATIC
#define JSMN_PARENT_LINKS
#include "jsmn.h"

typedef struct { char *text; jsmntok_t tokens[256]; int count; } document;

static int read_owned(const char *path, char **output, size_t limit) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    struct stat st;
    if (fd < 0) return -1;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != 0 ||
        (st.st_mode & (S_IWGRP | S_IWOTH)) || st.st_size <= 0 || (uint64_t)st.st_size > limit) {
        close(fd); return -1;
    }
    size_t length = (size_t)st.st_size, done = 0;
    char *buffer = malloc(length + 1);
    if (!buffer) { close(fd); return -1; }
    while (done < length) {
        ssize_t n = read(fd, buffer + done, length - done);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) { free(buffer); close(fd); return -1; }
        done += (size_t)n;
    }
    buffer[length] = 0; close(fd); *output = buffer; return 0;
}

static int load_document(const char *path, document *d) {
    if (read_owned(path, &d->text, 32768)) return -1;
    jsmn_parser parser; jsmn_init(&parser);
    d->count = jsmn_parse(&parser, d->text, strlen(d->text), d->tokens, 256);
    if (d->count < 1 || d->tokens[0].type != JSMN_OBJECT) { free(d->text); return -1; }
    return 0;
}

static int token_equals(const document *d, int i, const char *value) {
    int n = d->tokens[i].end - d->tokens[i].start;
    return n >= 0 && (size_t)n == strlen(value) && !memcmp(d->text + d->tokens[i].start, value, (size_t)n);
}

static int root_value(const document *d, const char *key) {
    int result = -1;
    for (int i = 1; i + 1 < d->count; ++i) {
        if (d->tokens[i].parent == 0 && d->tokens[i].type == JSMN_STRING && token_equals(d, i, key)) {
            if (result >= 0) return -1;
            result = i + 1;
        }
    }
    return result;
}

static int string_value(const document *d, const char *key, char *out, size_t capacity) {
    int i = root_value(d, key);
    if (i < 0 || d->tokens[i].type != JSMN_STRING) return -1;
    int n = d->tokens[i].end - d->tokens[i].start;
    if (n < 0 || (size_t)n >= capacity) return -1;
    memcpy(out, d->text + d->tokens[i].start, (size_t)n); out[n] = 0;
    if (strchr(out, '\\') || strchr(out, '"')) return -1;
    return 0;
}

static int slice_value(const document *d, const char *key) {
    char buffer[8]; int i = root_value(d, key);
    if (i < 0 || d->tokens[i].type != JSMN_PRIMITIVE) return -1;
    int n = d->tokens[i].end - d->tokens[i].start;
    if (n < 1 || n >= (int)sizeof(buffer)) return -1;
    memcpy(buffer, d->text + d->tokens[i].start, (size_t)n); buffer[n] = 0;
    for (int j = 0; j < n; ++j) if (buffer[j] < '0' || buffer[j] > '9') return -1;
    unsigned long value = strtoul(buffer, NULL, 10);
    return value >= 1 && value <= 100 ? (int)value : -1;
}

static int normalize_uuid(const char *text, uint8_t out[16]) {
    int nybble = 0; unsigned value = 0;
    for (const char *p = text; *p; ++p) {
        if (*p == '-') continue;
        unsigned digit;
        if (*p >= '0' && *p <= '9') digit = (unsigned)(*p - '0');
        else if (*p >= 'a' && *p <= 'f') digit = (unsigned)(*p - 'a' + 10);
        else if (*p >= 'A' && *p <= 'F') digit = (unsigned)(*p - 'A' + 10);
        else return -1;
        if (nybble >= 32) return -1;
        value = value * 16 + digit;
        if (nybble & 1) { out[nybble / 2] = (uint8_t)value; value = 0; }
        ++nybble;
    }
    if (nybble != 32) return -1;
    unsigned nonzero = 0; for (int i = 0; i < 16; ++i) nonzero |= out[i];
    return nonzero ? 0 : -1;
}

static int volume_uuid(const char *path, uint8_t out[16]) {
    struct attrlist attrs; memset(&attrs, 0, sizeof(attrs));
    attrs.bitmapcount = ATTR_BIT_MAP_COUNT; attrs.volattr = ATTR_VOL_INFO | ATTR_VOL_UUID;
    struct { uint32_t length; uint8_t uuid[16]; } result;
    memset(&result, 0, sizeof(result));
    if (getattrlist(path, &attrs, &result, sizeof(result), 0) || result.length != sizeof(result)) return -1;
    memcpy(out, result.uuid, 16); return 0;
}

static int no_root_snapshots(void) {
    int fd = open("/", O_RDONLY); if (fd < 0) return -1;
    struct attrlist attrs; memset(&attrs, 0, sizeof(attrs));
    attrs.bitmapcount = ATTR_BIT_MAP_COUNT; attrs.commonattr = ATTR_CMN_NAME | ATTR_CMN_RETURNED_ATTRS;
    char *buffer = malloc(65536); if (!buffer) { close(fd); return -1; }
    int count = fs_snapshot_list(fd, &attrs, buffer, 65536, 0);
    free(buffer); close(fd); return count == 0 ? 0 : -1;
}
