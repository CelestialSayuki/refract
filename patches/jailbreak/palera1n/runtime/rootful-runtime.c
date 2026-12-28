/* System15 basic-rootful runtime identity guard. No kernel-RW or fake paleinfo. */
#include "binding.h"
#include "apfs_mount_args.h"

static int allow_readonly_root;

static int failure(const char *message) {
    fprintf(stderr, "refract rootful runtime: %s (errno=%d)\n", message, errno);
    return 78;
}

static int check_volume(const char *path, int slice, const uint8_t expected[16], int system) {
    struct statfs fs; uint8_t actual[16]; char device[64];
    snprintf(device, sizeof(device), "/dev/disk0s1s%d", slice);
    if (statfs(path, &fs) || strcmp(fs.f_fstypename, "apfs") ||
        strcmp(fs.f_mntfromname, device) || strcmp(fs.f_mntonname, system ? "/" : "/private/var")) return -1;
    if ((fs.f_flags & MNT_RDONLY) && !(system && allow_readonly_root)) return -1;
    if (!system && !(fs.f_flags & MNT_NODEV)) return -1;
    if (volume_uuid(path, actual) || memcmp(actual, expected, 16)) return -1;
    return 0;
}

int main(int argc, char **argv) {
    const char *binding = NULL, *identity = NULL;
    if (argc < 2 || (strcmp(argv[1], "verify") && strcmp(argv[1], "start") && strcmp(argv[1], "remount")))
        return failure("usage: verify|start|remount --binding FILE --package FILE");
    for (int i = 2; i < argc; i += 2) {
        if (i + 1 >= argc) return failure("missing option value");
        if (!strcmp(argv[i], "--binding") && !binding) binding = argv[i + 1];
        else if (!strcmp(argv[i], "--package") && !identity) identity = argv[i + 1];
        else return failure("unknown or duplicate option");
    }
    if (!binding || !identity || geteuid() != 0) return failure("root-owned binding/package and root uid required");
    allow_readonly_root = !strcmp(argv[1], "remount");
    struct utsname host;
    if (uname(&host) || strncmp(host.release, "21.6.", 5)) return failure("requires running XNU21.6");
    document d;
    if (load_document(binding, &d)) return failure("invalid root-owned JSON binding");
    char build[16], layout[40], system_text[64], data_text[64], runtime[1024], fingerprint[80], policy[64];
    if (string_value(&d, "build", build, sizeof(build)) || strcmp(build, "19H422") ||
        string_value(&d, "layout", layout, sizeof(layout)) || strcmp(layout, "system-rootful-v1") ||
        string_value(&d, "system_uuid", system_text, sizeof(system_text)) ||
        string_value(&d, "data_uuid", data_text, sizeof(data_text)) ||
        string_value(&d, "runtime_root", runtime, sizeof(runtime)) ||
        string_value(&d, "package_fingerprint", fingerprint, sizeof(fingerprint)) ||
        string_value(&d, "amfi_policy", policy, sizeof(policy)) || strcmp(policy, "palera1n-trustcache-bypass")) {
        free(d.text); return failure("missing or incompatible typed binding fields");
    }
    int system = slice_value(&d, "system_slice"), data = slice_value(&d, "data_slice");
    uint8_t suuid[16], duuid[16];
    if (system < 0 || data < 0 || system == data || normalize_uuid(system_text, suuid) ||
        normalize_uuid(data_text, duuid) || !memcmp(suuid, duuid, 16)) {
        free(d.text); return failure("invalid distinct non-native volume identities");
    }
    char *package = NULL;
    if (read_owned(identity, &package, 256)) { free(d.text); return failure("invalid package identity file"); }
    size_t len = strlen(package); while (len && (package[len - 1] == '\n' || package[len - 1] == '\r')) package[--len] = 0;
    if (len != 64 || strlen(fingerprint) != 64 || strcmp(package, fingerprint)) {
        free(package); free(d.text); return failure("package identity mismatch");
    }
    free(package);
    if (strcmp(runtime, "/")) {
        free(d.text); return failure("rootful runtime root must be /");
    }
    if (check_volume("/", system, suuid, 1) || check_volume("/private/var", data, duuid, 0) ||
        no_root_snapshots()) {
        free(d.text); return failure("runtime UUID/device/mount/snapshot conditions differ from binding");
    }
    /* Update only the checked live root, with the same APFS ABI as pinned
       upstream jbinit loader/remount.c. No snapshot, seal or other mount changes. */
    if (allow_readonly_root) {
        struct statfs fs;
        if (statfs("/", &fs)) { free(d.text); return failure("statfs before root remount"); }
        if (fs.f_flags & MNT_RDONLY) {
            apfs_mount_args_t args;
            memset(&args, 0, sizeof(args));
            args.fspec = fs.f_mntfromname;
            args.mount_mode = APFS_MOUNT_FILESYSTEM;
            if (mount("apfs", "/", MNT_UPDATE, &args)) {
                free(d.text); return failure("actual APFS root RW remount failed");
            }
        }
        allow_readonly_root = 0;
        if (check_volume("/", system, suuid, 1)) {
            free(d.text); return failure("remount did not yield the same writable root");
        }
    }
    free(d.text);
    /* start repeats the actual identity check. Daemon launch/configuration is
       performed explicitly by the rootful job, not hidden in this provider. */
    puts("{\"runtime_identity_verified\":true,\"basic_bootstrap_allowed\":true,\"amfi_policy\":\"palera1n-trustcache-bypass\",\"paleinfo_fd_supplied\":false,\"kernel_rw_supplied\":false,\"dynamic_tc_provider_supplied\":false}");
    return 0;
}
