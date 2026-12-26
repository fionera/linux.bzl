#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void mkdir_p(const char *path) {
    char tmp[PATH_MAX];
    snprintf(tmp, sizeof(tmp), "%s", path);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            mkdir(tmp, 0755);
            *p = '/';
        }
    }
    mkdir(tmp, 0755);
}

static char *make_abs(const char *cwd, const char *p) {
    if (p[0] == '/') return strdup(p);
    size_t n = strlen(cwd) + 1 + strlen(p) + 1;
    char *res = malloc(n);
    snprintf(res, n, "%s/%s", cwd, p);
    return res;
}

int main(int argc, char **argv) {
    if (argc < 5) {
        fprintf(stderr, "usage: mkbuiltins_runner <mkbuiltins> <out_dir> <src_dir> <def1> ...\n");
        return 2;
    }
    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof(cwd))) {
        perror("getcwd");
        return 1;
    }
    char *tool_abs = make_abs(cwd, argv[1]);
    char *out_abs = make_abs(cwd, argv[2]);
    char *src_abs = make_abs(cwd, argv[3]);

    mkdir_p(out_abs);
    if (chdir(out_abs) != 0) {
        perror("chdir");
        return 1;
    }

    int ndefs = argc - 4;
    char **child = calloc((size_t)(ndefs + 10), sizeof(char *));
    int k = 0;
    child[k++] = tool_abs;
    child[k++] = "-externfile";
    child[k++] = "builtext.h";
    child[k++] = "-includefile";
    child[k++] = "builtext.h";
    child[k++] = "-structfile";
    child[k++] = "builtins.c";
    child[k++] = "-D";
    child[k++] = src_abs;
    for (int i = 0; i < ndefs; i++) {
        child[k++] = make_abs(cwd, argv[4 + i]);
    }
    child[k] = NULL;

    execv(tool_abs, child);
    fprintf(stderr, "mkbuiltins_runner: execv(%s) failed: %s\n", tool_abs, strerror(errno));
    return 127;
}
