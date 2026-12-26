#define _POSIX_C_SOURCE 200809L
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef enum {
    ENT_DIR = 1,
    ENT_FILE = 2,
    ENT_SYMLINK = 3,
    ENT_CHARDEV = 4,
    ENT_BLKDEV = 5,
} entry_kind_t;

typedef struct {
    char *path;        /* normalized archive path without leading '/' */
    entry_kind_t kind;
    uint32_t mode;     /* permission bits (0755, 0644, ...) */
    char *src;         /* source file path (ENT_FILE) or link target (ENT_SYMLINK) */
    uint32_t rmajor;
    uint32_t rminor;
} entry_t;

typedef struct {
    entry_t *items;
    size_t len;
    size_t cap;
} entry_vec_t;

static char *norm_arc_path(const char *raw) {
    while (*raw == '/') raw++;
    size_t n = strlen(raw);
    char *out = malloc(n + 1);
    if (!out) { perror("malloc"); exit(1); }
    size_t j = 0;
    for (size_t i = 0; i < n; i++) {
        if (raw[i] == '/' && (j == 0 || out[j - 1] == '/')) continue;
        out[j++] = raw[i];
    }
    while (j > 0 && out[j - 1] == '/') j--;
    out[j] = '\0';
    return out;
}

static void vec_push(entry_vec_t *v, entry_t e) {
    if (!e.path || !e.path[0]) {
        free(e.path);
        free(e.src);
        return;
    }
    if (v->len == v->cap) {
        v->cap = v->cap ? v->cap * 2 : 128;
        v->items = realloc(v->items, v->cap * sizeof(entry_t));
        if (!v->items) { perror("realloc"); exit(1); }
    }
    v->items[v->len++] = e;
}

static void add_parent_dirs(entry_vec_t *v, const char *arc_path) {
    char buf[PATH_MAX];
    snprintf(buf, sizeof(buf), "%s", arc_path);
    for (char *p = buf; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (buf[0]) {
                entry_t d = { strdup(buf), ENT_DIR, 0755, NULL, 0, 0 };
                vec_push(v, d);
            }
            *p = '/';
        }
    }
}

static void walk_tree(entry_vec_t *v, const char *fs_dir, const char *arc_prefix) {
    DIR *dp = opendir(fs_dir);
    if (!dp) {
        fprintf(stderr, "initramfs_builder: opendir(%s): %s\n", fs_dir, strerror(errno));
        exit(1);
    }
    struct dirent *de;
    while ((de = readdir(dp)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char fs_child[PATH_MAX];
        snprintf(fs_child, sizeof(fs_child), "%s/%s", fs_dir, de->d_name);
        char arc_child[PATH_MAX];
        if (arc_prefix && arc_prefix[0]) {
            snprintf(arc_child, sizeof(arc_child), "%s/%s", arc_prefix, de->d_name);
        } else {
            snprintf(arc_child, sizeof(arc_child), "%s", de->d_name);
        }
        struct stat st;
        /* Use stat() so Bazel linux-sandbox symlinks inside TreeArtifact inputs are dereferenced! */
        if (stat(fs_child, &st) != 0) {
            fprintf(stderr, "initramfs_builder: stat(%s): %s\n", fs_child, strerror(errno));
            closedir(dp);
            exit(1);
        }
        if (S_ISDIR(st.st_mode)) {
            entry_t d = { norm_arc_path(arc_child), ENT_DIR, 0755, NULL, 0, 0 };
            add_parent_dirs(v, d.path);
            vec_push(v, d);
            walk_tree(v, fs_child, arc_child);
        } else if (S_ISREG(st.st_mode)) {
            /* Bazel marks execroot outputs 0555; module tree files (.ko, modules.*) are 0644 data files. */
            entry_t f = { norm_arc_path(arc_child), ENT_FILE, 0644, strdup(fs_child), 0, 0 };
            add_parent_dirs(v, f.path);
            vec_push(v, f);
        }
    }
    closedir(dp);
}

static int cmp_entries(const void *a, const void *b) {
    const entry_t *ea = (const entry_t *)a;
    const entry_t *eb = (const entry_t *)b;
    int c = strcmp(ea->path, eb->path);
    if (c != 0) return c;
    /* Explicit non-dir entries sort after auto-dirs so deduplication keeps the later explicit entry */
    return (int)ea->kind - (int)eb->kind;
}

static size_t write_all(FILE *out, const void *buf, size_t n) {
    if (n == 0) return 0;
    if (fwrite(buf, 1, n, out) != n) {
        perror("fwrite");
        exit(1);
    }
    return n;
}

static size_t write_pad(FILE *out, size_t cur_off, size_t align) {
    size_t rem = cur_off % align;
    if (rem == 0) return 0;
    size_t pad = align - rem;
    uint8_t zeros[512];
    memset(zeros, 0, sizeof(zeros));
    size_t written = 0;
    while (written < pad) {
        size_t chunk = (pad - written > sizeof(zeros)) ? sizeof(zeros) : (pad - written);
        write_all(out, zeros, chunk);
        written += chunk;
    }
    return pad;
}

static size_t write_cpio_header(
    FILE *out,
    uint32_t ino,
    uint32_t mode,
    uint32_t nlink,
    uint32_t filesize,
    uint32_t rmajor,
    uint32_t rminor,
    const char *name
) {
    uint32_t namesize = (uint32_t)strlen(name) + 1;
    char hdr[111];
    snprintf(
        hdr,
        sizeof(hdr),
        "070701%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X",
        ino,
        mode,
        0u,       /* uid = root */
        0u,       /* gid = root */
        nlink,
        0u,       /* mtime = 0 (deterministic) */
        filesize,
        0u,       /* devmajor */
        0u,       /* devminor */
        rmajor,
        rminor,
        namesize,
        0u        /* check */
    );
    size_t n = 0;
    n += write_all(out, hdr, 110);
    n += write_all(out, name, namesize);
    n += write_pad(out, n, 4);
    return n;
}

static uint32_t parse_octal(const char *s) {
    return (uint32_t)strtoul(s, NULL, 8);
}

int main(int argc, char **argv) {
    const char *out_path = NULL;
    entry_vec_t vec = { NULL, 0, 0 };

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
            out_path = argv[++i];
        } else if (strcmp(argv[i], "--dir") == 0 && i + 1 < argc) {
            /* --dir <dst>:<octal_mode> */
            const char *spec = argv[++i];
            const char *colon = strrchr(spec, ':');
            char *dst = colon ? strndup(spec, (size_t)(colon - spec)) : strdup(spec);
            uint32_t mode = colon ? parse_octal(colon + 1) : 0755;
            char *norm = norm_arc_path(dst);
            free(dst);
            add_parent_dirs(&vec, norm);
            entry_t e = { norm, ENT_DIR, mode, NULL, 0, 0 };
            vec_push(&vec, e);
        } else if (strcmp(argv[i], "--file") == 0 && i + 1 < argc) {
            /* --file <dst>=<src>:<octal_mode> */
            const char *spec = argv[++i];
            const char *eq = strchr(spec, '=');
            if (!eq) { fprintf(stderr, "initramfs_builder: bad --file %s\n", spec); return 2; }
            const char *colon = strrchr(eq + 1, ':');
            char *dst = strndup(spec, (size_t)(eq - spec));
            char *src = colon ? strndup(eq + 1, (size_t)(colon - (eq + 1))) : strdup(eq + 1);
            uint32_t mode = colon ? parse_octal(colon + 1) : 0644;
            char *norm = norm_arc_path(dst);
            free(dst);
            add_parent_dirs(&vec, norm);
            entry_t e = { norm, ENT_FILE, mode, src, 0, 0 };
            vec_push(&vec, e);
        } else if (strcmp(argv[i], "--symlink") == 0 && i + 1 < argc) {
            /* --symlink <dst>=<target> */
            const char *spec = argv[++i];
            const char *eq = strchr(spec, '=');
            if (!eq) { fprintf(stderr, "initramfs_builder: bad --symlink %s\n", spec); return 2; }
            char *dst = strndup(spec, (size_t)(eq - spec));
            char *norm = norm_arc_path(dst);
            free(dst);
            add_parent_dirs(&vec, norm);
            entry_t e = { norm, ENT_SYMLINK, 0777, strdup(eq + 1), 0, 0 };
            vec_push(&vec, e);
        } else if ((strcmp(argv[i], "--chardev") == 0 || strcmp(argv[i], "--blkdev") == 0) && i + 1 < argc) {
            /* --chardev <dst>=<major>:<minor>[:<octal_mode>] */
            entry_kind_t k = (argv[i][2] == 'c') ? ENT_CHARDEV : ENT_BLKDEV;
            const char *spec = argv[++i];
            const char *eq = strchr(spec, '=');
            if (!eq) { fprintf(stderr, "initramfs_builder: bad dev %s\n", spec); return 2; }
            char *dst = strndup(spec, (size_t)(eq - spec));
            char *norm = norm_arc_path(dst);
            free(dst);
            uint32_t maj = 0, min = 0, mode = 0600;
            const char *p = eq + 1;
            const char *c1 = strchr(p, ':');
            if (!c1) { fprintf(stderr, "initramfs_builder: bad major:minor in %s\n", spec); return 2; }
            maj = (uint32_t)strtoul(p, NULL, 10);
            const char *c2 = strchr(c1 + 1, ':');
            min = (uint32_t)strtoul(c1 + 1, NULL, 10);
            if (c2) mode = parse_octal(c2 + 1);
            add_parent_dirs(&vec, norm);
            entry_t e = { norm, k, mode, NULL, maj, min };
            vec_push(&vec, e);
        } else if (strcmp(argv[i], "--tree") == 0 && i + 1 < argc) {
            /* --tree <fs_dir>[=<arc_prefix>] */
            const char *spec = argv[++i];
            const char *eq = strchr(spec, '=');
            if (eq) {
                char *dir = strndup(spec, (size_t)(eq - spec));
                walk_tree(&vec, dir, eq + 1);
                free(dir);
            } else {
                walk_tree(&vec, spec, "");
            }
        } else {
            fprintf(stderr, "initramfs_builder: unknown arg %s\n", argv[i]);
            return 2;
        }
    }

    if (!out_path) {
        fprintf(stderr, "initramfs_builder: missing --out\n");
        return 2;
    }

    if (vec.len > 1) {
        qsort(vec.items, vec.len, sizeof(entry_t), cmp_entries);
    }

    /* Deduplicate sorted paths: keep last entry (explicit overrides auto-synthesized dir) */
    size_t uniq_len = 0;
    for (size_t i = 0; i < vec.len; i++) {
        if (i + 1 < vec.len && strcmp(vec.items[i].path, vec.items[i + 1].path) == 0) {
            free(vec.items[i].path);
            free(vec.items[i].src);
            continue;
        }
        vec.items[uniq_len++] = vec.items[i];
    }

    FILE *out = fopen(out_path, "wb");
    if (!out) {
        fprintf(stderr, "initramfs_builder: fopen(%s): %s\n", out_path, strerror(errno));
        return 1;
    }

    size_t total_off = 0;
    uint32_t ino = 1;
    uint8_t copy_buf[32768];

    for (size_t i = 0; i < uniq_len; i++) {
        entry_t *e = &vec.items[i];
        if (e->kind == ENT_DIR) {
            total_off += write_cpio_header(out, ino++, 0040000u | (e->mode & 07777u), 2, 0, 0, 0, e->path);
        } else if (e->kind == ENT_SYMLINK) {
            uint32_t tlen = (uint32_t)strlen(e->src);
            total_off += write_cpio_header(out, ino++, 0120777u, 1, tlen, 0, 0, e->path);
            total_off += write_all(out, e->src, tlen);
            total_off += write_pad(out, total_off, 4);
        } else if (e->kind == ENT_CHARDEV || e->kind == ENT_BLKDEV) {
            uint32_t ftype = (e->kind == ENT_CHARDEV) ? 0020000u : 0060000u;
            total_off += write_cpio_header(out, ino++, ftype | (e->mode & 07777u), 1, 0, e->rmajor, e->rminor, e->path);
        } else if (e->kind == ENT_FILE) {
            struct stat st;
            if (stat(e->src, &st) != 0) {
                fprintf(stderr, "initramfs_builder: stat(%s): %s\n", e->src, strerror(errno));
                fclose(out);
                return 1;
            }
            if ((uint64_t)st.st_size > 0xFFFFFFFFULL) {
                fprintf(stderr, "initramfs_builder: file too large for newc cpio: %s\n", e->src);
                fclose(out);
                return 1;
            }
            uint32_t fsz = (uint32_t)st.st_size;
            total_off += write_cpio_header(out, ino++, 0100000u | (e->mode & 07777u), 1, fsz, 0, 0, e->path);
            FILE *in = fopen(e->src, "rb");
            if (!in) {
                fprintf(stderr, "initramfs_builder: fopen(%s): %s\n", e->src, strerror(errno));
                fclose(out);
                return 1;
            }
            uint32_t rem = fsz;
            while (rem > 0) {
                size_t want = rem > sizeof(copy_buf) ? sizeof(copy_buf) : rem;
                size_t got = fread(copy_buf, 1, want, in);
                if (got != want) {
                    fprintf(stderr, "initramfs_builder: short read on %s\n", e->src);
                    fclose(in);
                    fclose(out);
                    return 1;
                }
                total_off += write_all(out, copy_buf, got);
                rem -= (uint32_t)got;
            }
            fclose(in);
            total_off += write_pad(out, total_off, 4);
        }
        free(e->path);
        free(e->src);
    }
    free(vec.items);

    /* Write TRAILER!!! and pad archive to 512-byte boundary */
    total_off += write_cpio_header(out, 0, 0, 1, 0, 0, 0, "TRAILER!!!");
    total_off += write_pad(out, total_off, 512);

    if (fclose(out) != 0) {
        perror("fclose");
        return 1;
    }
    return 0;
}
