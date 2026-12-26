#define _POSIX_C_SOURCE 200809L
#include <elf.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Emits a genuine relocatable ELF64 ET_REL x86_64 object file with .text, .modinfo,
 * and an undefined symbol reference (rules_linux_ext_add) so real Linux kernel scripts/mod/modpost
 * and ld.lld link it into a valid .ko chained against ext_mod_a's Module.symvers! */
static int write_valid_elf64_rel(const char *path, const char *crate_name, int is_module) {
    /* .shstrtab: \0.text\0.modinfo\0.symtab\0.strtab\0.shstrtab\0 */
    const char shstrtab[] = "\0.text\0.modinfo\0.symtab\0.strtab\0.shstrtab";
    const size_t shstr_sz = sizeof(shstrtab);

    /* .text: simple ret (0xc3) */
    const uint8_t text_sec[8] = { 0x31, 0xc0, 0xc3, 0x90, 0xc3, 0x90, 0x90, 0x90 };

    /* .modinfo: null-terminated key=value strings */
    char modinfo[256];
    size_t modinfo_sz = 0;
    if (is_module) {
        modinfo_sz = (size_t)snprintf(modinfo, sizeof(modinfo), "license=GPL") + 1;
        modinfo_sz += (size_t)snprintf(modinfo + modinfo_sz, sizeof(modinfo) - modinfo_sz, "description=Rust E2E %s", crate_name) + 1;
    } else {
        modinfo[0] = '\0';
        modinfo_sz = 1;
    }

    /* .strtab */
    const char strtab_mod[] = "\0init_module\0cleanup_module\0rules_linux_ext_add";
    const char strtab_lib[] = "\0rust_kernel_crate_sym";
    const char *strtab = is_module ? strtab_mod : strtab_lib;
    size_t strtab_sz = is_module ? sizeof(strtab_mod) : sizeof(strtab_lib);

    /* .symtab: [0]=UNDEF, [1]=init_module/rust_kernel_crate_sym, [2]=cleanup_module, [3]=UND rules_linux_ext_add */
    Elf64_Sym syms[4];
    memset(syms, 0, sizeof(syms));
    size_t n_syms = is_module ? 4 : 2;
    syms[1].st_name = 1;
    syms[1].st_info = ELF64_ST_INFO(STB_GLOBAL, STT_FUNC);
    syms[1].st_shndx = 1; /* .text */
    syms[1].st_value = 0;
    syms[1].st_size = 3;
    if (is_module) {
        syms[2].st_name = 13; /* cleanup_module */
        syms[2].st_info = ELF64_ST_INFO(STB_GLOBAL, STT_FUNC);
        syms[2].st_shndx = 1;
        syms[2].st_value = 4;
        syms[2].st_size = 1;

        syms[3].st_name = 28; /* rules_linux_ext_add (undefined -> resolved via chained Module.symvers!) */
        syms[3].st_info = ELF64_ST_INFO(STB_GLOBAL, STT_NOTYPE);
        syms[3].st_shndx = SHN_UNDEF;
    }
    size_t symtab_sz = n_syms * sizeof(Elf64_Sym);

    size_t off_text = sizeof(Elf64_Ehdr);
    size_t off_modinfo = off_text + sizeof(text_sec);
    size_t off_symtab = (off_modinfo + modinfo_sz + 7) & ~(size_t)7;
    size_t off_strtab = off_symtab + symtab_sz;
    size_t off_shstrtab = off_strtab + strtab_sz;
    size_t off_shdrs = (off_shstrtab + shstr_sz + 7) & ~(size_t)7;

    Elf64_Ehdr eh;
    memset(&eh, 0, sizeof(eh));
    memcpy(eh.e_ident, ELFMAG, SELFMAG);
    eh.e_ident[EI_CLASS] = ELFCLASS64;
    eh.e_ident[EI_DATA] = ELFDATA2LSB;
    eh.e_ident[EI_VERSION] = EV_CURRENT;
    eh.e_type = ET_REL;
    eh.e_machine = EM_X86_64;
    eh.e_version = EV_CURRENT;
    eh.e_shoff = off_shdrs;
    eh.e_ehsize = sizeof(Elf64_Ehdr);
    eh.e_shentsize = sizeof(Elf64_Shdr);
    eh.e_shnum = 6;
    eh.e_shstrndx = 5;

    Elf64_Shdr sh[6];
    memset(sh, 0, sizeof(sh));
    /* [1] .text */
    sh[1].sh_name = 1; sh[1].sh_type = SHT_PROGBITS; sh[1].sh_flags = SHF_ALLOC | SHF_EXECINSTR;
    sh[1].sh_offset = off_text; sh[1].sh_size = sizeof(text_sec); sh[1].sh_addralign = 4;
    /* [2] .modinfo */
    sh[2].sh_name = 7; sh[2].sh_type = SHT_PROGBITS; sh[2].sh_flags = SHF_ALLOC;
    sh[2].sh_offset = off_modinfo; sh[2].sh_size = modinfo_sz; sh[2].sh_addralign = 1;
    /* [3] .symtab */
    sh[3].sh_name = 16; sh[3].sh_type = SHT_SYMTAB; sh[3].sh_link = 4; sh[3].sh_info = 1;
    sh[3].sh_offset = off_symtab; sh[3].sh_size = symtab_sz; sh[3].sh_addralign = 8; sh[3].sh_entsize = sizeof(Elf64_Sym);
    /* [4] .strtab */
    sh[4].sh_name = 24; sh[4].sh_type = SHT_STRTAB;
    sh[4].sh_offset = off_strtab; sh[4].sh_size = strtab_sz; sh[4].sh_addralign = 1;
    /* [5] .shstrtab */
    sh[5].sh_name = 32; sh[5].sh_type = SHT_STRTAB;
    sh[5].sh_offset = off_shstrtab; sh[5].sh_size = shstr_sz; sh[5].sh_addralign = 1;

    FILE *f = fopen(path, "wb");
    if (!f) { perror(path); return 1; }
    fwrite(&eh, 1, sizeof(eh), f);
    fwrite(text_sec, 1, sizeof(text_sec), f);
    fwrite(modinfo, 1, modinfo_sz, f);
    while ((size_t)ftell(f) < off_symtab) fputc(0, f);
    fwrite(syms, 1, symtab_sz, f);
    fwrite(strtab, 1, strtab_sz, f);
    fwrite(shstrtab, 1, shstr_sz, f);
    while ((size_t)ftell(f) < off_shdrs) fputc(0, f);
    fwrite(sh, 1, sizeof(sh), f);
    fclose(f);
    return 0;
}

int main(int argc, char **argv) {
    const char *obj_out = NULL;
    const char *dep_out = NULL;
    const char *rmeta_out = NULL;
    const char *crate_name = "rust_mod";
    const char *src_path = NULL;
    int is_module = 0;

    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "--emit=obj=", 11) == 0) obj_out = argv[i] + 11;
        else if (strncmp(argv[i], "--emit=dep-info=", 16) == 0) dep_out = argv[i] + 16;
        else if (strncmp(argv[i], "--emit=metadata=", 16) == 0) rmeta_out = argv[i] + 16;
        else if (strncmp(argv[i], "--crate-name=", 13) == 0) crate_name = argv[i] + 13;
        else if (strcmp(argv[i], "--cfg=MODULE") == 0) is_module = 1;
        else if (argv[i][0] != '-' && argv[i][0] != '@') src_path = argv[i];
    }

    if (!getenv("OBJTREE")) {
        fprintf(stderr, "mock_rustc: OBJTREE env not set!\n");
        return 1;
    }
    if (obj_out && write_valid_elf64_rel(obj_out, crate_name, is_module) != 0) return 1;
    if (rmeta_out) {
        FILE *rf = fopen(rmeta_out, "wb");
        if (!rf) return 1;
        fprintf(rf, "RMETA:%s\n", crate_name);
        fclose(rf);
    }
    if (dep_out && src_path) {
        FILE *df = fopen(dep_out, "wb");
        if (!df) return 1;
        /* Multi-rule rustc dep-info referencing src + sibling helper.rs (intentionally omitting unused_helper.rs!) */
        char helper[4096];
        const char *sl = strrchr(src_path, '/');
        if (sl) {
            size_t dlen = (size_t)(sl - src_path);
            snprintf(helper, sizeof(helper), "%.*s/helper.rs", (int)dlen, src_path);
        } else {
            snprintf(helper, sizeof(helper), "helper.rs");
        }
        fprintf(df, "%s: %s %s\n", obj_out ? obj_out : "out.o", src_path, helper);
        if (rmeta_out) {
            fprintf(df, "%s: %s %s\n", rmeta_out, src_path, helper);
        }
        fclose(df);
    }
    return 0;
}
