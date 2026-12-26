#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <dirent.h>
#include <elf.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static uint8_t *read_file(const char *path, size_t *out_len) {
    FILE *f = fopen(path, "rb");
    if (!f) {
        fprintf(stderr, "artifact_verify_test: cannot open %s\n", path);
        exit(1);
    }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    assert(sz >= 0);
    fseek(f, 0, SEEK_SET);
    uint8_t *buf = malloc((size_t)sz + 1);
    assert(buf != NULL);
    if (sz > 0) {
        size_t got = fread(buf, 1, (size_t)sz, f);
        assert((long)got == sz);
    }
    buf[sz] = 0;
    fclose(f);
    *out_len = (size_t)sz;
    return buf;
}

static bool elf64_has_section(const uint8_t *buf, size_t len, const char *sec_name, Elf64_Shdr *out_shdr) {
    if (len < sizeof(Elf64_Ehdr)) return false;
    const Elf64_Ehdr *eh = (const Elf64_Ehdr *)buf;
    if (memcmp(eh->e_ident, ELFMAG, SELFMAG) != 0 || eh->e_ident[EI_CLASS] != ELFCLASS64) return false;
    if (eh->e_shoff == 0 || eh->e_shnum == 0 || eh->e_shstrndx >= eh->e_shnum) return false;
    if (eh->e_shoff + (size_t)eh->e_shnum * sizeof(Elf64_Shdr) > len) return false;
    const Elf64_Shdr *shdrs = (const Elf64_Shdr *)(buf + eh->e_shoff);
    const Elf64_Shdr *strsh = &shdrs[eh->e_shstrndx];
    if (strsh->sh_offset + strsh->sh_size > len) return false;
    const char *shstr = (const char *)(buf + strsh->sh_offset);
    for (uint16_t i = 0; i < eh->e_shnum; i++) {
        if (shdrs[i].sh_name >= strsh->sh_size) continue;
        if (strcmp(shstr + shdrs[i].sh_name, sec_name) == 0) {
            if (out_shdr) *out_shdr = shdrs[i];
            return true;
        }
    }
    return false;
}

static void verify_bzimage(const char *path) {
    size_t len = 0;
    uint8_t *buf = read_file(path, &len);
    assert(len > 0x220);
    /* x86 Linux boot header magic "HdrS" at 0x202 and boot protocol >= 0x0200 at 0x206 */
    assert(memcmp(buf + 0x202, "HdrS", 4) == 0);
    uint16_t proto = (uint16_t)buf[0x206] | ((uint16_t)buf[0x207] << 8);
    assert(proto >= 0x0200);
    printf("PASS: bzImage %s (%zu bytes, HdrS protocol 0x%04x)\n", path, len, proto);
    free(buf);
}

static void verify_vmlinux_btf(const char *path) {
    size_t len = 0;
    uint8_t *buf = read_file(path, &len);
    const Elf64_Ehdr *eh = (const Elf64_Ehdr *)buf;
    assert(len > sizeof(Elf64_Ehdr));
    assert(memcmp(eh->e_ident, ELFMAG, SELFMAG) == 0);
    assert(eh->e_ident[EI_CLASS] == ELFCLASS64);
    assert(eh->e_machine == EM_X86_64);
    Elf64_Shdr btf = {0}, btf_ids = {0};
    assert(elf64_has_section(buf, len, ".BTF", &btf) && btf.sh_size > 0);
    assert(elf64_has_section(buf, len, ".BTF_ids", &btf_ids));
    printf("PASS: vmlinux %s (%zu bytes, EM_X86_64, .BTF=%llu bytes, .BTF_ids=%llu bytes)\n",
           path, len, (unsigned long long)btf.sh_size, (unsigned long long)btf_ids.sh_size);
    free(buf);
}

static void verify_signed_btf_modversions_ko(const char *path) {
    size_t len = 0;
    uint8_t *buf = read_file(path, &len);
    const Elf64_Ehdr *eh = (const Elf64_Ehdr *)buf;
    assert(len > sizeof(Elf64_Ehdr) + 28);
    assert(memcmp(eh->e_ident, ELFMAG, SELFMAG) == 0);
    assert(eh->e_type == ET_REL);
    Elf64_Shdr modinfo = {0}, btf = {0}, btf_base = {0}, vers = {0};
    assert(elf64_has_section(buf, len, ".modinfo", &modinfo) && modinfo.sh_size > 0);
    assert(elf64_has_section(buf, len, ".BTF", &btf) && btf.sh_size > 0);
    assert(elf64_has_section(buf, len, ".BTF.base", &btf_base) && btf_base.sh_size > 0);
    assert(elf64_has_section(buf, len, "__versions", &vers) && vers.sh_size >= 64);

    /* Verify every __versions entry has a non-zero 64-bit CRC */
    size_t n_vers = (size_t)(vers.sh_size / 64);
    assert(n_vers >= 2);
    for (size_t i = 0; i < n_vers; i++) {
        uint64_t crc = 0;
        memcpy(&crc, buf + vers.sh_offset + i * 64, sizeof(crc));
        assert(crc != 0);
    }

    /* Verify Linux PKCS#7 module signature magic trailer */
    const char *sig_magic = "~Module signature appended~\n";
    assert(memcmp(buf + len - 28, sig_magic, 28) == 0);
    printf("PASS: signed BTF+MODVERSIONS .ko %s (%zu bytes, %zu non-zero CRCs, .BTF=%llu, .BTF.base=%llu, PKCS#7 signed)\n",
           path, len, n_vers, (unsigned long long)btf.sh_size, (unsigned long long)btf_base.sh_size);
    free(buf);
}

static void verify_initramfs_cpio(const char *path) {
    size_t len = 0;
    uint8_t *buf = read_file(path, &len);
    assert(len >= 512 && (len % 512) == 0);
    assert(memcmp(buf, "070701", 6) == 0);
    bool found_trailer = false;
    for (size_t i = 0; i + 10 <= len; i++) {
        if (memcmp(buf + i, "TRAILER!!!", 10) == 0) { found_trailer = true; break; }
    }
    assert(found_trailer);
    printf("PASS: initramfs %s (%zu bytes, valid newc 070701 + TRAILER!!!)\n", path, len);
    free(buf);
}

static void verify_modules_dep(const char *tree_root) {
    char lib_mods[PATH_MAX];
    snprintf(lib_mods, sizeof(lib_mods), "%s/lib/modules", tree_root);
    DIR *d = opendir(lib_mods);
    assert(d != NULL);
    char dep_path[PATH_MAX] = "";
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.') continue;
        snprintf(dep_path, sizeof(dep_path), "%s/%s/modules.dep", lib_mods, de->d_name);
        if (access(dep_path, R_OK) == 0) break;
        dep_path[0] = '\0';
    }
    closedir(d);
    assert(dep_path[0] != '\0');
    size_t len = 0;
    uint8_t *buf = read_file(dep_path, &len);
    assert(len > 0);
    assert(strstr((const char *)buf, "configfs.ko") != NULL);
    assert(strstr((const char *)buf, "ext_mod_a") != NULL);
    assert(strstr((const char *)buf, "ext_mod_b") != NULL);
    printf("PASS: depmod tree %s (%zu bytes modules.dep with chained modules)\n", dep_path, len);
    free(buf);
}

int main(int argc, char **argv) {
    for (int i = 1; i + 1 < argc; i += 2) {
        if (strcmp(argv[i], "--bzimage") == 0) verify_bzimage(argv[i + 1]);
        else if (strcmp(argv[i], "--vmlinux-btf") == 0) verify_vmlinux_btf(argv[i + 1]);
        else if (strcmp(argv[i], "--signed-ko") == 0) verify_signed_btf_modversions_ko(argv[i + 1]);
        else if (strcmp(argv[i], "--initramfs") == 0) verify_initramfs_cpio(argv[i + 1]);
        else if (strcmp(argv[i], "--modules-tree") == 0) verify_modules_dep(argv[i + 1]);
        else {
            fprintf(stderr, "artifact_verify_test: unknown arg %s\n", argv[i]);
            return 2;
        }
    }
    printf("ALL ARTIFACT VERIFICATION CHECKS PASSED!\n");
    return 0;
}
