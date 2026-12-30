# Intel/offline palera1n XNU21 KPF

Native C matcher + ARM data blobs, pinned to PongoOS `e98323f8`; no USB/SSH/JIT,
no ARM execution and no runtime dependency download. Requires macOS Command Line
Tools (`clang`, `nm`, `make`) or, on Linux, `clang`, `llvm` and `make`, and Python 3.9+; no iPhone SDK/full Xcode/Swift/Go.

构建流程由 `patches/jailbreak/palera1n/kc/palera1n.py` 调用（`make` + 运行 + 三方合并）：在原版内核上匹配，
代码洞放在原版与当前内核都没用的可执行零区，改动逐字节并到当前内核；同一字节两边改得不一样、必需补丁没匹配到、
策略与目标不符都直接报错。输出 `kc.palera1n.raw`，匹配器日志在同目录的 `kpf.log`、`kpf-events.jsonl`。

`DEV_BUILD` 诊断保持打开；`apfs_vfsop_mount`（根卷重新挂成读写）只在 rootful 时登记。

单独编译与 paleinfo 头文件的小测试：

```sh
make -C tools/palera1n-kpf HOST_ARCH=$(uname -m) PYTHON=python3
clang tools/palera1n-kpf/host/paleinfo-user-test.c -o /tmp/paleinfo-test && /tmp/paleinfo-test
```

## User-mode paleinfo ABI (not kerninfo)

The original ABI is in `vendor/include/paleinfo.h`; `include/paleinfo-user.h`
provides `refract_paleinfo_read_fd(fd, &info)` and validation, without opening a device
or writing storage. The caller supplies an FD for the boot-chain ramdisk transport.
The first LE uint32 is the byte offset to a packed 48-byte paleinfo v2:

| offset | type | meaning |
|---:|---|---|
| 0 | uint32 | C magic `'PLSH'` = `0x504c5348` (LE bytes `HSLP`) |
| 4 | uint32 | version 2 |
| 8 | uint64 | **runtime** kernel base |
| 16 | uint64 | **runtime** kernel slide |
| 24 | uint64 | palera1n flags, this profile `0x82` = rootless + SSV |
| 32 | char[16] | NUL-terminated BSD rootdev name |

Upstream appends this structure at the original ramdisk length, stores that
length in byte zero's uint32, and reserves an extra `0x10000` bytes. This generic
KPF does **not** create/install that ramdisk or redirect launchd to `/cores/ploosh`.
The final boot chain must supply runtime base/slide and the chosen rootdev if its
bootstrap consumes paleinfo; the produced JSON is only an unslid template.

`paleinfo.py encode/decode` handles HOST files and refuses `/dev/` paths. Do not
substitute offline `kslide=0` for the actual boot-time values. Reading paleinfo
provides metadata only: it does not provide kernel-RW, a kerninfo syscall, or the
old checkra1n 0.12.4 offsetcache. A bootstrap requiring those old APIs needs a
separate adaptation/provider; no old cache is injected into this KC.

The upstream dyld hook retains `/cores/usr/lib/dyld` lookup with fallback to
`/usr/lib/dyld`. General sandbox/setuid support is preserved; no `/var/jb` tree,
rootless userland, bind mount, overlay, fakefs, or package is installed here.

See `../../docs/n56/15.md` for the status and remaining runtime/integration
work, and `UPSTREAM.md` for exact adaptations/licensing.
