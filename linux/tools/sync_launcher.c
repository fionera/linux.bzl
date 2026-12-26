#define _DEFAULT_SOURCE
#define _XOPEN_SOURCE 700
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void resolve_runfiles_root(const char *argv0, char *out, size_t out_sz) {
    const char *env_rf = getenv("RUNFILES_DIR");
    if (env_rf && *env_rf) {
        snprintf(out, out_sz, "%s", env_rf);
        return;
    }
    char resolved[PATH_MAX];
    const char *exe = realpath(argv0, resolved) ? resolved : argv0;
    snprintf(out, out_sz, "%s.runfiles", exe);
    struct stat st;
    if (stat(out, &st) == 0 && S_ISDIR(st.st_mode)) return;
    /* Fallback: sibling .runfiles of argv0 as invoked */
    snprintf(out, out_sz, "%s.runfiles", argv0);
}

static void find_runfile(const char *rf_root, const char *rel, char *out, size_t out_sz) {
    /* Try _main/<rel> then direct <rf_root>/<rel> */
    if (strncmp(rel, "../", 3) == 0) {
        snprintf(out, out_sz, "%s/%s", rf_root, rel + 3);
        return;
    }
    snprintf(out, out_sz, "%s/_main/%s", rf_root, rel);
    struct stat st;
    if (stat(out, &st) == 0) return;
    snprintf(out, out_sz, "%s/%s", rf_root, rel);
}

int main(int argc, char **argv) {
    /* Manifest path is stored right beside executable: <argv0>.manifest */
    char manifest_path[PATH_MAX];
    snprintf(manifest_path, sizeof(manifest_path), "%s.manifest", argv[0]);
    FILE *f = fopen(manifest_path, "rb");
    if (!f) {
        char self_real[PATH_MAX];
        if (realpath(argv[0], self_real)) {
            snprintf(manifest_path, sizeof(manifest_path), "%s.manifest", self_real);
            f = fopen(manifest_path, "rb");
        }
    }
    if (!f) {
        fprintf(stderr, "sync_launcher: cannot open manifest %s: %s\n", manifest_path, strerror(errno));
        return 1;
    }

    char python_rel[PATH_MAX] = "";
    char script_rel[PATH_MAX] = "";
    char config_rel[PATH_MAX] = "";
    char line[PATH_MAX];
    while (fgets(line, sizeof(line), f)) {
        size_t n = strlen(line);
        while (n > 0 && (line[n - 1] == '\n' || line[n - 1] == '\r')) line[--n] = '\0';
        if (strncmp(line, "PYTHON=", 7) == 0) snprintf(python_rel, sizeof(python_rel), "%s", line + 7);
        else if (strncmp(line, "SCRIPT=", 7) == 0) snprintf(script_rel, sizeof(script_rel), "%s", line + 7);
        else if (strncmp(line, "CONFIG=", 7) == 0) snprintf(config_rel, sizeof(config_rel), "%s", line + 7);
    }
    fclose(f);

    if (!python_rel[0] || !script_rel[0]) {
        fprintf(stderr, "sync_launcher: invalid manifest %s\n", manifest_path);
        return 1;
    }

    char rf_root[PATH_MAX];
    resolve_runfiles_root(argv[0], rf_root, sizeof(rf_root));

    char python_abs[PATH_MAX], script_abs[PATH_MAX], config_abs[PATH_MAX];
    find_runfile(rf_root, python_rel, python_abs, sizeof(python_abs));
    find_runfile(rf_root, script_rel, script_abs, sizeof(script_abs));
    if (config_rel[0]) find_runfile(rf_root, config_rel, config_abs, sizeof(config_abs));

    setenv("RL_RUNFILES_ROOT", rf_root, 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);

    char **child = calloc((size_t)(argc + 6), sizeof(char *));
    int k = 0;
    child[k++] = python_abs;
    child[k++] = "-B";
    child[k++] = script_abs;
    if (config_rel[0]) {
        child[k++] = "--config";
        child[k++] = config_abs;
    }
    for (int i = 1; i < argc; i++) child[k++] = argv[i];
    child[k] = NULL;

    execv(python_abs, child);
    fprintf(stderr, "sync_launcher: execv(%s) failed: %s\n", python_abs, strerror(errno));
    return 127;
}
