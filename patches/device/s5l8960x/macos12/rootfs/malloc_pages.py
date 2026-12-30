"""libsystem_malloc：归还内存时按用户页（16 KB）取整，不按内核页（4 KB）。

A7 上内核页是 4 KB（vm_kernel_page_size=4096），用户进程的页是 16 KB。macOS 的 libmalloc 用 vm_kernel_page_*
给空闲块取整后调 madvise(MADV_FREE_REUSABLE)；真机 Mac 上两者都是 16 KB，这里却会交出只按 4 KB 对齐的范围。
上机看到的现象：内存紧张后 logd、coreaudiod、WindowServer、ControlCenter 等相继报
"Incorrect checksum for freed object … Corrupt value: 0x0"（空闲链表被清零）。推断是内核按 16 KB 页处理了这些范围，
把同页里还在用的内容一起丢了；内核这一步没有直接观察到。

做法：libsystem_malloc 里读 vm_kernel_page_{size,mask,shift} 的 ldr 全部改读同一 GOT 页里的 vm_page_{size,mask,shift}。
只动 libmalloc，别的库照旧（vm_stat 等统计要用内核页大小）。站点按 21G115 缓存核对，原指令不符就报错。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = (
    (0x18013b3fc, 0xf9478108, 0xf9478d08),     # mask
    (0x18013b424, 0xf9478529, 0xf9479129),     # shift
    (0x18013c310, 0xf9478908, 0xf9479508),     # size
    (0x18013d480, 0xf9478908, 0xf9479508),     # size
    (0x18013e940, 0xf9478108, 0xf9478d08),     # mask
    (0x180140480, 0xf94789ad, 0xf94795ad),     # size
    (0x1801409fc, 0xf947896b, 0xf947956b),     # size
    (0x18014104c, 0xf9478908, 0xf9479508),     # size
    (0x180141494, 0xf9478129, 0xf9478d29),     # mask
    (0x1801414c4, 0xf9478529, 0xf9479129),     # shift
    (0x1801425cc, 0xf9478108, 0xf9478d08),     # mask
    (0x1801428c0, 0xf9478908, 0xf9479508),     # size
    (0x180142b58, 0xf94780a5, 0xf9478ca5),     # mask
    (0x180142ea4, 0xf9478908, 0xf9479508),     # size
    (0x180143218, 0xf94789ad, 0xf94795ad),     # size
    (0x18014348c, 0xf9478108, 0xf9478d08),     # mask
    (0x1801434ac, 0xf9478529, 0xf9479129),     # shift
    (0x18014388c, 0xf947896b, 0xf947956b),     # size
    (0x180144b44, 0xf9478908, 0xf9479508),     # size
    (0x180144f40, 0xf947894a, 0xf947954a),     # size
    (0x180144f68, 0xf9478929, 0xf9479529),     # size
    (0x180145138, 0xf9478908, 0xf9479508),     # size
    (0x1801451d8, 0xf9478908, 0xf9479508),     # size
    (0x1801453e8, 0xf9478af7, 0xf94796f7),     # size
    (0x180145470, 0xf9478929, 0xf9479529),     # size
    (0x1801457c4, 0xf9478508, 0xf9479108),     # shift
    (0x180145d24, 0xf9478908, 0xf9479508),     # size
    (0x180145d70, 0xf9478318, 0xf9478f18),     # mask
    (0x1801463d8, 0xf9478908, 0xf9479508),     # size
    (0x180146834, 0xf9478908, 0xf9479508),     # size
    (0x180147288, 0xf9478929, 0xf9479529),     # size
    (0x180147298, 0xf94786d6, 0xf94792d6),     # shift
    (0x1801472e8, 0xf9478129, 0xf9478d29),     # mask
    (0x180147bcc, 0xf9478908, 0xf9479508),     # size
    (0x180147bf8, 0xf9478908, 0xf9479508),     # size
    (0x180147cec, 0xf9478108, 0xf9478d08),     # mask
    (0x1801480b8, 0xf9478929, 0xf9479529),     # size
    (0x1801480d4, 0xf947854a, 0xf947914a),     # shift
    (0x18014811c, 0xf9478129, 0xf9478d29),     # mask
    (0x180148bdc, 0xf9478908, 0xf9479508),     # size
    (0x180148c28, 0xf9478908, 0xf9479508),     # size
    (0x18014bd68, 0xf9478108, 0xf9478d08),     # mask
    (0x18014f5f0, 0xf9478108, 0xf9478d08),     # mask
    (0x18014f7b8, 0xf9478af7, 0xf94796f7),     # size
    (0x1801512e8, 0xf9478929, 0xf9479529),     # size
    (0x180152578, 0xf947816b, 0xf9478d6b),     # mask
    (0x180152b48, 0xf9478108, 0xf9478d08),     # mask
    (0x180152b68, 0xf9478529, 0xf9479129),     # shift
    (0x1801576ec, 0xf9478908, 0xf9479508),     # size
    (0x180157934, 0xf9478908, 0xf9479508),     # size
    (0x180157a80, 0xf9478908, 0xf9479508),     # size
    (0x180159a54, 0xf9478108, 0xf9478d08),     # mask
    (0x180159ac8, 0xf9478108, 0xf9478d08),     # mask
    (0x18015a16c, 0xf9478908, 0xf9479508),     # size
    (0x18015b6d0, 0xf947816b, 0xf9478d6b),     # mask
    (0x18015c05c, 0xf9478108, 0xf9478d08),     # mask
)


def apply(paths):
    return patch_words(paths, SITES)
