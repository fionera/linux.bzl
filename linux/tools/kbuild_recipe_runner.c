#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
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

/* Write a tiny wrapper executable inside shim_dir that invokes hermetic_bash -> real tool with fixed prefix args. */
static int write_wrapper_shim(const char *shim_dir, const char *bash_abs, const char *name, const char *body) {
    char path[PATH_MAX];
    snprintf(path, sizeof(path), "%s/%s", shim_dir, name);
    unlink(path);
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0755);
    if (fd < 0) return -1;
    dprintf(fd, "#!%s\n%s\n", bash_abs, body);
    close(fd);
    return 0;
}

int main(int argc, char **argv) {
    const char *bash_path = NULL;
    const char *recipe_file = NULL;
    const char *chdir_rel = NULL;
    const char *mkdirs[256]; int n_mkdirs = 0;
    const char *shims[256]; int n_shims = 0;
    const char *wrappers[64]; int n_wrappers = 0;
    const char *multicalls[64]; int n_multicalls = 0;
    const char *envs[256]; int n_envs = 0;
    const char *apfs_restores[64]; int n_apfs = 0;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--bash") == 0 && i + 1 < argc) bash_path = argv[++i];
        else if (strcmp(argv[i], "--recipe-file") == 0 && i + 1 < argc) recipe_file = argv[++i];
        else if (strcmp(argv[i], "--chdir") == 0 && i + 1 < argc) chdir_rel = argv[++i];
        else if (strcmp(argv[i], "--mkdir") == 0 && i + 1 < argc && n_mkdirs < 256) mkdirs[n_mkdirs++] = argv[++i];
        else if (strcmp(argv[i], "--shim") == 0 && i + 1 < argc && n_shims < 256) shims[n_shims++] = argv[++i];
        else if (strcmp(argv[i], "--wrapper") == 0 && i + 1 < argc && n_wrappers < 64) wrappers[n_wrappers++] = argv[++i];
        else if (strcmp(argv[i], "--multicall") == 0 && i + 1 < argc && n_multicalls < 64) multicalls[n_multicalls++] = argv[++i];
        else if (strcmp(argv[i], "--env") == 0 && i + 1 < argc && n_envs < 256) envs[n_envs++] = argv[++i];
        else if (strcmp(argv[i], "--apfs-restore") == 0 && i + 1 < argc && n_apfs < 64) apfs_restores[n_apfs++] = argv[++i];
        else { fprintf(stderr, "kbuild_recipe_runner: unknown arg %s\n", argv[i]); return 2; }
    }

    if (!bash_path || !recipe_file) {
        fprintf(stderr, "kbuild_recipe_runner: missing --bash or --recipe-file\n");
        return 2;
    }

    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof(cwd))) { perror("getcwd"); return 1; }

    for (int i = 0; i < n_mkdirs; i++) mkdir_p(mkdirs[i]);
    if (chdir_rel && *chdir_rel) mkdir_p(chdir_rel);

    for (int i = 0; i < n_apfs; i++) {
        const char *eq = strchr(apfs_restores[i], '=');
        if (!eq) continue;
        char renamed[PATH_MAX];
        size_t rl = (size_t)(eq - apfs_restores[i]);
        memcpy(renamed, apfs_restores[i], rl); renamed[rl] = '\0';
        const char *canon = eq + 1;
        mkdir_parent(canon);
        char *abs_src = make_abs(cwd, renamed);
        unlink(canon);
        if (symlink(abs_src, canon) != 0) {}
        free(abs_src);
    }

    /* Create sealed action-private $SHIM_DIR */
    char shim_dir[PATH_MAX];
    snprintf(shim_dir, sizeof(shim_dir), "%s/.rl_recipe_shim_%ld", cwd, (long)getpid());
    mkdir_p(shim_dir);

    char *bash_abs = make_abs(cwd, bash_path);
    char *recipe_abs = make_abs(cwd, recipe_file);

    /* Always wire bash and sh -> hermetic bash first */
    {
        char dst[PATH_MAX];
        snprintf(dst, sizeof(dst), "%s/bash", shim_dir);
        unlink(dst); if (symlink(bash_abs, dst) != 0) {}
        snprintf(dst, sizeof(dst), "%s/sh", shim_dir);
        unlink(dst); if (symlink(bash_abs, dst) != 0) {}
    }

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

    for (int i = 0; i < n_wrappers; i++) {
        const char *eq = strchr(wrappers[i], '=');
        if (!eq) continue;
        char name[256];
        size_t nl = (size_t)(eq - wrappers[i]);
        if (nl >= sizeof(name)) continue;
        memcpy(name, wrappers[i], nl); name[nl] = '\0';
        write_wrapper_shim(shim_dir, bash_abs, name, eq + 1);
    }

    /* Seal environment: PATH strictly to $SHIM_DIR, SHELL/CONFIG_SHELL to hermetic bash */
    setenv("PATH", shim_dir, 1);
    setenv("RL_SHIM_DIR", shim_dir, 1);
    setenv("RL_EXECROOT", cwd, 1);
    setenv("SHELL", bash_abs, 1);
    setenv("CONFIG_SHELL", bash_abs, 1);

    for (int i = 0; i < n_envs; i++) {
        char *dup = strdup(envs[i]);
        char *eq = strchr(dup, '=');
        if (eq) {
            *eq = '\0';
            setenv(dup, eq + 1, 1);
        }
        free(dup);
    }

    pid_t pid = fork();
    if (pid < 0) { perror("fork"); return 1; }
    if (pid == 0) {
        if (chdir_rel && *chdir_rel && strcmp(chdir_rel, ".") != 0) {
            if (chdir(chdir_rel) != 0) { perror("chdir"); _exit(127); }
        }
        char *child_argv[] = { bash_abs, "-e", recipe_abs, NULL };
        execv(bash_abs, child_argv);
        fprintf(stderr, "kbuild_recipe_runner: execv(%s): %s\n", bash_abs, strerror(errno));
        _exit(127);
    }

    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    free(bash_abs);
    free(recipe_abs);
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
