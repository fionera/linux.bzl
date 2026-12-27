#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

/* Compact self-contained SHA-256 for cryptographic auto.conf drift verification */
typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t data[64];
    size_t datalen;
} sha256_ctx_t;

static const uint32_t K256[64] = {
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
};

static inline uint32_t rotr32(uint32_t x, uint32_t n) { return (x >> n) | (x << (32 - n)); }

static void sha256_transform(sha256_ctx_t *ctx, const uint8_t d[64]) {
    uint32_t m[64];
    for (int i = 0; i < 16; i++)
        m[i] = ((uint32_t)d[i*4]<<24)|((uint32_t)d[i*4+1]<<16)|((uint32_t)d[i*4+2]<<8)|((uint32_t)d[i*4+3]);
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = rotr32(m[i-15],7) ^ rotr32(m[i-15],18) ^ (m[i-15]>>3);
        uint32_t s1 = rotr32(m[i-2],17) ^ rotr32(m[i-2],19) ^ (m[i-2]>>10);
        m[i] = m[i-16] + s0 + m[i-7] + s1;
    }
    uint32_t a=ctx->state[0],b=ctx->state[1],c=ctx->state[2],d0=ctx->state[3];
    uint32_t e=ctx->state[4],f=ctx->state[5],g=ctx->state[6],h=ctx->state[7];
    for (int i = 0; i < 64; i++) {
        uint32_t S1 = rotr32(e,6)^rotr32(e,11)^rotr32(e,25);
        uint32_t ch = (e&f) ^ ((~e)&g);
        uint32_t t1 = h + S1 + ch + K256[i] + m[i];
        uint32_t S0 = rotr32(a,2)^rotr32(a,13)^rotr32(a,22);
        uint32_t maj = (a&b)^(a&c)^(b&c);
        uint32_t t2 = S0 + maj;
        h=g; g=f; f=e; e=d0+t1; d0=c; c=b; b=a; a=t1+t2;
    }
    ctx->state[0]+=a; ctx->state[1]+=b; ctx->state[2]+=c; ctx->state[3]+=d0;
    ctx->state[4]+=e; ctx->state[5]+=f; ctx->state[6]+=g; ctx->state[7]+=h;
}

static void sha256_init(sha256_ctx_t *ctx) {
    ctx->datalen = 0; ctx->bitlen = 0;
    ctx->state[0]=0x6a09e667; ctx->state[1]=0xbb67ae85; ctx->state[2]=0x3c6ef372; ctx->state[3]=0xa54ff53a;
    ctx->state[4]=0x510e527f; ctx->state[5]=0x9b05688c; ctx->state[6]=0x1f83d9ab; ctx->state[7]=0x5be0cd19;
}

static void sha256_update(sha256_ctx_t *ctx, const uint8_t *data, size_t len) {
    for (size_t i = 0; i < len; i++) {
        ctx->data[ctx->datalen++] = data[i];
        if (ctx->datalen == 64) {
            sha256_transform(ctx, ctx->data);
            ctx->bitlen += 512;
            ctx->datalen = 0;
        }
    }
}

static void sha256_final_hex(sha256_ctx_t *ctx, char hex[65]) {
    size_t i = ctx->datalen;
    ctx->data[i++] = 0x80;
    if (i > 56) {
        while (i < 64) ctx->data[i++] = 0;
        sha256_transform(ctx, ctx->data);
        i = 0;
    }
    while (i < 56) ctx->data[i++] = 0;
    ctx->bitlen += ctx->datalen * 8;
    for (int j = 7; j >= 0; j--) ctx->data[56 + (7 - j)] = (uint8_t)(ctx->bitlen >> (j * 8));
    sha256_transform(ctx, ctx->data);
    static const char *H = "0123456789abcdef";
    for (int j = 0; j < 8; j++) {
        for (int k = 7; k >= 0; k--)
            hex[j * 8 + (7 - k)] = H[(ctx->state[j] >> (k * 4)) & 0xf];
    }
    hex[64] = '\0';
}

static int cmp_strptr(const void *a, const void *b) {
    return strcmp(*(const char *const *)a, *(const char *const *)b);
}

static int verify_autoconf_sha256(const char *path, const char *expected_hex, const char *sync_hint) {
    FILE *f = fopen(path, "rb");
    if (!f) {
        fprintf(stderr, "kbuild_exec_runner: cannot open %s for SHA-256 check\n", path);
        return 1;
    }
    char **lines = NULL;
    size_t n = 0, cap = 0;
    char buf[8192];
    while (fgets(buf, sizeof(buf), f)) {
        size_t l = strlen(buf);
        while (l > 0 && (buf[l - 1] == '\n' || buf[l - 1] == '\r')) buf[--l] = '\0';
        if (l == 0 || buf[0] == '#') continue;
        if (n == cap) {
            cap = cap ? cap * 2 : 512;
            lines = realloc(lines, cap * sizeof(char *));
        }
        lines[n++] = strdup(buf);
    }
    fclose(f);
    qsort(lines, n, sizeof(char *), cmp_strptr);
    sha256_ctx_t ctx;
    sha256_init(&ctx);
    for (size_t i = 0; i < n; i++) {
        sha256_update(&ctx, (const uint8_t *)lines[i], strlen(lines[i]));
        uint8_t nl = '\n';
        sha256_update(&ctx, &nl, 1);
        free(lines[i]);
    }
    free(lines);
    char actual[65];
    sha256_final_hex(&ctx, actual);
    if (strcmp(actual, expected_hex) != 0) {
        fprintf(stderr,
            "\nERROR: Kernel configuration drifted from exported static Bazel graph!\n"
            "  File:     %s\n"
            "  Expected: %s\n"
            "  Actual:   %s\n"
            "  Action:   Re-run %s\n\n",
            path, expected_hex, actual, (sync_hint && *sync_hint) ? sync_hint : "bazel run //<kernel>:sync");
        return 1;
    }
    return 0;
}


typedef struct {
    char *key;
    char *val;
} kv_t;

static int verify_kconfig_fragments(const char *dot_config, const char **frags, int n_frags) {
    FILE *cf = fopen(dot_config, "rb");
    if (!cf) {
        fprintf(stderr, "kbuild_exec_runner: cannot open %s for fragment verification\n", dot_config);
        return 1;
    }
    kv_t *kvs = NULL;
    size_t n_kv = 0, cap_kv = 0;
    char line[8192];
    while (fgets(line, sizeof(line), cf)) {
        size_t l = strlen(line);
        while (l > 0 && (line[l - 1] == '\n' || line[l - 1] == '\r')) line[--l] = '\0';
        char key[512] = "", val[4096] = "";
        if (strncmp(line, "CONFIG_", 7) == 0) {
            char *eq = strchr(line, '=');
            if (!eq) continue;
            size_t kl = (size_t)(eq - line);
            if (kl >= sizeof(key)) kl = sizeof(key) - 1;
            memcpy(key, line, kl); key[kl] = '\0';
            snprintf(val, sizeof(val), "%s", eq + 1);
        } else if (strncmp(line, "# CONFIG_", 9) == 0) {
            const char *suf = strstr(line + 9, " is not set");
            if (!suf) continue;
            size_t kl = (size_t)(suf - (line + 2));
            if (kl >= sizeof(key)) kl = sizeof(key) - 1;
            memcpy(key, line + 2, kl); key[kl] = '\0';
            snprintf(val, sizeof(val), "n");
        } else {
            continue;
        }
        if (n_kv == cap_kv) {
            cap_kv = cap_kv ? cap_kv * 2 : 512;
            kvs = realloc(kvs, cap_kv * sizeof(kv_t));
        }
        kvs[n_kv].key = strdup(key);
        kvs[n_kv].val = strdup(val);
        n_kv++;
    }
    fclose(cf);

    int failures = 0;
    for (int fi = 0; fi < n_frags; fi++) {
        FILE *ff = fopen(frags[fi], "rb");
        if (!ff) {
            fprintf(stderr, "kbuild_exec_runner: cannot open fragment %s\n", frags[fi]);
            failures++;
            continue;
        }
        int lineno = 0;
        while (fgets(line, sizeof(line), ff)) {
            lineno++;
            size_t l = strlen(line);
            while (l > 0 && (line[l - 1] == '\n' || line[l - 1] == '\r')) line[--l] = '\0';
            if (strstr(line, "# nocheck") != NULL) continue;
            char want_key[512] = "", want_val[4096] = "";
            if (strncmp(line, "CONFIG_", 7) == 0) {
                char *eq = strchr(line, '=');
                if (!eq) continue;
                size_t kl = (size_t)(eq - line);
                while (kl > 0 && (line[kl - 1] == ' ' || line[kl - 1] == '\t')) kl--;
                if (kl >= sizeof(want_key)) kl = sizeof(want_key) - 1;
                memcpy(want_key, line, kl); want_key[kl] = '\0';
                const char *vp = eq + 1;
                while (*vp == ' ' || *vp == '\t') vp++;
                snprintf(want_val, sizeof(want_val), "%s", vp);
                size_t vl = strlen(want_val);
                while (vl > 0 && (want_val[vl - 1] == ' ' || want_val[vl - 1] == '\t')) want_val[--vl] = '\0';
            } else if (strncmp(line, "# CONFIG_", 9) == 0) {
                const char *suf = strstr(line + 9, " is not set");
                if (!suf) continue;
                size_t kl = (size_t)(suf - (line + 2));
                if (kl >= sizeof(want_key)) kl = sizeof(want_key) - 1;
                memcpy(want_key, line + 2, kl); want_key[kl] = '\0';
                snprintf(want_val, sizeof(want_val), "n");
            } else {
                continue;
            }
            /* Look up last occurrence in .config */
            const char *actual = "<unset>";
            for (size_t k = 0; k < n_kv; k++) {
                if (strcmp(kvs[k].key, want_key) == 0) actual = kvs[k].val;
            }
            /* Treat unset as "n" for `# CONFIG_X is not set` checks */
            int ok = (strcmp(want_val, actual) == 0) ||
                     (strcmp(want_val, "n") == 0 && strcmp(actual, "<unset>") == 0);
            if (!ok) {
                fprintf(stderr,
                    "ERROR: Kconfig fragment option dropped or overridden!\n"
                    "  Fragment: %s:%d\n"
                    "  Symbol:   %s\n"
                    "  Wanted:   %s\n"
                    "  Actual:   %s\n"
                    "  Hint:     Fix missing Kconfig dependencies or annotate line with '# nocheck'.\n",
                    frags[fi], lineno, want_key, want_val, actual);
                failures++;
            }
        }
        fclose(ff);
    }

    for (size_t k = 0; k < n_kv; k++) { free(kvs[k].key); free(kvs[k].val); }
    free(kvs);
    return failures ? 1 : 0;
}

static void mkdir_p(const char *path) {
    if (!path || !*path || strcmp(path, ".") == 0) return;
    char tmp[PATH_MAX];
    snprintf(tmp, sizeof(tmp), "%s", path);
    size_t len = strlen(tmp);
    while (len > 1 && tmp[len - 1] == '/') tmp[--len] = '\0';
    for (char *p = tmp + (tmp[0] == '/' ? 1 : 0); *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (tmp[0]) mkdir(tmp, 0755);
            *p = '/';
        }
    }
    if (tmp[0]) mkdir(tmp, 0755);
}

static void mkdir_parent(const char *path) {
    const char *slash = strrchr(path, '/');
    if (!slash) return;
    char dir[PATH_MAX];
    size_t n = (size_t)(slash - path);
    if (n == 0 || n >= sizeof(dir)) return;
    memcpy(dir, path, n);
    dir[n] = '\0';
    mkdir_p(dir);
}

static char *make_abs(const char *cwd, const char *p) {
    if (p[0] == '/') return strdup(p);
    size_t n = strlen(cwd) + 1 + strlen(p) + 1;
    char *r = malloc(n);
    snprintf(r, n, "%s/%s", cwd, p);
    return r;
}

static int copy_file_raw(const char *src, const char *dst) {
    mkdir_parent(dst);
    int in = open(src, O_RDONLY);
    if (in < 0) return -1;
    struct stat st;
    fstat(in, &st);
    int out = open(dst, O_WRONLY | O_CREAT | O_TRUNC, (st.st_mode & 0777) | 0600);
    if (out < 0) { close(in); return -1; }
    char buf[32768];
    ssize_t r;
    while ((r = read(in, buf, sizeof(buf))) > 0) {
        ssize_t off = 0;
        while (off < r) {
            ssize_t w = write(out, buf + off, (size_t)(r - off));
            if (w <= 0) { close(in); close(out); return -1; }
            off += w;
        }
    }
    close(in);
    close(out);
    return 0;
}

int main(int argc, char **argv) {
    const char *chdir_rel = NULL;
    const char *out_path = NULL;
    const char *out_rel = NULL;
    char derived_chdir[PATH_MAX] = "";
    const char *stdout_path = NULL;
    const char *stdin_path = NULL;
    const char *verify_file = NULL;
    const char *verify_sha = NULL;
    const char *sync_hint = NULL;
    const char *verify_dot_config = NULL;
    const char *verify_frags[128]; int n_verify_frags = 0;
    const char *mkdirs[256]; int n_mkdirs = 0;
    const char *shims[256]; int n_shims = 0;
    const char *multicalls[64]; int n_multicalls = 0;
    const char *envs[256]; int n_envs = 0;
    const char *copies_in[64]; int n_copies_in = 0;
    const char *copy_pair_src[64]; const char *copy_pair_dst[64]; int n_copy_pairs = 0;
    const char *copies_out[64]; int n_copies_out = 0;
    const char *unlinks[64]; int n_unlinks = 0;
    const char *mkdir_parents[64]; int n_mkdir_parents = 0;

    int sep = -1;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--") == 0) { sep = i; break; }
        else if (strcmp(argv[i], "--chdir") == 0 && i + 1 < argc) chdir_rel = argv[++i];
        else if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) out_path = argv[++i];
        else if (strcmp(argv[i], "--out-rel") == 0 && i + 1 < argc) out_rel = argv[++i];
        else if (strcmp(argv[i], "--mkdir-parent") == 0 && i + 1 < argc && n_mkdir_parents < 64) mkdir_parents[n_mkdir_parents++] = argv[++i];
        else if (strcmp(argv[i], "--copy-in-pair") == 0 && i + 2 < argc && n_copy_pairs < 64) { copy_pair_src[n_copy_pairs] = argv[++i]; copy_pair_dst[n_copy_pairs] = argv[++i]; n_copy_pairs++; }
        else if (strcmp(argv[i], "--stdout") == 0 && i + 1 < argc) stdout_path = argv[++i];
        else if (strcmp(argv[i], "--stdin") == 0 && i + 1 < argc) stdin_path = argv[++i];
        else if (strcmp(argv[i], "--verify-autoconf") == 0 && i + 2 < argc) { verify_file = argv[++i]; verify_sha = argv[++i]; }
        else if (strcmp(argv[i], "--sync-hint") == 0 && i + 1 < argc) sync_hint = argv[++i];
        else if (strcmp(argv[i], "--verify-dot-config") == 0 && i + 1 < argc) verify_dot_config = argv[++i];
        else if (strcmp(argv[i], "--verify-fragment") == 0 && i + 1 < argc && n_verify_frags < 128) verify_frags[n_verify_frags++] = argv[++i];
        else if (strcmp(argv[i], "--mkdir") == 0 && i + 1 < argc && n_mkdirs < 256) mkdirs[n_mkdirs++] = argv[++i];
        else if (strcmp(argv[i], "--shim") == 0 && i + 1 < argc && n_shims < 256) shims[n_shims++] = argv[++i];
        else if (strcmp(argv[i], "--multicall") == 0 && i + 1 < argc && n_multicalls < 64) multicalls[n_multicalls++] = argv[++i];
        else if (strcmp(argv[i], "--env") == 0 && i + 1 < argc && n_envs < 256) envs[n_envs++] = argv[++i];
        else if (strcmp(argv[i], "--copy-in") == 0 && i + 1 < argc && n_copies_in < 64) copies_in[n_copies_in++] = argv[++i];
        else if (strcmp(argv[i], "--copy-out") == 0 && i + 1 < argc && n_copies_out < 64) copies_out[n_copies_out++] = argv[++i];
        else if (strcmp(argv[i], "--unlink") == 0 && i + 1 < argc && n_unlinks < 64) unlinks[n_unlinks++] = argv[++i];
        else { fprintf(stderr, "kbuild_exec_runner: unknown arg %s\n", argv[i]); return 2; }
    }

    if (sep < 0 || sep + 1 >= argc) {
        fprintf(stderr, "kbuild_exec_runner: missing -- <exe> [args...]\n");
        return 2;
    }

    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof(cwd))) { perror("getcwd"); return 1; }

    if (!chdir_rel && out_path && out_rel && *out_rel) {
        size_t ol = strlen(out_path), rl = strlen(out_rel);
        if (ol > rl + 1 && out_path[ol - rl - 1] == '/' && strcmp(out_path + ol - rl, out_rel) == 0) {
            size_t dl = ol - rl - 1;
            if (dl < sizeof(derived_chdir)) {
                memcpy(derived_chdir, out_path, dl);
                derived_chdir[dl] = '\0';
                chdir_rel = derived_chdir;
            }
        }
    }

    for (int i = 0; i < n_mkdirs; i++) mkdir_p(mkdirs[i]);
    for (int i = 0; i < n_mkdir_parents; i++) mkdir_parent(mkdir_parents[i]);
    for (int i = 0; i < n_unlinks; i++) unlink(unlinks[i]);
    if (chdir_rel && *chdir_rel) mkdir_p(chdir_rel);

    for (int i = 0; i < n_copy_pairs; i++) {
        if (copy_file_raw(copy_pair_src[i], copy_pair_dst[i]) != 0) {
            fprintf(stderr, "kbuild_exec_runner: copy-in-pair %s -> %s failed\n", copy_pair_src[i], copy_pair_dst[i]);
            return 1;
        }
    }

    for (int i = 0; i < n_copies_in; i++) {
        const char *eq = strchr(copies_in[i], '=');
        if (!eq) continue;
        char src[PATH_MAX];
        size_t l = (size_t)(eq - copies_in[i]);
        memcpy(src, copies_in[i], l); src[l] = '\0';
        if (copy_file_raw(src, eq + 1) != 0) {
            fprintf(stderr, "kbuild_exec_runner: copy-in %s -> %s failed\n", src, eq + 1);
            return 1;
        }
    }

    /* Populate sealed action-private $SHIM_DIR if any shims or multicalls requested */
    char shim_dir[PATH_MAX] = "";
    if (n_shims > 0 || n_multicalls > 0) {
        snprintf(shim_dir, sizeof(shim_dir), "%s/.rl_shim_%ld", cwd, (long)getpid());
        mkdir_p(shim_dir);
        for (int i = 0; i < n_multicalls; i++) {
            const char *eq = strchr(multicalls[i], '=');
            if (!eq) continue;
            char bin[PATH_MAX];
            size_t bl = (size_t)(eq - multicalls[i]);
            memcpy(bin, multicalls[i], bl); bin[bl] = '\0';
            char *abs_bin = make_abs(cwd, bin);
            char *names = strdup(eq + 1);
            for (char *tok = strtok(names, ","); tok; tok = strtok(NULL, ",")) {
                char dst[PATH_MAX];
                snprintf(dst, sizeof(dst), "%s/%s", shim_dir, tok);
                unlink(dst);
                if (symlink(abs_bin, dst) != 0) {}
            }
            free(names);
            free(abs_bin);
        }
        for (int i = 0; i < n_shims; i++) {
            const char *eq = strchr(shims[i], '=');
            if (!eq) continue;
            char name[256];
            size_t nl = (size_t)(eq - shims[i]);
            if (nl >= sizeof(name)) continue;
            memcpy(name, shims[i], nl); name[nl] = '\0';
            char *abs_bin = make_abs(cwd, eq + 1);
            char dst[PATH_MAX];
            snprintf(dst, sizeof(dst), "%s/%s", shim_dir, name);
            unlink(dst);
            if (symlink(abs_bin, dst) != 0) {}
            free(abs_bin);
        }
        setenv("PATH", shim_dir, 1);
        char sh_path[PATH_MAX];
        snprintf(sh_path, sizeof(sh_path), "%s/bash", shim_dir);
        if (access(sh_path, X_OK) == 0) {
            setenv("SHELL", sh_path, 1);
            setenv("CONFIG_SHELL", sh_path, 1);
        }
    }

    for (int i = 0; i < n_envs; i++) {
        char *dup = strdup(envs[i]);
        char *eq = strchr(dup, '=');
        if (eq) {
            *eq = '\0';
            /* Support @SHIM_DIR@ placeholder in env values */
            if (shim_dir[0] && strstr(eq + 1, "@SHIM_DIR@")) {
                char expanded[8192];
                const char *s = eq + 1;
                char *out = expanded;
                size_t rem = sizeof(expanded) - 1;
                while (*s && rem > 0) {
                    const char *m = strstr(s, "@SHIM_DIR@");
                    if (!m) {
                        size_t n = strlen(s);
                        if (n > rem) n = rem;
                        memcpy(out, s, n); out += n; rem -= n;
                        break;
                    }
                    size_t n = (size_t)(m - s);
                    if (n > rem) n = rem;
                    memcpy(out, s, n); out += n; rem -= n;
                    size_t sl = strlen(shim_dir);
                    if (sl > rem) sl = rem;
                    memcpy(out, shim_dir, sl); out += sl; rem -= sl;
                    s = m + 10;
                }
                *out = '\0';
                setenv(dup, expanded, 1);
            } else {
                setenv(dup, eq + 1, 1);
            }
        }
        free(dup);
    }

    char *exe_abs = make_abs(cwd, argv[sep + 1]);
    int child_argc = argc - (sep + 1);
    char **child_argv = calloc((size_t)(child_argc + 1), sizeof(char *));
    child_argv[0] = exe_abs;
    for (int i = 1; i < child_argc; i++) child_argv[i] = argv[sep + 1 + i];
    child_argv[child_argc] = NULL;

    pid_t pid = fork();
    if (pid < 0) { perror("fork"); return 1; }
    if (pid == 0) {
        if (stdin_path) {
            int fd = open(stdin_path, O_RDONLY);
            if (fd < 0) { perror("open stdin"); _exit(127); }
            dup2(fd, STDIN_FILENO);
            close(fd);
        }
        if (stdout_path) {
            mkdir_parent(stdout_path);
            int fd = open(stdout_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
            if (fd < 0) { perror("open stdout"); _exit(127); }
            dup2(fd, STDOUT_FILENO);
            close(fd);
        }
        if (chdir_rel && *chdir_rel && strcmp(chdir_rel, ".") != 0) {
            if (chdir(chdir_rel) != 0) { perror("chdir"); _exit(127); }
        }
        execv(exe_abs, child_argv);
        fprintf(stderr, "kbuild_exec_runner: execv(%s): %s\n", exe_abs, strerror(errno));
        _exit(127);
    }

    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    free(child_argv);
    free(exe_abs);

    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    }

    for (int i = 0; i < n_copies_out; i++) {
        const char *eq = strchr(copies_out[i], '=');
        if (!eq) continue;
        char src[PATH_MAX];
        size_t l = (size_t)(eq - copies_out[i]);
        memcpy(src, copies_out[i], l); src[l] = '\0';
        if (copy_file_raw(src, eq + 1) != 0) {
            fprintf(stderr, "kbuild_exec_runner: copy-out %s -> %s failed\n", src, eq + 1);
            return 1;
        }
    }

    if (verify_dot_config && n_verify_frags > 0) {
        if (verify_kconfig_fragments(verify_dot_config, verify_frags, n_verify_frags) != 0) {
            return 1;
        }
    }
    if (verify_file && verify_sha && *verify_sha) {
        if (verify_autoconf_sha256(verify_file, verify_sha, sync_hint) != 0) {
            return 1;
        }
    }

    return 0;
}
