#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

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

/* Purely lexical path normalization (sandbox-symlink safe; never calls realpath!). */
static void lexical_normpath(const char *in, char *out, size_t out_sz) {
    const char *segs[512];
    size_t slens[512];
    int nseg = 0;
    bool is_abs = (in[0] == '/');
    const char *p = in;
    while (*p) {
        while (*p == '/') p++;
        if (!*p) break;
        const char *start = p;
        while (*p && *p != '/') p++;
        size_t len = (size_t)(p - start);
        if (len == 1 && start[0] == '.') {
            continue;
        }
        if (len == 2 && start[0] == '.' && start[1] == '.') {
            if (nseg > 0 && !(slens[nseg - 1] == 2 && segs[nseg - 1][0] == '.' && segs[nseg - 1][1] == '.')) {
                nseg--;
            } else if (!is_abs && nseg < 512) {
                segs[nseg] = start;
                slens[nseg] = len;
                nseg++;
            }
            continue;
        }
        if (nseg < 512) {
            segs[nseg] = start;
            slens[nseg] = len;
            nseg++;
        }
    }
    size_t pos = 0;
    if (is_abs && pos + 1 < out_sz) out[pos++] = '/';
    for (int i = 0; i < nseg; i++) {
        if (i > 0 && pos + 1 < out_sz) out[pos++] = '/';
        size_t copy = slens[i];
        if (pos + copy >= out_sz) copy = out_sz - pos - 1;
        memcpy(out + pos, segs[i], copy);
        pos += copy;
    }
    if (pos == 0 && out_sz >= 2) out[pos++] = '.';
    out[pos] = '\0';
}

/* Open-addressed string hash set for parsed -MMD dependencies. */
typedef struct {
    char **keys;
    size_t cap;
    size_t len;
} strset_t;

static uint64_t fnv1a(const char *s) {
    uint64_t h = 1469598103934665603ULL;
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        h ^= (uint64_t)*p;
        h *= 1099511628211ULL;
    }
    return h;
}

static void strset_init(strset_t *st, size_t cap) {
    st->cap = cap;
    st->len = 0;
    st->keys = calloc(cap, sizeof(char *));
}

static void strset_grow(strset_t *st) {
    size_t ncap = st->cap * 2;
    char **nkeys = calloc(ncap, sizeof(char *));
    for (size_t i = 0; i < st->cap; i++) {
        if (!st->keys[i]) continue;
        size_t idx = (size_t)(fnv1a(st->keys[i]) & (ncap - 1));
        while (nkeys[idx]) idx = (idx + 1) & (ncap - 1);
        nkeys[idx] = st->keys[i];
    }
    free(st->keys);
    st->keys = nkeys;
    st->cap = ncap;
}

static void strset_add(strset_t *st, const char *s) {
    if ((st->len + 1) * 2 >= st->cap) strset_grow(st);
    size_t idx = (size_t)(fnv1a(s) & (st->cap - 1));
    while (st->keys[idx]) {
        if (strcmp(st->keys[idx], s) == 0) return;
        idx = (idx + 1) & (st->cap - 1);
    }
    st->keys[idx] = strdup(s);
    st->len++;
}

static bool strset_has(const strset_t *st, const char *s) {
    size_t idx = (size_t)(fnv1a(s) & (st->cap - 1));
    while (st->keys[idx]) {
        if (strcmp(st->keys[idx], s) == 0) return true;
        idx = (idx + 1) & (st->cap - 1);
    }
    return false;
}

static void parse_depfile(const char *path, const char *cwd, const char *chdir_rel, strset_t *used) {
    FILE *f = fopen(path, "rb");
    if (!f) return;
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (sz <= 0) {
        fclose(f);
        return;
    }
    char *buf = malloc((size_t)sz + 1);
    size_t nr = fread(buf, 1, (size_t)sz, f);
    buf[nr] = '\0';
    fclose(f);

    size_t cwd_len = strlen(cwd);
    char *p = buf;
    char tok[PATH_MAX];
    char joined[PATH_MAX];
    char norm[PATH_MAX];

    /* Handle both single-rule GCC/Clang -MMD files AND multi-rule rustc --emit=dep-info files */
    while (*p) {
        /* Skip leading blank lines */
        while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
        if (!*p) break;

        /* Skip target(s) up to unescaped ':' followed by whitespace or EOL */
        while (*p && *p != '\n') {
            if (*p == '\\' && p[1]) {
                p += 2;
                continue;
            }
            if (*p == ':' && (p[1] == '\0' || isspace((unsigned char)p[1]))) {
                p++;
                break;
            }
            p++;
        }

        /* Read prerequisite tokens on this rule (crossing backslash-newline continuations) */
        while (*p) {
            while (*p) {
                if (*p == '\\' && (p[1] == '\n' || (p[1] == '\r' && p[2] == '\n'))) {
                    p += (p[1] == '\r') ? 3 : 2;
                } else if (*p == ' ' || *p == '\t' || *p == '\r') {
                    p++;
                } else {
                    break;
                }
            }
            if (!*p || *p == '\n') {
                if (*p == '\n') p++;
                break;
            }
            size_t tlen = 0;
            while (*p && *p != '\n') {
                if (*p == '\\' && (p[1] == '\n' || (p[1] == '\r' && p[2] == '\n'))) {
                    break;
                }
                if (*p == '\\' && (p[1] == ' ' || p[1] == '\\' || p[1] == '#' || p[1] == '$')) {
                    if (tlen + 1 < sizeof(tok)) tok[tlen++] = p[1];
                    p += 2;
                    continue;
                }
                if (isspace((unsigned char)*p)) break;
                if (tlen + 1 < sizeof(tok)) tok[tlen++] = *p;
                p++;
            }
            tok[tlen] = '\0';
            if (tlen == 0) continue;

            const char *rel = tok;
            if (tok[0] == '/') {
                if (strncmp(tok, cwd, cwd_len) == 0 && tok[cwd_len] == '/') {
                    rel = tok + cwd_len + 1;
                }
            } else if (chdir_rel && *chdir_rel && strcmp(chdir_rel, ".") != 0) {
                snprintf(joined, sizeof(joined), "%s/%s", chdir_rel, tok);
                rel = joined;
            }
            lexical_normpath(rel, norm, sizeof(norm));
            strset_add(used, norm);
        }
    }
    free(buf);
}

static void create_include_dirs_from_args(int argc, char **argv, const char *base_dir) {
    char pathbuf[PATH_MAX];
    for (int i = 0; i < argc; i++) {
        const char *dir = NULL;
        if (strncmp(argv[i], "-I", 2) == 0) {
            if (argv[i][2] != '\0') dir = argv[i] + 2;
            else if (i + 1 < argc) dir = argv[++i];
        } else if (strcmp(argv[i], "-isystem") == 0 && i + 1 < argc) {
            dir = argv[++i];
        } else if (strncmp(argv[i], "-isystem", 8) == 0 && argv[i][8] != '\0') {
            dir = argv[i] + 8;
        }
        if (dir && dir[0] != '/' && dir[0] != '-' && dir[0] != '\0') {
            if (base_dir && *base_dir && strcmp(base_dir, ".") != 0) {
                snprintf(pathbuf, sizeof(pathbuf), "%s/%s", base_dir, dir);
                mkdir_p(pathbuf);
            } else {
                mkdir_p(dir);
            }
        }
    }
}

int main(int argc, char **argv) {
    const char *cc_path = NULL;
    const char *out_path = NULL;
    const char *depfile_path = NULL;
    const char *unused_out = NULL;
    const char *candidates_file = NULL;
    const char *chdir_rel = NULL;
    bool no_mkdir_i = false;
    bool set_objtree_env = false;

    const char *mkdirs[256];
    int n_mkdirs = 0;
    const char *apfs_restores[64];
    int n_apfs = 0;
    const char *envs[128];
    int n_envs = 0;

    int sep = -1;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--") == 0) {
            sep = i;
            break;
        } else if (strcmp(argv[i], "--cc") == 0 && i + 1 < argc) {
            cc_path = argv[++i];
        } else if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
            out_path = argv[++i];
        } else if (strcmp(argv[i], "--depfile") == 0 && i + 1 < argc) {
            depfile_path = argv[++i];
        } else if (strcmp(argv[i], "--unused-out") == 0 && i + 1 < argc) {
            unused_out = argv[++i];
        } else if (strcmp(argv[i], "--candidates-file") == 0 && i + 1 < argc) {
            candidates_file = argv[++i];
        } else if (strncmp(argv[i], "--candidates-file=", 18) == 0) {
            candidates_file = argv[i] + 18;
        } else if (strcmp(argv[i], "--chdir") == 0 && i + 1 < argc) {
            chdir_rel = argv[++i];
        } else if (strcmp(argv[i], "--no-mkdir-i") == 0) {
            no_mkdir_i = true;
        } else if (strcmp(argv[i], "--set-objtree-env") == 0) {
            set_objtree_env = true;
        } else if (strcmp(argv[i], "--mkdir") == 0 && i + 1 < argc && n_mkdirs < 256) {
            mkdirs[n_mkdirs++] = argv[++i];
        } else if (strcmp(argv[i], "--apfs-restore") == 0 && i + 1 < argc && n_apfs < 64) {
            apfs_restores[n_apfs++] = argv[++i];
        } else if (strcmp(argv[i], "--env") == 0 && i + 1 < argc && n_envs < 128) {
            envs[n_envs++] = argv[++i];
        } else {
            fprintf(stderr, "kbuild_cc_runner: unknown option: %s\n", argv[i]);
            return 2;
        }
    }

    if (!cc_path || sep < 0) {
        fprintf(stderr, "kbuild_cc_runner: missing --cc or -- <args...>\n");
        return 2;
    }

    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof(cwd))) {
        perror("getcwd");
        return 1;
    }

    if (out_path) mkdir_parent(out_path);
    if (depfile_path) mkdir_parent(depfile_path);
    if (unused_out) mkdir_parent(unused_out);
    for (int i = 0; i < n_mkdirs; i++) mkdir_p(mkdirs[i]);
    if (chdir_rel && *chdir_rel) mkdir_p(chdir_rel);

    /* Apply APFS case-collision restorations inside sandbox */
    for (int i = 0; i < n_apfs; i++) {
        const char *eq = strchr(apfs_restores[i], '=');
        if (!eq) continue;
        char renamed[PATH_MAX];
        size_t rlen = (size_t)(eq - apfs_restores[i]);
        if (rlen >= sizeof(renamed)) continue;
        memcpy(renamed, apfs_restores[i], rlen);
        renamed[rlen] = '\0';
        const char *canon = eq + 1;
        mkdir_parent(canon);
        char *abs_src = make_abs(cwd, renamed);
        unlink(canon);
        if (symlink(abs_src, canon) != 0 && errno != EEXIST) {
            fprintf(stderr, "kbuild_cc_runner: symlink %s -> %s: %s\n", abs_src, canon, strerror(errno));
        }
        free(abs_src);
    }

    int cc_argc = argc - (sep + 1);
    char **cc_args = argv + sep + 1;
    if (!no_mkdir_i) {
        create_include_dirs_from_args(cc_argc, cc_args, chdir_rel);
    }
    if (set_objtree_env) {
        char *abs_obj = (chdir_rel && *chdir_rel && strcmp(chdir_rel, ".") != 0) ? make_abs(cwd, chdir_rel) : strdup(cwd);
        setenv("OBJTREE", abs_obj, 1);
        free(abs_obj);
    }

    for (int i = 0; i < n_envs; i++) {
        char *dup = strdup(envs[i]);
        char *eq = strchr(dup, '=');
        if (eq) {
            *eq = '\0';
            setenv(dup, eq + 1, 1);
        }
        free(dup);
    }

    char *cc_abs = make_abs(cwd, cc_path);
    char **child_argv = calloc((size_t)(cc_argc + 2), sizeof(char *));
    child_argv[0] = cc_abs;
    for (int i = 0; i < cc_argc; i++) child_argv[i + 1] = cc_args[i];
    child_argv[cc_argc + 1] = NULL;

    pid_t pid = fork();
    if (pid < 0) {
        perror("fork");
        return 1;
    }
    if (pid == 0) {
        if (chdir_rel && *chdir_rel && strcmp(chdir_rel, ".") != 0) {
            if (chdir(chdir_rel) != 0) {
                fprintf(stderr, "kbuild_cc_runner: chdir(%s): %s\n", chdir_rel, strerror(errno));
                _exit(127);
            }
        }
        execv(cc_abs, child_argv);
        fprintf(stderr, "kbuild_cc_runner: execv(%s) failed: %s\n", cc_abs, strerror(errno));
        _exit(127);
    }

    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    free(child_argv);
    free(cc_abs);

    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    }

    /* Emit unused_inputs_list if requested */
    if (unused_out) {
        strset_t used;
        strset_init(&used, 2048);
        if (depfile_path) {
            parse_depfile(depfile_path, cwd, chdir_rel, &used);
        }
        /* Also mark APFS-renamed twins as used whenever their canonical name is in used */
        for (int i = 0; i < n_apfs; i++) {
            const char *eq = strchr(apfs_restores[i], '=');
            if (!eq) continue;
            char renamed[PATH_MAX], rnorm[PATH_MAX], cnorm[PATH_MAX];
            size_t rlen = (size_t)(eq - apfs_restores[i]);
            if (rlen >= sizeof(renamed)) continue;
            memcpy(renamed, apfs_restores[i], rlen);
            renamed[rlen] = '\0';
            lexical_normpath(renamed, rnorm, sizeof(rnorm));
            lexical_normpath(eq + 1, cnorm, sizeof(cnorm));
            if (strset_has(&used, cnorm)) strset_add(&used, rnorm);
        }

        FILE *outf = fopen(unused_out, "wb");
        if (!outf) {
            fprintf(stderr, "kbuild_cc_runner: cannot open unused-out %s: %s\n", unused_out, strerror(errno));
            return 1;
        }
        if (candidates_file) {
            FILE *cf = fopen(candidates_file, "rb");
            if (cf) {
                char line[PATH_MAX];
                char norm[PATH_MAX];
                while (fgets(line, sizeof(line), cf)) {
                    size_t n = strlen(line);
                    while (n > 0 && (line[n - 1] == '\n' || line[n - 1] == '\r')) line[--n] = '\0';
                    if (n == 0) continue;
                    lexical_normpath(line, norm, sizeof(norm));
                    if (!strset_has(&used, norm)) {
                        fputs(line, outf);
                        fputc('\n', outf);
                    }
                }
                fclose(cf);
            }
        }
        fclose(outf);
    }

    return 0;
}
