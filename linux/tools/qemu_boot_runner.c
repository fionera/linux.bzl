#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000LL + (int64_t)(ts.tv_nsec / 1000000LL);
}

static char *resolve_rf(const char *rf_root, const char *rel) {
    if (!rel || !*rel) return strdup("");
    if (rel[0] == '/') return strdup(rel);
    char buf[PATH_MAX];
    if (strncmp(rel, "../", 3) == 0) {
        snprintf(buf, sizeof(buf), "%s/%s", rf_root, rel + 3);
        if (access(buf, F_OK) == 0) return strdup(buf);
    }
    snprintf(buf, sizeof(buf), "%s/_main/%s", rf_root, rel);
    if (access(buf, F_OK) == 0) return strdup(buf);
    snprintf(buf, sizeof(buf), "%s/%s", rf_root, rel);
    if (access(buf, F_OK) == 0) return strdup(buf);
    return strdup(rel);
}

static char *dirname_dup(const char *p) {
    char *d = strdup(p);
    char *sl = strrchr(d, '/');
    if (sl) *sl = '\0';
    else { free(d); d = strdup("."); }
    return d;
}

typedef struct {
    char *name;
    int status; /* 0 = pass, 1 = fail, 2 = skip */
} ktap_case_t;

static void xml_escape(FILE *f, const char *s) {
    for (; *s; s++) {
        if (*s == '&') fputs("&amp;", f);
        else if (*s == '<') fputs("&lt;", f);
        else if (*s == '>') fputs("&gt;", f);
        else if (*s == '"') fputs("&quot;", f);
        else if (*s == '\'') fputs("&apos;", f);
        else if ((unsigned char)*s >= 0x20) fputc(*s, f);
    }
}

static void parse_ktap_log(
    const char *log_buf,
    ktap_case_t **out_cases,
    size_t *out_n,
    size_t *out_pass,
    size_t *out_fail,
    size_t *out_skip
) {
    ktap_case_t *cases = NULL;
    size_t n = 0, cap = 0, pass = 0, fail = 0, skip = 0;
    const char *p = log_buf;
    while (*p) {
        const char *eol = strchr(p, '\n');
        size_t len = eol ? (size_t)(eol - p) : strlen(p);
        char line[1024];
        if (len >= sizeof(line)) len = sizeof(line) - 1;
        memcpy(line, p, len);
        line[len] = '\0';
        while (len > 0 && (line[len - 1] == '\r' || line[len - 1] == ' ')) line[--len] = '\0';

        /* Strip optional kernel dmesg timestamp prefix `[    1.234567] ` */
        char *s = line;
        while (*s == ' ' || *s == '\t') s++;
        if (*s == '[') {
            char *rb = strchr(s, ']');
            if (rb && (rb - s) < 24) {
                s = rb + 1;
                while (*s == ' ' || *s == '\t') s++;
            }
        }

        int st = -1;
        char *rest = NULL;
        if (strncmp(s, "ok ", 3) == 0 && isdigit((unsigned char)s[3])) {
            st = 0;
            rest = s + 3;
        } else if (strncmp(s, "not ok ", 7) == 0 && isdigit((unsigned char)s[7])) {
            st = 1;
            rest = s + 7;
        }
        if (st >= 0 && rest) {
            while (isdigit((unsigned char)*rest)) rest++;
            while (*rest == ' ' || *rest == '\t' || *rest == '-') rest++;
            if (strstr(rest, "# SKIP") != NULL || strstr(rest, "# skip") != NULL) {
                st = 2;
            }
            if (n == cap) {
                cap = cap ? cap * 2 : 32;
                cases = realloc(cases, cap * sizeof(ktap_case_t));
            }
            cases[n].name = strdup(*rest ? rest : "unnamed_kunit_case");
            cases[n].status = st;
            n++;
            if (st == 0) pass++;
            else if (st == 1) fail++;
            else skip++;
        }

        if (!eol) break;
        p = eol + 1;
    }
    *out_cases = cases;
    *out_n = n;
    *out_pass = pass;
    *out_fail = fail;
    *out_skip = skip;
}

static void write_junit_xml(
    const char *xml_path,
    const ktap_case_t *cases,
    size_t n_cases,
    size_t n_fail,
    size_t n_skip,
    const char *crash_reason
) {
    FILE *f = fopen(xml_path, "wb");
    if (!f) return;
    fprintf(f, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
    fprintf(f, "<testsuites tests=\"%zu\" failures=\"%zu\" skipped=\"%zu\">\n",
            n_cases + (crash_reason ? 1 : 0), n_fail + (crash_reason ? 1 : 0), n_skip);
    fprintf(f, "  <testsuite name=\"linux_kunit\" tests=\"%zu\" failures=\"%zu\" skipped=\"%zu\">\n",
            n_cases + (crash_reason ? 1 : 0), n_fail + (crash_reason ? 1 : 0), n_skip);
    for (size_t i = 0; i < n_cases; i++) {
        fputs("    <testcase classname=\"kunit\" name=\"", f);
        xml_escape(f, cases[i].name);
        if (cases[i].status == 0) {
            fputs("\"/>\n", f);
        } else if (cases[i].status == 2) {
            fputs("\"><skipped/></testcase>\n", f);
        } else {
            fputs("\"><failure message=\"KUnit case failed (not ok)\"/></testcase>\n", f);
        }
    }
    if (crash_reason) {
        fputs("    <testcase classname=\"kunit\" name=\"kernel_crash\"><failure message=\"", f);
        xml_escape(f, crash_reason);
        fputs("\"/></testcase>\n", f);
    }
    fputs("  </testsuite>\n</testsuites>\n", f);
    fclose(f);
}

static const char *detect_kernel_crash(const char *log_buf) {
    static const char *const patterns[] = {
        "Kernel panic -",
        "BUG: ",
        "Oops:",
        "KASAN:",
        "UBSAN:",
        NULL,
    };
    for (int i = 0; patterns[i]; i++) {
        if (strstr(log_buf, patterns[i]) != NULL) return patterns[i];
    }
    return NULL;
}

int main(int argc, char **argv) {
    const char *qemu_bin = NULL;
    const char *kernel_path = NULL;
    const char *initramfs_path = NULL;
    const char *dtb_path = NULL;
    const char *bios_dir = NULL;
    const char *arch = "x86_64";
    const char *append_str = NULL;
    const char *memory_str = "256M";
    const char *manifest_override = NULL;
    const char *junit_xml = getenv("XML_OUTPUT_FILE");
    int timeout_sec = 60;
    bool ktap_mode = false;
    bool fail_on_oops = false;
    const char *expects[64];
    int n_expects = 0;
    const char *extra_args[128];
    int n_extra = 0;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--manifest") == 0 && i + 1 < argc) manifest_override = argv[++i];
        else if (strcmp(argv[i], "--qemu") == 0 && i + 1 < argc) qemu_bin = argv[++i];
        else if (strcmp(argv[i], "--kernel") == 0 && i + 1 < argc) kernel_path = argv[++i];
        else if (strcmp(argv[i], "--initramfs") == 0 && i + 1 < argc) initramfs_path = argv[++i];
        else if (strcmp(argv[i], "--dtb") == 0 && i + 1 < argc) dtb_path = argv[++i];
        else if (strcmp(argv[i], "--bios-dir") == 0 && i + 1 < argc) bios_dir = argv[++i];
        else if (strcmp(argv[i], "--arch") == 0 && i + 1 < argc) arch = argv[++i];
        else if (strcmp(argv[i], "--append") == 0 && i + 1 < argc) append_str = argv[++i];
        else if (strcmp(argv[i], "--memory") == 0 && i + 1 < argc) memory_str = argv[++i];
        else if (strcmp(argv[i], "--timeout") == 0 && i + 1 < argc) timeout_sec = atoi(argv[++i]);
        else if (strcmp(argv[i], "--ktap") == 0) ktap_mode = true;
        else if (strcmp(argv[i], "--fail-on-oops") == 0) fail_on_oops = true;
        else if (strcmp(argv[i], "--junit-xml") == 0 && i + 1 < argc) junit_xml = argv[++i];
        else if (strcmp(argv[i], "--expect") == 0 && i + 1 < argc && n_expects < 64) expects[n_expects++] = argv[++i];
        else if (strcmp(argv[i], "--extra-arg") == 0 && i + 1 < argc && n_extra < 128) extra_args[n_extra++] = argv[++i];
        else {
            fprintf(stderr, "qemu_boot_runner: unknown arg: %s\n", argv[i]);
            return 2;
        }
    }

    char rf_root[PATH_MAX] = "";
    const char *env_rf = getenv("RUNFILES_DIR");
    if (!env_rf || !*env_rf) env_rf = getenv("TEST_SRCDIR");
    if (env_rf && *env_rf) {
        snprintf(rf_root, sizeof(rf_root), "%s", env_rf);
    } else {
        snprintf(rf_root, sizeof(rf_root), "%s.runfiles", argv[0]);
    }

    char manifest_path[PATH_MAX];
    if (manifest_override) snprintf(manifest_path, sizeof(manifest_path), "%s", manifest_override);
    else snprintf(manifest_path, sizeof(manifest_path), "%s.manifest", argv[0]);

    FILE *mf = fopen(manifest_path, "rb");
    if (mf) {
        char line[4096];
        while (fgets(line, sizeof(line), mf)) {
            size_t l = strlen(line);
            while (l > 0 && (line[l - 1] == '\n' || line[l - 1] == '\r')) line[--l] = '\0';
            if (l == 0 || line[0] == '#') continue;
            char *eq = strchr(line, '=');
            if (!eq) continue;
            *eq = '\0';
            const char *k = line, *v = eq + 1;
            if (strcmp(k, "QEMU") == 0 && !qemu_bin) qemu_bin = resolve_rf(rf_root, v);
            else if (strcmp(k, "KERNEL") == 0 && !kernel_path) kernel_path = resolve_rf(rf_root, v);
            else if (strcmp(k, "INITRAMFS") == 0 && !initramfs_path && *v) initramfs_path = resolve_rf(rf_root, v);
            else if (strcmp(k, "DTB") == 0 && !dtb_path && *v) dtb_path = resolve_rf(rf_root, v);
            else if (strcmp(k, "BIOS_DIR_ANCHOR") == 0 && !bios_dir && *v) {
                char *anc = resolve_rf(rf_root, v);
                struct stat st;
                if (stat(anc, &st) == 0 && S_ISDIR(st.st_mode)) bios_dir = anc;
                else { bios_dir = dirname_dup(anc); free(anc); }
            }
            else if (strcmp(k, "ARCH") == 0) arch = strdup(v);
            else if (strcmp(k, "APPEND") == 0 && !append_str) append_str = strdup(v);
            else if (strcmp(k, "MEMORY") == 0) memory_str = strdup(v);
            else if (strcmp(k, "TIMEOUT") == 0) timeout_sec = atoi(v);
            else if (strcmp(k, "KTAP") == 0 && strcmp(v, "1") == 0) ktap_mode = true;
            else if (strcmp(k, "FAIL_ON_OOPS") == 0 && strcmp(v, "1") == 0) fail_on_oops = true;
            else if (strcmp(k, "EXPECT") == 0 && n_expects < 64) expects[n_expects++] = strdup(v);
            else if (strcmp(k, "EXTRA_ARG") == 0 && n_extra < 128) extra_args[n_extra++] = strdup(v);
        }
        fclose(mf);
    }

    if (!qemu_bin || !*qemu_bin) {
        fprintf(stderr, "qemu_boot_runner: missing QEMU executable (register //linux/toolchains:qemu_toolchain_type or pass qemu=...)\n");
        return 2;
    }

    char *qargv[256];
    int qa = 0;
    qargv[qa++] = (char *)qemu_bin;
    if (kernel_path && *kernel_path) {
        qargv[qa++] = "-nographic";
        qargv[qa++] = "-no-reboot";
        qargv[qa++] = "-accel";
        qargv[qa++] = "tcg";
        qargv[qa++] = "-m";
        qargv[qa++] = (char *)memory_str;
        if (bios_dir && *bios_dir) {
            qargv[qa++] = "-L";
            qargv[qa++] = (char *)bios_dir;
        }
        if (strcmp(arch, "arm64") == 0 || strcmp(arch, "aarch64") == 0) {
            qargv[qa++] = "-M"; qargv[qa++] = "virt";
            qargv[qa++] = "-cpu"; qargv[qa++] = "cortex-a53";
        } else if (strcmp(arch, "arm") == 0) {
            qargv[qa++] = "-M"; qargv[qa++] = "virt";
        } else if (strcmp(arch, "riscv") == 0 || strcmp(arch, "riscv64") == 0) {
            qargv[qa++] = "-M"; qargv[qa++] = "virt";
        }
        qargv[qa++] = "-kernel";
        qargv[qa++] = (char *)kernel_path;
        if (initramfs_path && *initramfs_path) {
            qargv[qa++] = "-initrd";
            qargv[qa++] = (char *)initramfs_path;
        }
        if (dtb_path && *dtb_path) {
            qargv[qa++] = "-dtb";
            qargv[qa++] = (char *)dtb_path;
        }
        if (append_str && *append_str) {
            qargv[qa++] = "-append";
            qargv[qa++] = (char *)append_str;
        }
    }
    for (int i = 0; i < n_extra && qa < 254; i++) {
        qargv[qa++] = (char *)extra_args[i];
    }
    qargv[qa] = NULL;

    int pfd[2];
    if (pipe(pfd) != 0) { perror("pipe"); return 1; }

    pid_t pid = fork();
    if (pid < 0) { perror("fork"); return 1; }
    if (pid == 0) {
        setpgid(0, 0);
        close(pfd[0]);
        dup2(pfd[1], STDOUT_FILENO);
        dup2(pfd[1], STDERR_FILENO);
        close(pfd[1]);
        execv(qemu_bin, qargv);
        fprintf(stderr, "qemu_boot_runner: execv(%s) failed: %s\n", qemu_bin, strerror(errno));
        _exit(127);
    }

    close(pfd[1]);
    fcntl(pfd[0], F_SETFL, O_NONBLOCK);

    bool matched[64];
    memset(matched, 0, sizeof(matched));
    int matched_count = 0;

    size_t log_cap = 65536, log_len = 0;
    char *log_buf = malloc(log_cap);
    log_buf[0] = '\0';

    int64_t deadline = now_ms() + (int64_t)timeout_sec * 1000LL;
    bool timed_out = false;
    bool eof = false;
    const char *crash_hit = NULL;

    while (!eof) {
        int64_t rem = deadline - now_ms();
        if (rem <= 0) { timed_out = true; break; }
        struct pollfd fds = { .fd = pfd[0], .events = POLLIN | POLLHUP };
        int pr = poll(&fds, 1, rem > 500 ? 500 : (int)rem);
        if (pr < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (pr > 0 && (fds.revents & (POLLIN | POLLHUP))) {
            char chunk[4096];
            ssize_t r = read(pfd[0], chunk, sizeof(chunk));
            if (r > 0) {
                fwrite(chunk, 1, (size_t)r, stdout);
                fflush(stdout);
                if (log_len + (size_t)r + 1 > log_cap) {
                    log_cap = (log_cap + (size_t)r + 1) * 2;
                    log_buf = realloc(log_buf, log_cap);
                }
                memcpy(log_buf + log_len, chunk, (size_t)r);
                log_len += (size_t)r;
                log_buf[log_len] = '\0';

                if (fail_on_oops && !crash_hit) {
                    crash_hit = detect_kernel_crash(log_buf);
                }
                for (int i = 0; i < n_expects; i++) {
                    if (!matched[i] && strstr(log_buf, expects[i]) != NULL) {
                        matched[i] = true;
                        matched_count++;
                    }
                }
                if (!ktap_mode && n_expects > 0 && matched_count == n_expects) {
                    break;
                }
                if (ktap_mode && crash_hit) {
                    break;
                }
            } else if (r == 0) {
                eof = true;
            }
        }
    }
    close(pfd[0]);

    kill(-pid, SIGTERM);
    int status = 0;
    bool reaped = false;
    for (int i = 0; i < 20; i++) {
        pid_t w = waitpid(pid, &status, WNOHANG);
        if (w == pid) { reaped = true; break; }
        struct timespec ts = { .tv_sec = 0, .tv_nsec = 50000000L };
        nanosleep(&ts, NULL);
    }
    if (!reaped) {
        kill(-pid, SIGKILL);
        waitpid(pid, &status, 0);
    }

    if (ktap_mode) {
        ktap_case_t *cases = NULL;
        size_t n_cases = 0, n_pass = 0, n_fail = 0, n_skip = 0;
        parse_ktap_log(log_buf, &cases, &n_cases, &n_pass, &n_fail, &n_skip);
        if (junit_xml && *junit_xml) {
            write_junit_xml(junit_xml, cases, n_cases, n_fail, n_skip, crash_hit);
        }
        bool ok = (!crash_hit) && (n_cases > 0) && (n_fail == 0) && (matched_count == n_expects);
        printf("\n[qemu_boot_runner/kunit] %s: cases=%zu pass=%zu fail=%zu skip=%zu%s%s\n",
               ok ? "PASS" : "FAIL", n_cases, n_pass, n_fail, n_skip,
               crash_hit ? " CRASH=" : "", crash_hit ? crash_hit : "");
        for (size_t i = 0; i < n_cases; i++) free(cases[i].name);
        free(cases);
        free(log_buf);
        return ok ? 0 : 1;
    }

    if (fail_on_oops && crash_hit) {
        fprintf(stderr, "\n[qemu_boot_runner] FAIL (KERNEL_CRASH): detected '%s'\n", crash_hit);
        free(log_buf);
        return 1;
    }

    if (n_expects > 0 && matched_count == n_expects) {
        printf("\n[qemu_boot_runner] PASS: matched all %d expected serial marker(s).\n", n_expects);
        free(log_buf);
        return 0;
    }

    if (n_expects == 0 && !timed_out && WIFEXITED(status) && WEXITSTATUS(status) == 0) {
        printf("\n[qemu_boot_runner] PASS: QEMU exited cleanly (status 0).\n");
        free(log_buf);
        return 0;
    }

    fprintf(stderr, "\n[qemu_boot_runner] FAIL (%s): matched %d/%d expected marker(s):\n",
            timed_out ? "TIMEOUT" : "MISSING_MARKER", matched_count, n_expects);
    for (int i = 0; i < n_expects; i++) {
        fprintf(stderr, "  [%s] %s\n", matched[i] ? "OK" : "MISSING", expects[i]);
    }
    free(log_buf);
    return 1;
}
