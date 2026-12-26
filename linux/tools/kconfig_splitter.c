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

typedef struct {
    char *data;
    size_t len;
    size_t cap;
} strbuf_t;

static void sb_append(strbuf_t *sb, const char *s, size_t n) {
    if (sb->len + n + 1 > sb->cap) {
        size_t ncap = sb->cap ? sb->cap * 2 : 512;
        while (ncap < sb->len + n + 1) ncap *= 2;
        sb->data = realloc(sb->data, ncap);
        if (!sb->data) { perror("realloc"); exit(1); }
        sb->cap = ncap;
    }
    memcpy(sb->data + sb->len, s, n);
    sb->len += n;
    sb->data[sb->len] = '\0';
}

typedef struct {
    char *gid;
    char *syms_header;
    strbuf_t body;
} group_t;

typedef struct {
    char **keys;
    int *vals;
    size_t cap;
    size_t len;
} symmap_t;

static uint64_t fnv1a(const char *s) {
    uint64_t h = 1469598103934665603ULL;
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        h ^= (uint64_t)*p;
        h *= 1099511628211ULL;
    }
    return h;
}

static void symmap_init(symmap_t *m, size_t cap) {
    m->cap = cap;
    m->len = 0;
    m->keys = calloc(cap, sizeof(char *));
    m->vals = calloc(cap, sizeof(int));
}

static void symmap_grow(symmap_t *m) {
    size_t ncap = m->cap * 2;
    char **nk = calloc(ncap, sizeof(char *));
    int *nv = calloc(ncap, sizeof(int));
    for (size_t i = 0; i < m->cap; i++) {
        if (!m->keys[i]) continue;
        size_t idx = (size_t)(fnv1a(m->keys[i]) & (ncap - 1));
        while (nk[idx]) idx = (idx + 1) & (ncap - 1);
        nk[idx] = m->keys[i];
        nv[idx] = m->vals[i];
    }
    free(m->keys);
    free(m->vals);
    m->keys = nk;
    m->vals = nv;
    m->cap = ncap;
}

static void symmap_put(symmap_t *m, const char *key, int val) {
    if ((m->len + 1) * 2 >= m->cap) symmap_grow(m);
    size_t idx = (size_t)(fnv1a(key) & (m->cap - 1));
    while (m->keys[idx]) {
        if (strcmp(m->keys[idx], key) == 0) {
            m->vals[idx] = val;
            return;
        }
        idx = (idx + 1) & (m->cap - 1);
    }
    m->keys[idx] = strdup(key);
    m->vals[idx] = val;
    m->len++;
}

static int symmap_get(const symmap_t *m, const char *key) {
    size_t idx = (size_t)(fnv1a(key) & (m->cap - 1));
    while (m->keys[idx]) {
        if (strcmp(m->keys[idx], key) == 0) return m->vals[idx];
        idx = (idx + 1) & (m->cap - 1);
    }
    return -1;
}

static bool extract_config_sym_from_line(const char *line, char *out_sym, size_t out_sz) {
    const char *p = line;
    while (*p == ' ' || *p == '\t') p++;
    if (*p != '#') return false;
    p++;
    while (*p == ' ' || *p == '\t') p++;
    if (strncmp(p, "define", 6) == 0 && (p[6] == ' ' || p[6] == '\t')) {
        p += 6;
    } else if (strncmp(p, "undef", 5) == 0 && (p[5] == ' ' || p[5] == '\t')) {
        p += 5;
    } else {
        return false;
    }
    while (*p == ' ' || *p == '\t') p++;
    if (strncmp(p, "CONFIG_", 7) != 0) return false;
    p += 7;
    const char *start = p;
    while (isalnum((unsigned char)*p) || *p == '_') p++;
    size_t len = (size_t)(p - start);
    if (len == 0) return false;
    /* Strip _MODULE suffix just like Linux scripts/basic/fixdep.c */
    if (len > 7 && memcmp(start + len - 7, "_MODULE", 7) == 0) {
        len -= 7;
    }
    if (len >= out_sz) len = out_sz - 1;
    memcpy(out_sym, start, len);
    out_sym[len] = '\0';
    return true;
}

static bool is_comment_or_blank(const char *line) {
    const char *p = line;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    if (*p == '\0') return true;
    if (p[0] == '/' && (p[1] == '*' || p[1] == '/')) return true;
    if (p[0] == '*') return true;
    return false;
}

int main(int argc, char **argv) {
    const char *autoconf_path = NULL;
    const char *manifest_path = NULL;
    const char *out_dir = NULL;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--autoconf") == 0 && i + 1 < argc) {
            autoconf_path = argv[++i];
        } else if (strcmp(argv[i], "--manifest") == 0 && i + 1 < argc) {
            manifest_path = argv[++i];
        } else if (strcmp(argv[i], "--out-dir") == 0 && i + 1 < argc) {
            out_dir = argv[++i];
        } else {
            fprintf(stderr, "kconfig_splitter: unknown arg: %s\n", argv[i]);
            return 2;
        }
    }

    if (!autoconf_path || !manifest_path || !out_dir) {
        fprintf(stderr, "kconfig_splitter: usage: --autoconf <path> --manifest <path> --out-dir <dir>\n");
        return 2;
    }

    group_t *groups = NULL;
    size_t n_groups = 0, cap_groups = 0;
    symmap_t sym_to_grp;
    symmap_init(&sym_to_grp, 4096);

    FILE *mf = fopen(manifest_path, "rb");
    if (!mf) {
        fprintf(stderr, "kconfig_splitter: cannot open manifest %s: %s\n", manifest_path, strerror(errno));
        return 1;
    }
    char *line = NULL;
    size_t line_cap = 0;
    ssize_t nread;
    while ((nread = getline(&line, &line_cap, mf)) >= 0) {
        while (nread > 0 && (line[nread - 1] == '\n' || line[nread - 1] == '\r')) line[--nread] = '\0';
        if (nread == 0) continue;
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (!*p || *p == '#') continue;
        char *gid_start = p;
        while (*p && *p != ' ' && *p != '\t') p++;
        char *rest = p;
        if (*p) {
            *p = '\0';
            rest = p + 1;
            while (*rest == ' ' || *rest == '\t') rest++;
        }

        if (n_groups == cap_groups) {
            cap_groups = cap_groups ? cap_groups * 2 : 256;
            groups = realloc(groups, cap_groups * sizeof(group_t));
        }
        int gidx = (int)n_groups++;
        memset(&groups[gidx], 0, sizeof(group_t));
        groups[gidx].gid = strdup(gid_start);
        groups[gidx].syms_header = strdup(rest);

        char *tok_copy = strdup(rest);
        for (char *tok = strtok(tok_copy, " \t"); tok; tok = strtok(NULL, " \t")) {
            symmap_put(&sym_to_grp, tok, gidx);
        }
        free(tok_copy);
    }
    fclose(mf);

    strbuf_t preamble = {0};
    FILE *af = fopen(autoconf_path, "rb");
    if (!af) {
        fprintf(stderr, "kconfig_splitter: cannot open autoconf %s: %s\n", autoconf_path, strerror(errno));
        return 1;
    }
    char sym[512];
    while ((nread = getline(&line, &line_cap, af)) >= 0) {
        if (extract_config_sym_from_line(line, sym, sizeof(sym))) {
            int gidx = symmap_get(&sym_to_grp, sym);
            if (gidx >= 0) {
                sb_append(&groups[gidx].body, line, (size_t)nread);
            }
        } else if (!is_comment_or_blank(line)) {
            sb_append(&preamble, line, (size_t)nread);
        }
    }
    fclose(af);
    free(line);

    mkdir_p(out_dir);

    /* Write _preamble.h */
    char out_path[PATH_MAX];
    snprintf(out_path, sizeof(out_path), "%s/_preamble.h", out_dir);
    FILE *pf = fopen(out_path, "wb");
    if (!pf) {
        fprintf(stderr, "kconfig_splitter: cannot write %s: %s\n", out_path, strerror(errno));
        return 1;
    }
    fputs("/* @RL_SYMS: * */\n", pf);
    if (preamble.len > 0) fwrite(preamble.data, 1, preamble.len, pf);
    fclose(pf);

    /* Write every per-group split header deterministically */
    for (size_t i = 0; i < n_groups; i++) {
        snprintf(out_path, sizeof(out_path), "%s/%s.h", out_dir, groups[i].gid);
        FILE *gf = fopen(out_path, "wb");
        if (!gf) {
            fprintf(stderr, "kconfig_splitter: cannot write %s: %s\n", out_path, strerror(errno));
            return 1;
        }
        fprintf(gf, "/* @RL_SYMS: %s */\n", groups[i].syms_header);
        if (groups[i].body.len > 0) {
            fwrite(groups[i].body.data, 1, groups[i].body.len, gf);
        }
        fclose(gf);
    }

    return 0;
}
