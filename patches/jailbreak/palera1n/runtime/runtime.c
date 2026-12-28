/* System15 basic-rootless runtime identity guard. No kernel-RW or fake paleinfo. */
#include <syslog.h>
#include "binding.h"

static int failure(const char *message) {
    int saved = errno;
    fprintf(stderr, "refract rootless runtime: %s (errno=%d)\n", message, saved);
    openlog("refract-rootless-bootstrap", LOG_CONS | LOG_PID, LOG_DAEMON);
    syslog(LOG_ERR, "%s (errno=%d)", message, saved);
    closelog();
    errno = saved;
    return 78;
}

static int reject_volume(char *error, size_t capacity, const char *path, const char *reason, int code) {
    snprintf(error, capacity, "%s: %s", path, reason);
    errno = code;
    return -1;
}

static int check_volume(const char *path, int slice, const uint8_t expected[16], int system,
                        char *error, size_t capacity) {
    struct statfs fs; uint8_t actual[16]; char device[64];
    snprintf(device, sizeof(device), "/dev/disk0s1s%d", slice);
    if (statfs(path, &fs)) {
        int saved = errno;
        snprintf(error, capacity, "%s: statfs failed", path);
        errno = saved;
        return -1;
    }
    if (strcmp(fs.f_fstypename, "apfs"))
        return reject_volume(error, capacity, path, "not mounted as APFS", EINVAL);
    if (strcmp(fs.f_mntfromname, device) || strcmp(fs.f_mntonname, system ? "/" : "/private/var"))
        return reject_volume(error, capacity, path, "device or mountpoint differs from binding", EINVAL);
    if (system && !(fs.f_flags & MNT_RDONLY))
        return reject_volume(error, capacity, path, "System mount is not read-only", EPERM);
    if (!system && (fs.f_flags & MNT_RDONLY))
        return reject_volume(error, capacity, path, "Data mount is read-only", EPERM);
    if (!system && !(fs.f_flags & MNT_NODEV))
        return reject_volume(error, capacity, path, "Data mount lost nodev", EPERM);
    if (volume_uuid(path, actual) || memcmp(actual, expected, 16))
        return reject_volume(error, capacity, path, "volume UUID differs from binding", EINVAL);
    return 0;
}

int main(int argc, char **argv) {
    const char *binding = NULL, *identity = NULL;
    if (argc < 2 || (strcmp(argv[1], "verify") && strcmp(argv[1], "start")))
        return failure("usage: verify|start --binding FILE --package FILE");
    for (int i = 2; i < argc; i += 2) {
        if (i + 1 >= argc) return failure("missing option value");
        if (!strcmp(argv[i], "--binding") && !binding) binding = argv[i + 1];
        else if (!strcmp(argv[i], "--package") && !identity) identity = argv[i + 1];
        else return failure("unknown or duplicate option");
    }
    if (!binding || !identity || geteuid() != 0) return failure("root-owned binding/package and root uid required");
    struct utsname host;
    if (uname(&host) || strncmp(host.release, "21.6.", 5)) return failure("requires running XNU21.6");
    document d;
    if (load_document(binding, &d)) return failure("invalid root-owned JSON binding");
    char build[16], layout[40], system_text[64], data_text[64], runtime[1024], fingerprint[80], policy[64];
    if (string_value(&d, "build", build, sizeof(build)) || strcmp(build, "19H422") ||
        string_value(&d, "layout", layout, sizeof(layout)) || strcmp(layout, "data-private-preboot-v1") ||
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
    char resolved[1024];
    ssize_t target_length = readlink("/var/jb", resolved, sizeof(resolved) - 1);
    if (target_length < 0 || target_length >= (ssize_t)sizeof(resolved) - 1) {
        free(d.text); return failure("missing or oversized /var/jb target");
    }
    resolved[target_length] = 0;
    if (strncmp(runtime, "/private/var/", 13) || strcmp(runtime, resolved)) {
        free(d.text); return failure("foreign /var/jb target");
    }
    char volume_error[192];
    if (check_volume("/", system, suuid, 1, volume_error, sizeof(volume_error))) {
        free(d.text); return failure(volume_error);
    }
    if (check_volume("/private/var", data, duuid, 0, volume_error, sizeof(volume_error))) {
        free(d.text); return failure(volume_error);
    }
    if (check_volume(runtime, data, duuid, 0, volume_error, sizeof(volume_error))) {
        free(d.text); return failure(volume_error);
    }
    if (no_root_snapshots()) {
        free(d.text); return failure("root snapshot list is non-empty or unreadable");
    }
    free(d.text);
    /* start repeats the actual identity check. Daemon launch/configuration is
       performed explicitly by the rootless job, not hidden in this provider. */
    puts("{\"runtime_identity_verified\":true,\"basic_bootstrap_allowed\":true,\"amfi_policy\":\"palera1n-trustcache-bypass\",\"paleinfo_fd_supplied\":false,\"kernel_rw_supplied\":false,\"dynamic_tc_provider_supplied\":false}");
    return 0;
}
