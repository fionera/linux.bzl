#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

static int run_cmd(char *const argv[]) {
    pid_t pid = fork();
    assert(pid >= 0);
    if (pid == 0) {
        execv(argv[0], argv);
        perror("execv");
        _exit(127);
    }
    int status = 0;
    assert(waitpid(pid, &status, 0) == pid);
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}

static char *read_all(const char *path, size_t *out_len) {
    FILE *f = fopen(path, "rb");
    assert(f != NULL);
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *buf = malloc((size_t)sz + 1);
    assert(buf != NULL);
    size_t got = fread(buf, 1, (size_t)sz, f);
    assert((long)got == sz);
    buf[sz] = '\0';
    fclose(f);
    if (out_len) *out_len = (size_t)sz;
    return buf;
}

static void test_exec_runner_sha256_gate(const char *exec_runner, const char *toybox, const char *tmpdir) {
    char ac_path[PATH_MAX];
    snprintf(ac_path, sizeof(ac_path), "%s/auto.conf", tmpdir);
    FILE *f = fopen(ac_path, "wb");
    assert(f != NULL);
    fputs("# comment\nCONFIG_B=y\nCONFIG_A=y\n", f);
    fclose(f);

    /* sha256("CONFIG_A=y\nCONFIG_B=y\n") */
    const char *good_sha = "a3a5f543e5e1397d52ee2ef7299c5744f861aafe04d75a9984286efd58bbfd6b";
    const char *bad_sha  = "0000000000000000000000000000000000000000000000000000000000000000";

    char *argv_ok[] = {
        (char *)exec_runner,
        "--verify-autoconf", ac_path, (char *)good_sha,
        "--", (char *)toybox, "true", NULL,
    };
    assert(run_cmd(argv_ok) == 0);

    char *argv_bad[] = {
        (char *)exec_runner,
        "--verify-autoconf", ac_path, (char *)bad_sha,
        "--sync-hint", "bazel run //test:sync",
        "--", (char *)toybox, "true", NULL,
    };
    assert(run_cmd(argv_bad) != 0);
    printf("PASS: test_exec_runner_sha256_gate\n");
}

static void test_cc_runner_apfs_restore_and_rustc_depinfo(const char *cc_runner, const char *bash_bin, const char *tmpdir) {
    char work[PATH_MAX];
    snprintf(work, sizeof(work), "%s/apfs_test", tmpdir);
    mkdir(work, 0755);

    /* Simulate APFS-renamed uppercase header alongside lowercase twin */
    char ren[PATH_MAX], canon[PATH_MAX], unused_h[PATH_MAX], fake_cc[PATH_MAX];
    char depf[PATH_MAX], unused_out[PATH_MAX], cands[PATH_MAX], out_o[PATH_MAX];
    snprintf(ren, sizeof(ren), "%s/xt_DSCP__CASE_UPPER__.h", work);
    snprintf(canon, sizeof(canon), "%s/xt_DSCP.h", work);
    snprintf(unused_h, sizeof(unused_h), "%s/unused_hdr.h", work);
    snprintf(fake_cc, sizeof(fake_cc), "%s/fake_rustc.sh", work);
    snprintf(depf, sizeof(depf), "%s/crate.o.d", work);
    snprintf(unused_out, sizeof(unused_out), "%s/crate.o.unused", work);
    snprintf(cands, sizeof(cands), "%s/cands.txt", work);
    snprintf(out_o, sizeof(out_o), "%s/crate.o", work);

    FILE *f = fopen(ren, "wb"); assert(f); fputs("/* uppercase header */\n", f); fclose(f);
    f = fopen(unused_h, "wb"); assert(f); fputs("/* unused */\n", f); fclose(f);

    /* Fake compiler verifying APFS symlink exists & OBJTREE is set, writing multi-rule rustc dep-info! */
    f = fopen(fake_cc, "wb"); assert(f);
    fprintf(f,
        "#!%s\n"
        "set -e\n"
        "test -L '%s'\n"
        "test -n \"$OBJTREE\"\n"
        "printf 'crate.o: %s\\nlibcrate.rmeta: %s\\n' > '%s'\n"
        "printf 'ELF' > '%s'\n",
        bash_bin, canon, canon, canon, depf, out_o);
    fclose(f);
    chmod(fake_cc, 0755);

    f = fopen(cands, "wb"); assert(f);
    fprintf(f, "%s\n%s\n", ren, unused_h);
    fclose(f);

    char restore_arg[PATH_MAX * 2 + 2];
    snprintf(restore_arg, sizeof(restore_arg), "%s=%s", ren, canon);

    char *argv[] = {
        (char *)cc_runner,
        "--cc", fake_cc,
        "--out", out_o,
        "--depfile", depf,
        "--unused-out", unused_out,
        "--candidates-file", cands,
        "--apfs-restore", restore_arg,
        "--no-mkdir-i",
        "--set-objtree-env",
        "--", "--emit=obj", NULL,
    };
    assert(run_cmd(argv) == 0);

    /* Verify unused_inputs_list pruned unused_h AND retained APFS-renamed twin ren! */
    size_t ulen = 0;
    char *utxt = read_all(unused_out, &ulen);
    assert(strstr(utxt, "unused_hdr.h") != NULL);
    assert(strstr(utxt, "xt_DSCP__CASE_UPPER__.h") == NULL);
    free(utxt);
    printf("PASS: test_cc_runner_apfs_restore_and_rustc_depinfo\n");
}

static void test_initramfs_builder_determinism(const char *builder, const char *tmpdir) {
    char motd[PATH_MAX], tree[PATH_MAX], tree_mod[PATH_MAX], out1[PATH_MAX], out2[PATH_MAX];
    snprintf(motd, sizeof(motd), "%s/motd", tmpdir);
    snprintf(tree, sizeof(tree), "%s/modtree", tmpdir);
    snprintf(tree_mod, sizeof(tree_mod), "%s/modtree/lib", tmpdir);
    mkdir(tree, 0755);
    mkdir(tree_mod, 0755);
    char kof[PATH_MAX];
    snprintf(kof, sizeof(kof), "%s/test.ko", tree_mod);
    snprintf(out1, sizeof(out1), "%s/init1.cpio", tmpdir);
    snprintf(out2, sizeof(out2), "%s/init2.cpio", tmpdir);

    FILE *f = fopen(motd, "wb"); assert(f); fputs("hello rules_linux\n", f); fclose(f);
    f = fopen(kof, "wb"); assert(f); fputs("FAKE_KO_BYTES", f); fclose(f);

    char fspec[PATH_MAX + 32];
    snprintf(fspec, sizeof(fspec), "/etc/motd=%s:0644", motd);

    char *argv1[] = {
        (char *)builder, "--out", out1,
        "--dir", "/proc:0755",
        "--file", fspec,
        "--symlink", "/bin/sh=/bin/toybox",
        "--chardev", "/dev/console=5:1:0600",
        "--tree", tree,
        NULL,
    };
    char *argv2[] = {
        (char *)builder, "--out", out2,
        "--tree", tree,
        "--chardev", "/dev/console=5:1:0600",
        "--symlink", "/bin/sh=/bin/toybox",
        "--file", fspec,
        "--dir", "/proc:0755",
        NULL,
    };
    assert(run_cmd(argv1) == 0);
    assert(run_cmd(argv2) == 0);

    size_t l1 = 0, l2 = 0;
    char *b1 = read_all(out1, &l1);
    char *b2 = read_all(out2, &l2);
    /* Bit-for-bit identical even when CLI flags are passed in reverse order! */
    assert(l1 == l2 && l1 >= 512 && (l1 % 512) == 0);
    assert(memcmp(b1, b2, l1) == 0);
    /* Verify newc 070701 magic and TRAILER!!! */
    assert(memcmp(b1, "070701", 6) == 0);
    int found_trailer = 0;
    for (size_t i = 0; i + 10 <= l1; i++) {
        if (memcmp(b1 + i, "TRAILER!!!", 10) == 0) { found_trailer = 1; break; }
    }
    assert(found_trailer == 1);
    free(b1);
    free(b2);
    printf("PASS: test_initramfs_builder_determinism (%zu bytes, 100%% order-independent)\n", l1);
}


static void test_kconfig_splitter_and_fixdep_pruning(
    const char *splitter, const char *cc_runner, const char *bash_bin, const char *tmpdir) {
    char work[PATH_MAX], ac_in[PATH_MAX], man[PATH_MAX], split_dir[PATH_MAX];
    char objtree[PATH_MAX], src_c[PATH_MAX], used_h[PATH_MAX], frags_f[PATH_MAX];
    char fake_cc[PATH_MAX], out_o[PATH_MAX], depf[PATH_MAX], unused_out[PATH_MAX];
    snprintf(work, sizeof(work), "%s/kcfg_split_test", tmpdir);
    mkdir(work, 0755);
    snprintf(ac_in, sizeof(ac_in), "%s/autoconf.h", work);
    snprintf(man, sizeof(man), "%s/manifest.txt", work);
    snprintf(split_dir, sizeof(split_dir), "%s/split", work);
    snprintf(objtree, sizeof(objtree), "%s/obj", work);
    mkdir(objtree, 0755);
    snprintf(src_c, sizeof(src_c), "%s/unit.c", work);
    snprintf(used_h, sizeof(used_h), "%s/used_hdr.h", work);
    snprintf(frags_f, sizeof(frags_f), "%s/frags.txt", work);
    snprintf(fake_cc, sizeof(fake_cc), "%s/fake_cc.sh", work);
    snprintf(out_o, sizeof(out_o), "%s/sub/unit.o", objtree);
    snprintf(depf, sizeof(depf), "%s/sub/unit.o.d", objtree);
    snprintf(unused_out, sizeof(unused_out), "%s/sub/unit.o.unused", objtree);

    FILE *f = fopen(ac_in, "wb"); assert(f);
    fputs("/* auto */\n#define CONFIG_FOO 1\n#define CONFIG_MOD_MODULE 1\n#define CONFIG_DEAD 1\n#define CONFIG_IGNORED 1\n", f);
    fclose(f);

    f = fopen(man, "wb"); assert(f);
    fputs("cg_used FOO MOD\ncg_dead DEAD\n", f);
    fclose(f);

    char *sargv[] = { (char *)splitter, "--autoconf", ac_in, "--manifest", man, "--out-dir", split_dir, NULL };
    assert(run_cmd(sargv) == 0);

    char p_pre[PATH_MAX], p_used[PATH_MAX], p_dead[PATH_MAX];
    snprintf(p_pre, sizeof(p_pre), "%s/_preamble.h", split_dir);
    snprintf(p_used, sizeof(p_used), "%s/cg_used.h", split_dir);
    snprintf(p_dead, sizeof(p_dead), "%s/cg_dead.h", split_dir);

    /* Verify splitter routed CONFIG_FOO & CONFIG_MOD_MODULE into cg_used.h and omitted CONFIG_IGNORED */
    size_t ulen = 0;
    char *u_txt = read_all(p_used, &ulen);
    assert(strstr(u_txt, "/* @RL_SYMS: FOO MOD */") != NULL);
    assert(strstr(u_txt, "#define CONFIG_FOO 1") != NULL);
    assert(strstr(u_txt, "#define CONFIG_MOD_MODULE 1") != NULL);
    assert(strstr(u_txt, "CONFIG_DEAD") == NULL);
    assert(strstr(u_txt, "CONFIG_IGNORED") == NULL);
    free(u_txt);

    f = fopen(src_c, "wb"); assert(f);
    fputs("#ifdef CONFIG_FOO\nint x = 1;\n#endif\n", f);
    fclose(f);
    f = fopen(used_h, "wb"); assert(f);
    fputs("#if IS_ENABLED(CONFIG_MOD)\nextern int m;\n#endif\n", f);
    fclose(f);

    f = fopen(frags_f, "wb"); assert(f);
    fprintf(f, "%s\n%s\n%s\n", p_pre, p_used, p_dead);
    fclose(f);

    /* Fake CC checks synthesized autoconf.h exists at ./.ac/sub/unit.o/generated/autoconf.h and writes -MMD depfile */
    f = fopen(fake_cc, "wb"); assert(f);
    fprintf(f,
        "#!%s\n"
        "set -e\n"
        "test -f ./.ac/sub/unit.o/generated/autoconf.h\n"
        "[[ \"$(< ./.ac/sub/unit.o/generated/autoconf.h)\" == *CONFIG_FOO* ]]\n"
        "printf 'sub/unit.o: %s %s ./.ac/sub/unit.o/generated/autoconf.h\\n' > sub/unit.o.d\n"
        "printf 'OBJ' > sub/unit.o\n",
        bash_bin, src_c, used_h);
    fclose(f);
    chmod(fake_cc, 0755);

    char *cargv[] = {
        (char *)cc_runner,
        "--cc", fake_cc,
        "--out", out_o,
        "--out-rel", "sub/unit.o",
        "--depfile", depf,
        "--unused-out", unused_out,
        "--autoconf-dir", "./.ac/sub/unit.o",
        "--config-frags-file", frags_f,
        "--", "-I./include", "-c", src_c, NULL,
    };
    assert(run_cmd(cargv) == 0);

    /* Verify synthesized scratch autoconf.h was cleaned up */
    char scratch[PATH_MAX];
    snprintf(scratch, sizeof(scratch), "%s/.ac/sub/unit.o/generated/autoconf.h", objtree);
    assert(access(scratch, F_OK) != 0);

    /* Verify fixdep pruned cg_dead.h into unused_inputs_list while retaining _preamble.h and cg_used.h! */
    char *un_txt = read_all(unused_out, &ulen);
    assert(strstr(un_txt, "cg_dead.h") != NULL);
    assert(strstr(un_txt, "cg_used.h") == NULL);
    assert(strstr(un_txt, "_preamble.h") == NULL);
    free(un_txt);
    printf("PASS: test_kconfig_splitter_and_fixdep_pruning\n");
}

static void test_qemu_boot_runner_markers_and_timeout(
    const char *boot_runner, const char *bash_bin, const char *tmpdir) {
    char mock_q[PATH_MAX];
    snprintf(mock_q, sizeof(mock_q), "%s/mock_qemu.sh", tmpdir);
    FILE *f = fopen(mock_q, "wb"); assert(f);
    fprintf(f, "#!%s\necho 'Linux version 6.12.123'\necho 'RULES_LINUX_BOOT_OK'\n", bash_bin);
    fclose(f);
    chmod(mock_q, 0755);

    /* 1. PASS: all expected serial markers match */
    char *ok_argv[] = {
        (char *)boot_runner, "--qemu", mock_q, "--timeout", "5",
        "--expect", "Linux version 6.12", "--expect", "RULES_LINUX_BOOT_OK", NULL,
    };
    assert(run_cmd(ok_argv) == 0);

    /* 2. FAIL: missing expected marker */
    char *miss_argv[] = {
        (char *)boot_runner, "--qemu", mock_q, "--timeout", "5",
        "--expect", "NONEXISTENT_MARKER", NULL,
    };
    assert(run_cmd(miss_argv) != 0);

    /* 3. FAIL + clean kill: timeout watchdog */
    char hang_q[PATH_MAX];
    snprintf(hang_q, sizeof(hang_q), "%s/hang_qemu.sh", tmpdir);
    f = fopen(hang_q, "wb"); assert(f);
    fprintf(f, "#!%s\necho 'booting...'\nwhile true; do :; done\n", bash_bin);
    fclose(f);
    chmod(hang_q, 0755);
    char *to_argv[] = {
        (char *)boot_runner, "--qemu", hang_q, "--timeout", "1",
        "--expect", "NEVER_PRINTED", NULL,
    };
    assert(run_cmd(to_argv) != 0);
    printf("PASS: test_qemu_boot_runner_markers_and_timeout\n");
}


static void test_exec_runner_fragment_verification(const char *exec_runner, const char *toybox, const char *tmpdir) {
    char dotcfg[PATH_MAX], frag_ok[PATH_MAX], frag_bad[PATH_MAX];
    snprintf(dotcfg, sizeof(dotcfg), "%s/dot.config", tmpdir);
    snprintf(frag_ok, sizeof(frag_ok), "%s/ok.fragment", tmpdir);
    snprintf(frag_bad, sizeof(frag_bad), "%s/bad.fragment", tmpdir);

    FILE *f = fopen(dotcfg, "wb"); assert(f);
    fputs("CONFIG_64BIT=y\nCONFIG_MODULES=y\n# CONFIG_SWAP is not set\n", f);
    fclose(f);

    /* Valid fragment + dropped option explicitly annotated with # nocheck */
    f = fopen(frag_ok, "wb"); assert(f);
    fputs("CONFIG_64BIT = y\nCONFIG_MODULES=y\nCONFIG_SWAP = n\n# CONFIG_SWAP is not set\nCONFIG_DROPPED_OK = y # nocheck\n", f);
    fclose(f);

    /* Fragment with silently dropped option (must FAIL!) */
    f = fopen(frag_bad, "wb"); assert(f);
    fputs("CONFIG_64BIT=y\nCONFIG_MISSING_DEP=y\n", f);
    fclose(f);

    char *argv_ok[] = {
        (char *)exec_runner,
        "--verify-dot-config", dotcfg, "--verify-fragment", frag_ok,
        "--", (char *)toybox, "true", NULL,
    };
    assert(run_cmd(argv_ok) == 0);

    char *argv_bad[] = {
        (char *)exec_runner,
        "--verify-dot-config", dotcfg, "--verify-fragment", frag_bad,
        "--", (char *)toybox, "true", NULL,
    };
    assert(run_cmd(argv_bad) != 0);
    printf("PASS: test_exec_runner_fragment_verification\n");
}


static void test_kunit_ktap_and_oops_detection(
    const char *boot_runner, const char *bash_bin, const char *tmpdir) {
    char ok_q[PATH_MAX], fail_q[PATH_MAX], oops_q[PATH_MAX], xml_out[PATH_MAX];
    snprintf(ok_q, sizeof(ok_q), "%s/kunit_ok.sh", tmpdir);
    snprintf(fail_q, sizeof(fail_q), "%s/kunit_fail.sh", tmpdir);
    snprintf(oops_q, sizeof(oops_q), "%s/kunit_oops.sh", tmpdir);
    snprintf(xml_out, sizeof(xml_out), "%s/kunit_junit.xml", tmpdir);

    FILE *f = fopen(ok_q, "wb"); assert(f);
    fprintf(f, "#!%s\necho 'KTAP version 1'\necho '[    0.421000] ok 1 math_add_test'\necho '[    0.422000] ok 2 optional_test # SKIP disabled'\n", bash_bin);
    fclose(f); chmod(ok_q, 0755);

    char *ok_argv[] = {
        (char *)boot_runner, "--qemu", ok_q, "--timeout", "5",
        "--ktap", "--fail-on-oops", "--junit-xml", xml_out, NULL,
    };
    assert(run_cmd(ok_argv) == 0);
    size_t xlen = 0;
    char *xtxt = read_all(xml_out, &xlen);
    assert(strstr(xtxt, "tests=\"2\" failures=\"0\" skipped=\"1\"") != NULL);
    assert(strstr(xtxt, "math_add_test") != NULL);
    assert(strstr(xtxt, "<skipped/>") != NULL);
    free(xtxt);

    f = fopen(fail_q, "wb"); assert(f);
    fprintf(f, "#!%s\necho 'ok 1 good'\necho 'not ok 2 broken_case'\n", bash_bin);
    fclose(f); chmod(fail_q, 0755);
    char *fail_argv[] = { (char *)boot_runner, "--qemu", fail_q, "--timeout", "5", "--ktap", NULL };
    assert(run_cmd(fail_argv) != 0);

    f = fopen(oops_q, "wb"); assert(f);
    fprintf(f, "#!%s\necho 'ok 1 passed_before_crash'\necho 'KASAN: slab-out-of-bounds in test_fn'\n", bash_bin);
    fclose(f); chmod(oops_q, 0755);
    char *oops_argv[] = { (char *)boot_runner, "--qemu", oops_q, "--timeout", "5", "--ktap", "--fail-on-oops", NULL };
    assert(run_cmd(oops_argv) != 0);
    printf("PASS: test_kunit_ktap_and_oops_detection\n");
}


static void test_exec_runner_path_mapping_flags(const char *exec_runner, const char *toybox, const char *tmpdir) {
    char src_f[PATH_MAX], dst_f[PATH_MAX], marker_f[PATH_MAX];
    snprintf(src_f, sizeof(src_f), "%s/pm_src.bin", tmpdir);
    snprintf(dst_f, sizeof(dst_f), "%s/pm_obj/sub/dir/out.o", tmpdir);
    snprintf(marker_f, sizeof(marker_f), "%s/pm_obj/sub/dir/out.o", tmpdir);

    FILE *f = fopen(src_f, "wb"); assert(f);
    fputs("PATH_MAP_PAYLOAD", f);
    fclose(f);

    /* Derive chdir from --out + --out-rel, create parent dir via --mkdir-parent, copy via --copy-in-pair,
       then run toybox `test -f sub/dir/out.o` from inside derived chdir! */
    char *argv[] = {
        (char *)exec_runner,
        "--out", dst_f,
        "--out-rel", "sub/dir/out.o",
        "--mkdir-parent", dst_f,
        "--copy-in-pair", src_f, dst_f,
        "--", (char *)toybox, "test", "-f", "sub/dir/out.o", NULL,
    };
    assert(run_cmd(argv) == 0);
    size_t n = 0;
    char *got = read_all(marker_f, &n);
    assert(n == strlen("PATH_MAP_PAYLOAD") && memcmp(got, "PATH_MAP_PAYLOAD", n) == 0);
    free(got);
    printf("PASS: test_exec_runner_path_mapping_flags\n");
}

int main(void) {
    char tmpdir[] = "/tmp/rl_runner_test_XXXXXX";
    assert(mkdtemp(tmpdir) != NULL);

    /* Locate runfiles relative to cwd (Bazel sets cwd to runfiles/_main or TEST_SRCDIR) */
    const char *exec_runner = "linux/tools/kbuild_exec_runner";
    const char *cc_runner = "linux/tools/kbuild_cc_runner";
    const char *initramfs_builder = "linux/tools/initramfs_builder";
    const char *kconfig_splitter = "linux/tools/kconfig_splitter";
    const char *qemu_boot_runner = "linux/tools/qemu_boot_runner";
    const char *bash_bin = "../+linux_tools+rules_linux_bash/bash";
    const char *toybox = "../+linux_tools+rules_linux_toybox/toybox";
    if (access(exec_runner, X_OK) != 0) {
        exec_runner = "bazel-bin/linux/tools/kbuild_exec_runner";
        cc_runner = "bazel-bin/linux/tools/kbuild_cc_runner";
        initramfs_builder = "bazel-bin/linux/tools/initramfs_builder";
        kconfig_splitter = "bazel-bin/linux/tools/kconfig_splitter";
        qemu_boot_runner = "bazel-bin/linux/tools/qemu_boot_runner";
        bash_bin = "bazel-bin/external/+linux_tools+rules_linux_bash/bash";
        toybox = "bazel-bin/external/+linux_tools+rules_linux_toybox/toybox";
    }

    test_exec_runner_sha256_gate(exec_runner, toybox, tmpdir);
    test_exec_runner_fragment_verification(exec_runner, toybox, tmpdir);
    test_exec_runner_path_mapping_flags(exec_runner, toybox, tmpdir);
    test_cc_runner_apfs_restore_and_rustc_depinfo(cc_runner, bash_bin, tmpdir);
    test_initramfs_builder_determinism(initramfs_builder, tmpdir);
    char cwd[PATH_MAX], abs_bash[PATH_MAX];
    assert(getcwd(cwd, sizeof(cwd)) != NULL);
    snprintf(abs_bash, sizeof(abs_bash), "%s/%s", cwd, bash_bin);
    test_kconfig_splitter_and_fixdep_pruning(kconfig_splitter, cc_runner, abs_bash, tmpdir);
    test_qemu_boot_runner_markers_and_timeout(qemu_boot_runner, abs_bash, tmpdir);
    test_kunit_ktap_and_oops_detection(qemu_boot_runner, abs_bash, tmpdir);
    printf("ALL RUNNER TESTS PASSED!\n");
    return 0;
}
