/*
 * refract-image <文件>
 *
 * 在 ramdisk 上接收 core/apfs_image.py 排好的 APFS 镜像：从 stdin 读一段段压缩过的数据，解压后写到文件的对应位置。
 * 同时可以开几个，各写各的位置；断了重发同一段也没关系。
 *
 * 流格式（小端），重复到 stdin 结束：u64 偏移 | u32 解压后长度 | u32 数据长度 | 数据（LZFSE；两个长度相等时没压缩）
 */
#include <compression.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define LIMIT (64u << 20)

static void fail(const char *what) {
    fprintf(stderr, "refract-image: %s: %s\n", what, strerror(errno));
    exit(1);
}

int main(int argc, char **argv) {
    struct { uint64_t offset; uint32_t size, packed; } head;
    uint8_t *in = malloc(LIMIT), *out = malloc(LIMIT), *scratch = malloc(compression_decode_scratch_buffer_size(COMPRESSION_LZFSE));
    if (argc != 2 || !in || !out || !scratch) fail("用法或内存");
    int fd = open(argv[1], O_WRONLY | O_CREAT, 0600);
    if (fd < 0) fail(argv[1]);
    size_t got;
    while ((got = fread(&head, 1, sizeof head, stdin)) == sizeof head) {
        errno = EIO;
        if (!head.size || head.size > LIMIT || head.packed > head.size) fail("段头不对");
        if (fread(in, 1, head.packed, stdin) != head.packed) fail("流提前结束");
        const uint8_t *data = in;
        if (head.packed != head.size) {
            if (compression_decode_buffer(out, head.size, in, head.packed, scratch, COMPRESSION_LZFSE) != head.size) fail("解压");
            data = out;
        }
        for (uint32_t done = 0; done < head.size;) {
            ssize_t n = pwrite(fd, data + done, head.size - done, head.offset + done);
            if (n <= 0) fail("写入");
            done += n;
        }
    }
    errno = EIO;
    if (got) fail("流提前结束");
    if (close(fd)) fail("关闭");
    return 0;
}
