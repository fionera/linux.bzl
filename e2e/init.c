#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

static int load_ko(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        fprintf(stderr, "init: open(%s) failed: %s\n", path, strerror(errno));
        return -1;
    }
    long rc = syscall(SYS_finit_module, fd, "", 0);
    close(fd);
    if (rc != 0) {
        fprintf(stderr, "init: finit_module(%s) failed: %s\n", path, strerror(errno));
        return -1;
    }
    printf("init: loaded %s OK\n", path);
    fflush(stdout);
    return 0;
}

int main(void) {
    mkdir("/dev", 0755);
    mkdir("/proc", 0755);
    mkdir("/sys", 0755);
    mount("devtmpfs", "/dev", "devtmpfs", 0, "");
    mount("proc", "/proc", "proc", 0, "");
    mount("sysfs", "/sys", "sysfs", 0, "");

    FILE *vf = fopen("/proc/version", "r");
    if (vf) {
        char buf[512];
        if (fgets(buf, sizeof(buf), vf)) printf("init: %s", buf);
        fclose(vf);
    }
    fflush(stdout);

    struct stat st;
    if (stat("/test_module.ko", &st) == 0) {
        if (load_ko("/test_module.ko") != 0) {
            fprintf(stderr, "init: MODULE LOAD FAILED\n");
            fflush(stderr);
            reboot(RB_POWER_OFF);
            return 1;
        }
        printf("LINUX_BZL_MODULE_LOAD_OK\n");
        fflush(stdout);
    } else if (stat("/lib/modules/6.12.123/extra/e2e_mod_a.ko", &st) == 0) {
        if (load_ko("/lib/modules/6.12.123/kernel/fs/configfs/configfs.ko") != 0 ||
            load_ko("/lib/modules/6.12.123/extra/e2e_mod_a.ko") != 0 ||
            load_ko("/lib/modules/6.12.123/extra/e2e_mod_b.ko") != 0) {
            fprintf(stderr, "init: MODULE LOAD FAILED\n");
            fflush(stderr);
            reboot(RB_POWER_OFF);
            return 1;
        }
        if (stat("/sys/module/e2e_mod_b", &st) == 0 && stat("/sys/module/configfs", &st) == 0) {
            printf("RULES_LINUX_QEMU_INSMOD_OK\n");
            fflush(stdout);
        } else {
            fprintf(stderr, "init: /sys/module verification failed!\n");
            fflush(stderr);
        }
    } else {
        printf("LINUX_BZL_BOOT_OK\n");
        fflush(stdout);
    }

    sync();
    reboot(RB_POWER_OFF);
    return 0;
}
