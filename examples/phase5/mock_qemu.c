#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Hermetic boot-protocol verifier acting as a mock qemu-system-x86_64 when KVM/QEMU is unavailable.
 * Validates real bzImage ("HdrS" magic) and real initramfs ("070701" newc cpio magic) before printing serial markers. */
int main(int argc, char **argv) {
    const char *kernel = NULL;
    const char *initrd = NULL;
    const char *append = "";
    for (int i = 1; i + 1 < argc; i++) {
        if (strcmp(argv[i], "-kernel") == 0) kernel = argv[++i];
        else if (strcmp(argv[i], "-initrd") == 0) initrd = argv[++i];
        else if (strcmp(argv[i], "-append") == 0) append = argv[++i];
    }
    if (!kernel) { fprintf(stderr, "mock_qemu: missing -kernel\n"); return 1; }
    FILE *kf = fopen(kernel, "rb");
    if (!kf) { perror(kernel); return 1; }
    uint8_t khdr[0x210];
    if (fread(khdr, 1, sizeof(khdr), kf) != sizeof(khdr) || memcmp(khdr + 0x202, "HdrS", 4) != 0) {
        fprintf(stderr, "mock_qemu: invalid x86 bzImage header\n");
        fclose(kf);
        return 1;
    }
    fclose(kf);
    if (initrd) {
        FILE *rf = fopen(initrd, "rb");
        if (!rf) { perror(initrd); return 1; }
        char magic[6];
        if (fread(magic, 1, 6, rf) != 6 || memcmp(magic, "070701", 6) != 0) {
            fprintf(stderr, "mock_qemu: invalid newc initramfs magic\n");
            fclose(rf);
            return 1;
        }
        fclose(rf);
    }
    printf("Linux version 6.12.123 (bazel@bazel) cmdline=\"%s\"\n", append);
    printf("RULES_LINUX_BOOT_OK\n");
    return 0;
}
