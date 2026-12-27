"""Comprehensive unit tests for rules_linux exporter (Phases 1-4)."""

import json
import os
import sys
import tempfile
import unittest

RF = os.environ.get("RL_RUNFILES_ROOT", "")
sys.path.insert(0, os.path.join(RF, "_main", "linux", "exporter"))

import emit_bazel
import emit_compile_commands
import emit_rust_project
import normalize_ir
import scan_includes


class ExporterUnitTests(unittest.TestCase):
    def test_clean_kbuild_recipe_strips_traps_fixdep_and_savedcmd(self):
        raw = (
            "set -e; : '  CC init/main.o'; "
            "trap 'rm -f init/main.o; trap - INT; kill -s INT $$' INT; "
            "trap 'rm -f init/main.o; trap - TERM; kill -s TERM $$' TERM; "
            "{{CC}} -O2 -c -o init/main.o {{SRCTREE}}/init/main.c ; "
            "./tools/objtool/objtool --orc init/main.o; "
            "scripts/basic/fixdep init/.main.o.d init/main.o 'cmd' > init/.main.o.cmd; rm -f init/.main.o.d"
        )
        cleaned = normalize_ir._clean_kbuild_recipe_line(raw)
        self.assertEqual(
            cleaned,
            "{{CC}} -O2 -c -o init/main.o {{SRCTREE}}/init/main.c ; ./tools/objtool/objtool --orc init/main.o",
        )

    def test_parse_cc_compile_splits_objtool_and_modversions_symver(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "init"))
            open(os.path.join(td, "init/main.c"), "w").close()
            cc_line = "{{CC}} -O2 -D__KERNEL__ -c -o init/main.o {{SRCTREE}}/init/main.c ; ./tools/objtool/objtool --hacks=jump_label --orc init/main.o"
            sv_line = "if {{NM}} init/main.o 2>/dev/null | grep -q ' __export_symbol_'; then {{NM}} init/main.o | ./scripts/gendwarfksyms/gendwarfksyms init/main.o >> init/.main.o.cmd; fi"
            nd = normalize_ir._try_parse_cc_compile("init/main.o", [cc_line, sv_line], td)
            self.assertIsNotNone(nd)
            self.assertEqual(nd["kind"], "cc_object")
            self.assertEqual(nd["src_tree"], "src")
            self.assertEqual(nd["src_rel"], "init/main.c")
            self.assertEqual(nd["objtool_args"], ["--hacks=jump_label", "--orc"])
            self.assertEqual(nd["copts"], ["-O2", "-D__KERNEL__"])
            self.assertEqual(nd["symver_raw_cmd"], sv_line)

    def test_parse_archive_xargs_and_direct(self):
        a1 = normalize_ir._try_parse_archive(
            "init/built-in.a",
            ['rm -f init/built-in.a; printf "init/%s " main.o version.o | xargs {{AR}} cDPrST init/built-in.a'],
        )
        self.assertIsNotNone(a1)
        self.assertEqual(a1["members"], ["init/main.o", "init/version.o"])
        self.assertEqual(a1["ar_flags"], "cDPrST")

        a2 = normalize_ir._try_parse_archive(
            "drivers/empty/built-in.a",
            ["rm -f drivers/empty/built-in.a; {{AR}} cDPrST drivers/empty/built-in.a"],
        )
        self.assertIsNotNone(a2)
        self.assertEqual(a2["members"], [])

    def test_shebang_neutralizer_avoids_double_interpreter(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "scripts"))
            sh_p = os.path.join(td, "scripts/foo.sh")
            with open(sh_p, "w") as f:
                f.write("#!/bin/sh\necho hi\n")
            c1 = normalize_ir._neutralize_script_shebangs("{{SRCTREE}}/scripts/foo.sh arg1", td)
            self.assertEqual(c1, "{{BASH}} {{SRCTREE}}/scripts/foo.sh arg1")
            c2 = normalize_ir._neutralize_script_shebangs("{{BASH}} {{SRCTREE}}/scripts/foo.sh arg1", td)
            self.assertEqual(c2, "{{BASH}} {{SRCTREE}}/scripts/foo.sh arg1")
            c3 = normalize_ir._neutralize_script_shebangs("sh {{SRCTREE}}/scripts/foo.sh arg1; /bin/false", td)
            self.assertEqual(c3, "sh {{SRCTREE}}/scripts/foo.sh arg1; false")

    def test_dtc_include_prefixes_and_macro_config_include_scanner(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "src")
            obj = os.path.join(td, "obj")
            os.makedirs(os.path.join(src, "arch/arm64/boot/dts/arm"))
            os.makedirs(os.path.join(src, "include/dt-bindings/interrupt-controller"))
            os.makedirs(os.path.join(src, "arch/arm/boot/compressed/debug"))
            os.makedirs(os.path.join(obj, "include/generated"))

            with open(os.path.join(src, "include/dt-bindings/interrupt-controller/arm-gic.h"), "w") as f:
                f.write("#define GIC_SPI 0\n")
            with open(os.path.join(src, "arch/arm64/boot/dts/arm/base.dtsi"), "w") as f:
                f.write('#include <dt-bindings/interrupt-controller/arm-gic.h>\n')
            with open(os.path.join(src, "arch/arm64/boot/dts/arm/board.dts"), "w") as f:
                f.write('/include/ "base.dtsi"\n')

            with open(os.path.join(obj, "include/generated/autoconf.h"), "w") as f:
                f.write('#define CONFIG_UNCOMPRESS_INCLUDE "debug/uncompress.h"\n')
            with open(os.path.join(src, "arch/arm/boot/compressed/debug/uncompress.h"), "w") as f:
                f.write("static inline void putc(int c) {}\n")
            with open(os.path.join(src, "arch/arm/boot/compressed/misc.c"), "w") as f:
                f.write("#include CONFIG_UNCOMPRESS_INCLUDE\n")

            sc = scan_includes.IncludeScanner(src, obj, set(), {})
            sh, gh, _, _ = sc.scan_compile_unit(
                "src",
                "arch/arm64/boot/dts/arm/board.dts",
                ["-I{{SRCTREE}}/scripts/dtc/include-prefixes", "-i.dtc_inc"],
                "arch/arm64/boot/dts/arm/board.dtb",
            )
            self.assertIn("arch/arm64/boot/dts/arm/base.dtsi", sh)
            self.assertIn("include/dt-bindings/interrupt-controller/arm-gic.h", sh)

            sh2, _, _, _ = sc.scan_compile_unit(
                "src",
                "arch/arm/boot/compressed/misc.c",
                ["-I{{SRCTREE}}/arch/arm/boot/compressed"],
                "arch/arm/boot/compressed/misc.o",
            )
            self.assertIn("arch/arm/boot/compressed/debug/uncompress.h", sh2)

    def test_rust_crate_scanner_and_proc_macro_tokenization(self):
        # Test {{PROC_MACRO_EXT}} tokenization across Linux (.so) & macOS (.dylib)
        self.assertEqual(
            normalize_ir._tokenize_proc_macro_ext("rust/libmacros.so rust/libpin_init_internal.dylib"),
            "rust/libmacros.{{PROC_MACRO_EXT}} rust/libpin_init_internal.{{PROC_MACRO_EXT}}",
        )
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "src")
            obj = os.path.join(td, "obj")
            os.makedirs(os.path.join(src, "rust/bindings"))
            os.makedirs(os.path.join(obj, "rust/bindings"))
            with open(os.path.join(src, "rust/bindings/lib.rs"), "w") as f:
                f.write('mod sub;\ninclude!(concat!(env!("OBJTREE"), "/rust/bindings/bindings_generated.rs"));\n')
            with open(os.path.join(src, "rust/bindings/sub.rs"), "w") as f:
                f.write("pub const X: u32 = 1;\n")
            with open(os.path.join(obj, "rust/bindings/bindings_generated.rs"), "w") as f:
                f.write("pub type c_int = i32;\n")

            sc = scan_includes.IncludeScanner(
                src, obj,
                {"rust/bindings/bindings_generated.rs"},
                {"rust/bindings/bindings_generated.rs": 1, "rust/bindings.o": 5},
            )
            rs_src, rs_gen = scan_includes.scan_rust_crate_files(sc, "src", "rust/bindings/lib.rs", "rust/bindings.o")
            self.assertIn("rust/bindings/sub.rs", rs_src)
            self.assertIn("rust/bindings/bindings_generated.rs", rs_gen)

            # Test _try_parse_rust_crate (dual .o + .rmeta + split objtool!)
            line = (
                "OBJTREE=. {{RUSTC}} --edition=2021 --crate-type rlib -Lrust "
                "--emit=dep-info=rust/.bindings.o.d --emit=obj=rust/bindings.o "
                "--emit=metadata=rust/libbindings.rmeta {{SRCTREE}}/rust/bindings/lib.rs ; "
                "./tools/objtool/objtool --orc rust/bindings.o"
            )
            nd = normalize_ir._try_parse_rust_crate("rust/bindings.o", [line], src)
            self.assertIsNotNone(nd)
            self.assertEqual(nd["kind"], "rust_crate")
            self.assertEqual(nd["rmeta_rel"], "rust/libbindings.rmeta")
            self.assertEqual(nd["objtool_args"], ["--orc"])
            self.assertEqual(nd["src_rel"], "rust/bindings/lib.rs")

    def test_emit_rust_project_6_12_and_6_18(self):
        doc_618 = emit_rust_project.build_rust_project_dict(
            {
                "srctree": "/src/linux",
                "objtree": "/obj/linux",
                "rust_lib_src": "/rust-src/library",
                "cfgs": ["CONFIG_64BIT", "CONFIG_RUST"],
                "has_pin_init": True,
                "macros_dylib": "/obj/linux/rust/libmacros.so",
                "pin_init_internal_dylib": "/obj/linux/rust/libpin_init_internal.so",
                "modules": [{"modname": "rust_hello", "crate_root": "mods/rust_hello.rs"}],
            },
            "/workspace",
        )
        names = [c["display_name"] for c in doc_618["crates"]]
        self.assertIn("core", names)
        self.assertIn("pin_init_internal", names)
        self.assertIn("pin_init", names)
        self.assertIn("kernel", names)
        self.assertIn("rust_hello", names)
        hello = [c for c in doc_618["crates"] if c["display_name"] == "rust_hello"][0]
        self.assertEqual(hello["root_module"], "/workspace/mods/rust_hello.rs")
        self.assertIn("MODULE", hello["cfg"])

    def test_sanitize_target_name(self):
        self.assertEqual(emit_bazel.sanitize_target_name("init/main.o"), "t__init__main.o")
        self.assertEqual(emit_bazel.sanitize_target_name("fs/configfs/configfs.ko"), "t__fs__configfs__configfs.ko")


    def test_fixdep_config_sym_extractor_and_module_stripping(self):
        sample = (
            "#ifdef CONFIG_SMP\n"
            "#if IS_ENABLED(CONFIG_CONFIGFS_FS)\n"
            "#ifdef CONFIG_EXT4_FS_MODULE\n"
            "int MY_CONFIG_IGNORED = 1;\n"
            "int x = CONFIG_HZ;\n"
        )
        syms = scan_includes.extract_config_syms_from_text(sample)
        self.assertIn("SMP", syms)
        self.assertIn("CONFIGFS_FS", syms)
        self.assertIn("EXT4_FS", syms)
        self.assertIn("HZ", syms)
        self.assertNotIn("EXT4_FS_MODULE", syms)
        self.assertNotIn("IGNORED", syms)

    def test_emit_unified_package_split_kconfig_and_symver_retention(self):
        ir = {
            "meta": {
                "arch": "x86_64",
                "srcarch": "x86",
                "kernel_version": "6.12.123",
                "compiler": "clang",
                "variant": "base",
                "base_config": "allnoconfig",
                "fragments": ["//k:base.fragment"],
                "config_sha256": "deadbeef" * 8,
                "boot_image_rel": "vmlinux",
            },
            "aliases": {},
            "in_tree_kos": [],
            "in_tree_dtbs": [],
            "symver_targets": ["init/main.o"],
            "sdk": {
                "module_c_flags": ["-O2"],
                "module_a_flags": ["-O2"],
                "module_ld_flags": ["-m", "elf_x86_64"],
                "module_objtool_flags": [],
                "generated_headers": [],
                "has_objtool": False,
                "has_genksyms": True,
                "modversions_mode": "genksyms",
            },
            "nodes": {
                "init/main.o": {
                    "kind": "cc_object",
                    "src_tree": "src",
                    "src_rel": "init/main.c",
                    "copts": ["-O2", "-I./include"],
                    "src_hdrs": [],
                    "gen_deps": ["include/generated/autoconf.h", "include/generated/bounds.h"],
                    "src_incbins": [],
                    "gen_incbins": [],
                    "config_syms": ["SMP", "PRINTK"],
                    "symver_mode": "genksyms",
                    "objtool_args": None,
                },
                "mm/util.o": {
                    "kind": "cc_object",
                    "src_tree": "src",
                    "src_rel": "mm/util.c",
                    "copts": ["-O2", "-I./include"],
                    "src_hdrs": [],
                    "gen_deps": ["include/generated/autoconf.h"],
                    "src_incbins": [],
                    "gen_incbins": [],
                    "config_syms": ["SMP", "MMU"],
                    "objtool_args": None,
                },
                "vmlinux": {
                    "kind": "gen_action",
                    "cmds": ["true"],
                    "env": {},
                    "src_deps": [],
                    "gen_deps": ["init/main.o", "mm/util.o"],
                    "out_rels": ["vmlinux", "System.map"],
                },
            },
        }
        b_split, gd_split = emit_bazel.emit_unified_package({"clang_base": ir}, "linux_6_12", "//k:sync", split_kconfig=True)
        self.assertIn("CONFIG_GROUPS = {", gd_split)
        self.assertIn("kernel_kconfig_split(", b_split)
        self.assertIn("config_deps = [", b_split)
        # Verify kernel_cc_object dropped monolithic autoconf_h while kernel_symver KEPT it!
        cc_block = b_split.split('name = "t__init__main.o"')[1].split("kernel_symver(")[0]
        sv_block = b_split.split('name = "t__init__main.o__symver"')[1].split("kernel_cc_object(")[0]
        self.assertNotIn(":_kconfig_autoconf_h", cc_block)
        self.assertIn(":__preamble", cc_block)
        self.assertIn(":_kconfig_autoconf_h", sv_block)

        b_mono, gd_mono = emit_bazel.emit_unified_package({"clang_base": ir}, "linux_6_12", "//k:sync", split_kconfig=False)
        self.assertNotIn("CONFIG_GROUPS", gd_mono)
        self.assertNotIn("kernel_kconfig_split(", b_mono)

    def test_emit_compile_commands_merges_kernel_and_module(self):
        with tempfile.TemporaryDirectory() as td:
            km = os.path.join(td, "km.json")
            mf = os.path.join(td, "mod.json")
            with open(km, "w") as f:
                import json
                json.dump({
                    "flag_groups": {"fg_0000": ["-O2", "-I{{SRCTREE}}/include"]},
                    "units": [{"src_tree": "src", "src_rel": "init/main.c", "out_rel": "init/main.o", "fg": "fg_0000", "extra": []}],
                }, f)
            with open(mf, "w") as f:
                import json
                json.dump([{"file": "mods/foo.c", "arguments": ["clang", "-O2", "-c", "mods/foo.c"]}], f)
            entries = emit_compile_commands.build_compile_commands_list({
                "srctree": "external/linux",
                "objtree": "bazel-out/k8-fastbuild/bin/k/obj",
                "cc": "clang",
                "cc_prefix_flags": ["-resource-dir=rd"],
                "kernel_manifest": km,
                "fragment_files": [mf],
            }, td)
            self.assertEqual(len(entries), 2)
            self.assertTrue(any(e["file"].endswith("init/main.c") for e in entries))
            self.assertTrue(any(e["file"].endswith("mods/foo.c") for e in entries))


    def test_emit_unified_package_repo_mode_canonical_source_and_base_config_file(self):
        ir = {
            "meta": {
                "name": "default",
                "arch": "x86_64",
                "srcarch": "x86",
                "kernel_version": "6.12.123",
                "compiler": "clang",
                "variant": "base",
                "base_config": "",
                "base_config_file": "@@//:custom.config",
                "fragments": ["@@//:extra.fragment"],
                "config_sha256": "a" * 64,
                "boot_image_rel": "vmlinux",
            },
            "aliases": {},
            "in_tree_kos": [],
            "in_tree_dtbs": [],
            "symver_targets": [],
            "sdk": {
                "module_c_flags": ["-O2"],
                "module_a_flags": ["-O2"],
                "module_ld_flags": [],
                "module_objtool_flags": [],
                "generated_headers": [],
                "has_objtool": False,
                "module_common_o_rel": "",
            },
            "nodes": {
                "vmlinux": {
                    "kind": "gen_action",
                    "cmds": ["true"],
                    "env": {},
                    "src_deps": ["Makefile"],
                    "gen_deps": [],
                    "out_rels": ["vmlinux", "System.map"],
                },
            },
        }
        b_txt, gd_txt = emit_bazel.emit_unified_package(
            {"default": ir},
            "@@+linux_source_repository+consumer_linux_6_12",
            "e2e_kernel_6_12",
            split_kconfig=True,
            repo_mode=True,
        )
        self.assertIn("linux_kernels module extension (@e2e_kernel_6_12)", b_txt)
        self.assertIn("linux_kernels module extension (@e2e_kernel_6_12)", gd_txt)
        self.assertIn("@@+linux_source_repository+consumer_linux_6_12//:Makefile", b_txt)
        self.assertNotIn("@@@+linux_source_repository", b_txt)
        self.assertIn('base_config_file = "@@//:custom.config"', b_txt)


    def test_split_kbuild_defines_and_order_safe_local_includes(self):
        copts = [
            "-O2",
            "-I{{SRCTREE}}/arch/x86/include",
            "-I{{SRCTREE}}/include",
            "-I{{SRCTREE}}/drivers/net/ethernet",
            "-Idrivers/net/ethernet",
            "-DKBUILD_MODFILE=\"drivers/net/foo\"",
            "-DKBUILD_BASENAME=\"foo\"",
            "-DKBUILD_MODNAME=\"foo\"",
            "-D__KBUILD_MODNAME=kmod_foo",
        ]
        base, extra = emit_bazel._split_kbuild_per_file_defines(copts)
        self.assertEqual(base, ("-O2", "-I{{SRCTREE}}/arch/x86/include", "-I{{SRCTREE}}/include"))
        self.assertIn("-D__KBUILD_MODNAME=kmod_foo", extra)
        self.assertIn("-I{{SRCTREE}}/drivers/net/ethernet", extra)
        self.assertIn("-Idrivers/net/ethernet", extra)

        # If a global -I appears AFTER a local -I, keep local -I in base to preserve exact search order!
        unsafe = ["-Idrivers/net/foo", "-I{{SRCTREE}}/include", "-D__KBUILD_MODNAME=kmod_foo"]
        base2, extra2 = emit_bazel._split_kbuild_per_file_defines(unsafe)
        self.assertIn("-Idrivers/net/foo", base2)
        self.assertEqual(extra2, ["-D__KBUILD_MODNAME=kmod_foo"])

    def test_emit_unified_package_compact_mode_bundles_and_env_groups(self):
        shared_env = {"ARCH": "x86_64", "CPP": "{{CC}} -E"}
        ir = {
            "meta": {
                "arch": "x86_64",
                "srcarch": "x86",
                "kernel_version": "6.12.123",
                "compiler": "clang",
                "variant": "base",
                "base_config": "allyesconfig",
                "fragments": ["//k:h.fragment"],
                "config_sha256": "1" * 64,
                "boot_image_rel": "vmlinux",
            },
            "aliases": {},
            "in_tree_kos": [],
            "in_tree_dtbs": [],
            "symver_targets": [],
            "sdk": {
                "module_c_flags": ["-O2"],
                "module_a_flags": ["-O2"],
                "module_ld_flags": [],
                "module_objtool_flags": [],
                "generated_headers": [],
                "has_objtool": False,
                "module_common_o_rel": "",
            },
            "nodes": {
                "include/generated/bounds.h": {
                    "kind": "gen_action", "cmds": ["true"], "env": shared_env,
                    "src_deps": [], "gen_deps": [], "out_rels": ["include/generated/bounds.h"],
                },
                "include/generated/asm-offsets.h": {
                    "kind": "gen_action", "cmds": ["true"], "env": shared_env,
                    "src_deps": [], "gen_deps": [], "out_rels": ["include/generated/asm-offsets.h"],
                },
                "init/a.o": {
                    "kind": "cc_object", "src_tree": "src", "src_rel": "init/a.c",
                    "copts": ["-O2", "-I{{SRCTREE}}/include", "-Iinit", "-D__KBUILD_MODNAME=kmod_a"],
                    "src_hdrs": ["include/linux/a.h", "include/linux/b.h"],
                    "gen_deps": ["include/generated/autoconf.h", "include/generated/bounds.h", "include/generated/asm-offsets.h"],
                    "src_incbins": [], "gen_incbins": [], "config_syms": ["SMP", "MMU"], "objtool_args": None,
                },
                "init/b.o": {
                    "kind": "cc_object", "src_tree": "src", "src_rel": "init/b.c",
                    "copts": ["-O2", "-I{{SRCTREE}}/include", "-Imm", "-D__KBUILD_MODNAME=kmod_b"],
                    "src_hdrs": ["include/linux/a.h", "include/linux/b.h", "mm/priv.h"],
                    "gen_deps": ["include/generated/autoconf.h", "include/generated/bounds.h", "include/generated/asm-offsets.h"],
                    "src_incbins": [], "gen_incbins": [], "config_syms": ["SMP"], "objtool_args": None,
                },
                "vmlinux": {
                    "kind": "gen_action", "cmds": ["true"], "env": {},
                    "src_deps": [], "gen_deps": ["init/a.o", "init/b.o"], "out_rels": ["vmlinux", "System.map"],
                },
            },
        }
        b_txt, gd_txt = emit_bazel.emit_unified_package(
            {"allyes": ir}, "@@+linux_source_repository+linux_6_12", "k_allyes",
            split_kconfig=True, repo_mode=True, compact_threshold=1,
        )
        self.assertIn("GEN_DEP_GROUPS = {", gd_txt)
        self.assertIn("ENV_GROUPS = {", gd_txt)
        self.assertIn('ENV_GROUPS["eg_0000"]', b_txt)
        self.assertIn(":_gg_0000", b_txt)
        self.assertIn(":_hg_0000", b_txt)
        # Single shared FLAG_GROUP across init/a.o and init/b.o despite different -I and -D__KBUILD_MODNAME=!
        self.assertEqual(gd_txt.count('"fg_'), 1)

    def test_normalize_ir_postlink_merge_randstruct_and_vmlinux_export_decoupling(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "src")
            obj = os.path.join(td, "obj")
            shim = os.path.join(td, "shim")
            for d in ("init", "scripts/mod", "arch/x86/tools"):
                os.makedirs(os.path.join(src, d), exist_ok=True)
            for d in ("include/config", "include/generated", "scripts/basic", "scripts/mod", "arch/x86/boot/compressed", "fs/foo"):
                os.makedirs(os.path.join(obj, d), exist_ok=True)
            os.makedirs(shim, exist_ok=True)
            with open(os.path.join(src, "init/main.c"), "w") as f:
                f.write("int x;\n")
            with open(os.path.join(obj, "include/config/auto.conf"), "w") as f:
                f.write("CONFIG_MODULES=y\n")
            for fn in ("scripts/basic/randstruct.seed", "include/generated/randstruct_hash.h", "System.map", "vmlinux.map", "vmlinux.o.map", "arch/x86/boot/compressed/vmlinux.relocs", ".vmlinux.export.c", "fs/foo/foo.mod.c", "vmlinux.o", "vmlinux"):
                open(os.path.join(obj, fn), "w").close()
            trace_p = os.path.join(td, "trace.jsonl")
            recs = [
                {"target": "scripts/basic/randstruct.seed", "cwd": obj, "phony": False, "deps": [], "also_make": [], "env": {},
                 "lines": [{"cmd": f"{src}/scripts/gen-randstruct-seed.sh scripts/basic/randstruct.seed ./include/generated/randstruct_hash.h"}]},
                {"target": "init/main.o", "cwd": obj, "phony": False, "deps": [], "also_make": [], "env": {},
                 "lines": [{"cmd": f"{shim}/kbuild-cc -O2 -frandomize-layout-seed-file=./scripts/basic/randstruct.seed -c -o init/main.o {src}/init/main.c"}]},
                {"target": "scripts/mod/modpost", "cwd": obj, "phony": False, "deps": [], "also_make": [], "env": {},
                 "lines": [{"cmd": f"{shim}/kbuild-hostcc -o scripts/mod/modpost scripts/mod/modpost.o"}]},
                {"target": "vmlinux.o", "cwd": obj, "phony": False, "deps": [{"name": "init/main.o", "phony": False}], "also_make": [], "env": {},
                 "lines": [{"cmd": f"{shim}/kbuild-ld -r -o vmlinux.o -Map=vmlinux.o.map init/main.o"}]},
                {"target": "Module.symvers", "cwd": obj, "phony": False, "deps": [{"name": "vmlinux.o", "phony": False}], "also_make": [], "env": {},
                 "lines": [{"cmd": "scripts/mod/modpost -M -w -o Module.symvers -T modules.order vmlinux.o"}]},
                {"target": ".vmlinux.export.o", "cwd": obj, "phony": False, "deps": [{"name": ".vmlinux.export.c", "phony": False}], "also_make": [], "env": {}, "lines": [{"cmd": f"{shim}/kbuild-cc -O2 -c -o .vmlinux.export.o .vmlinux.export.c"}]},
                {"target": "vmlinux", "cwd": obj, "phony": False, "deps": [{"name": "vmlinux.o", "phony": False}, {"name": ".vmlinux.export.o", "phony": False}], "also_make": [], "env": {},
                 "lines": [{"cmd": f"{src}/scripts/link-vmlinux.sh ld; {shim}/make -f {src}/arch/x86/Makefile.postlink vmlinux"}]},
                {"target": "vmlinux", "cwd": obj, "phony": False, "deps": [], "also_make": [], "env": {},
                 "lines": [{"cmd": "arch/x86/tools/relocs vmlinux > arch/x86/boot/compressed/vmlinux.relocs"}, {"cmd": f"{shim}/kbuild-objcopy --remove-section=.rel.* vmlinux"}]},
            ]
            with open(trace_p, "w") as f:
                for r in recs:
                    f.write(json.dumps(r) + "\n")
            ir = normalize_ir.normalize_trace(
                trace_p, src, obj, shim, {},
                {"arch": "x86_64", "srcarch": "x86", "kernel_version": "6.12.123", "stub_cc_active": True},
                ["vmlinux"],
            )
            # 1. randstruct.seed captured in init/main.o gen_incbins + randstruct_hash.h grouped!
            self.assertIn("scripts/basic/randstruct.seed", ir["nodes"]["init/main.o"]["gen_incbins"])
            self.assertEqual(ir["aliases"].get("include/generated/randstruct_hash.h"), "scripts/basic/randstruct.seed")
            # 2. vmlinux preserved link-vmlinux.sh AND merged postlink relocs + objcopy + maps!
            vm_cmds = " ".join(ir["nodes"]["vmlinux"]["cmds"])
            self.assertIn("link-vmlinux.sh", vm_cmds)
            self.assertIn("arch/x86/tools/relocs", vm_cmds)
            self.assertIn("vmlinux.map", ir["nodes"]["vmlinux"]["out_rels"])
            self.assertIn("vmlinux.o.map", ir["nodes"]["vmlinux.o"]["out_rels"])
            # 3. scripts/mod/modpost did NOT get prep_cmd, and Module.symvers stripped trace-only -w!
            self.assertFalse(any("modules.order" in c for c in ir["nodes"]["scripts/mod/modpost"]["cmds"]))
            self.assertNotIn(" -w ", " ".join(ir["nodes"]["Module.symvers"]["cmds"]))
            # 4. .vmlinux.export.c decoupled from Module.symvers when CONFIG_TRIM_UNUSED_KSYMS != y!
            self.assertIn(".vmlinux.export.c", ir["nodes"])
            self.assertNotIn(".vmlinux.export.c", ir["nodes"]["Module.symvers"]["out_rels"])


    def test_emit_split_packages_subpackages_and_modpost_relocation(self):
        ir = {
            "meta": {
                "arch": "x86_64",
                "srcarch": "x86",
                "kernel_version": "6.12.123",
                "compiler": "clang",
                "variant": "base",
                "base_config": "allmodconfig",
                "fragments": ["//k:h.fragment"],
                "config_sha256": "2" * 64,
                "boot_image_rel": "arch/x86/boot/bzImage",
            },
            "aliases": {
                "fs/ext4/ext4.mod.c": "Module.symvers",
                "System.map": "vmlinux",
                "arch/x86/boot/compressed/vmlinux.relocs": "vmlinux",
            },
            "in_tree_kos": ["fs/ext4/ext4.ko"],
            "in_tree_dtbs": [],
            "symver_targets": [],
            "sdk": {
                "module_c_flags": ["-O2"],
                "module_a_flags": ["-O2"],
                "module_ld_flags": [],
                "module_objtool_flags": [],
                "generated_headers": ["include/generated/bounds.h"],
                "has_objtool": False,
                "module_common_o_rel": "",
            },
            "nodes": {
                "include/generated/bounds.h": {
                    "kind": "gen_action", "cmds": ["true"], "env": {},
                    "src_deps": [], "gen_deps": [], "out_rels": ["include/generated/bounds.h"],
                },
                "fs/ext4/super.o": {
                    "kind": "cc_object", "src_tree": "src", "src_rel": "fs/ext4/super.c",
                    "copts": ["-O2", "-I{{SRCTREE}}/include", "-D__KBUILD_MODNAME=kmod_ext4"],
                    "src_hdrs": ["include/linux/fs.h", "include/linux/mm.h"],
                    "gen_deps": ["include/generated/autoconf.h", "include/generated/bounds.h"],
                    "src_incbins": [], "gen_incbins": [], "config_syms": ["SMP"], "objtool_args": None,
                },
                "fs/ext4/inode.o": {
                    "kind": "cc_object", "src_tree": "src", "src_rel": "fs/ext4/inode.c",
                    "copts": ["-O2", "-I{{SRCTREE}}/include", "-D__KBUILD_MODNAME=kmod_ext4"],
                    "src_hdrs": ["include/linux/fs.h", "include/linux/mm.h"],
                    "gen_deps": ["include/generated/autoconf.h", "include/generated/bounds.h"],
                    "src_incbins": [], "gen_incbins": [], "config_syms": ["SMP"], "objtool_args": None,
                },
                "fs/ext4/ext4.mod.o": {
                    "kind": "cc_object", "src_tree": "obj", "src_rel": "fs/ext4/ext4.mod.c",
                    "copts": ["-O2", "-DMODULE"],
                    "src_hdrs": [], "gen_deps": ["include/generated/autoconf.h"],
                    "src_incbins": [], "gen_incbins": [], "config_syms": ["SMP"], "objtool_args": None,
                },
                "fs/ext4/ext4.ko": {
                    "kind": "gen_action", "cmds": ["{{LD}} -r -o fs/ext4/ext4.ko fs/ext4/super.o fs/ext4/inode.o fs/ext4/ext4.mod.o"],
                    "env": {}, "src_deps": [], "gen_deps": ["fs/ext4/super.o", "fs/ext4/inode.o", "fs/ext4/ext4.mod.o"],
                    "out_rels": ["fs/ext4/ext4.ko"],
                },
                "Module.symvers": {
                    "kind": "gen_action", "cmds": ["scripts/mod/modpost -M -o Module.symvers -T modules.order vmlinux.o"],
                    "env": {}, "src_deps": [], "gen_deps": ["vmlinux.o"],
                    "out_rels": ["Module.symvers", "fs/ext4/ext4.mod.c"],
                },
                "vmlinux.o": {
                    "kind": "gen_action", "cmds": ["true"], "env": {},
                    "src_deps": [], "gen_deps": [], "out_rels": ["vmlinux.o"],
                },
                "vmlinux": {
                    "kind": "gen_action", "cmds": ["{{SRCTREE}}/scripts/link-vmlinux.sh"], "env": {},
                    "src_deps": [], "gen_deps": ["vmlinux.o"],
                    "out_rels": ["vmlinux", "System.map", "arch/x86/boot/compressed/vmlinux.relocs"],
                },
                "arch/x86/boot/bzImage": {
                    "kind": "gen_action", "cmds": ["true"], "env": {},
                    "src_deps": [], "gen_deps": ["vmlinux"], "out_rels": ["arch/x86/boot/bzImage"],
                },
            },
        }
        files = emit_bazel.emit_split_packages(
            {"allmod": ir}, "@@+linux_source_repository+linux_6_12", "k_allmod",
            split_kconfig=True, repo_mode=True, min_pkg_targets=2, max_pkg_targets=3,
        )
        self.assertIn("BUILD.bazel", files)
        self.assertIn("_groups/BUILD.bazel", files)
        self.assertIn("_groups/flag_groups.bzl", files)
        self.assertIn("obj/BUILD.bazel", files)
        self.assertIn("obj/fs/ext4/BUILD.bazel", files)
        # Root contract aliases point to sub-packages cleanly
        self.assertIn('alias(name = "bzImage", actual = "//obj:t__arch__x86__boot__bzImage")', files["BUILD.bazel"])
        self.assertIn('alias(name = "ext4_ko", actual = "//obj/fs/ext4:t__ext4.ko")', files["BUILD.bazel"])
        # Module.symvers in //obj relocates *.mod.c to _modpost/ (zero package boundary crossing!)
        self.assertIn('"_modpost/fs/ext4/ext4.mod.c"', files["obj/BUILD.bazel"])
        # Local filegroup in //obj/fs/ext4 exposes relocated .mod.c to ext4.mod.o
        self.assertIn('filegroup(name = "t__ext4.mod.c", srcs = ["//obj:t__Module.symvers"], output_group = "_modpost/fs/ext4/ext4.mod.c")', files["obj/fs/ext4/BUILD.bazel"])
        self.assertIn('obj_prefix = "",', files["obj/fs/ext4/BUILD.bazel"])


    def test_normalize_kconfig_fragment_spaces_around_eq(self):
        import trace_kbuild
        raw = b"""# Comment
CONFIG_64BIT = y
  CONFIG_UNWINDER_ORC = n
CONFIG_MODPROBE_PATH = "/sbin/modprobe"
CONFIG_PLAIN=m
# CONFIG_SWAP is not set
"""
        got = trace_kbuild._normalize_kconfig_fragment(raw).decode("utf-8")
        self.assertIn("CONFIG_64BIT=y", got)
        self.assertIn("CONFIG_UNWINDER_ORC=n", got)
        self.assertIn('CONFIG_MODPROBE_PATH="/sbin/modprobe"', got)
        self.assertIn("CONFIG_PLAIN=m", got)
        self.assertIn("# CONFIG_SWAP is not set", got)

    def test_size_append_dynamic_rewrite_and_6_18_standalone_relocs(self):
        with tempfile.TemporaryDirectory() as td:
            srctree = os.path.join(td, "src")
            objtree = os.path.join(td, "obj")
            os.makedirs(os.path.join(srctree, "scripts"), exist_ok=True)
            os.makedirs(os.path.join(objtree, "arch/x86/boot/compressed"), exist_ok=True)
            os.makedirs(os.path.join(objtree, "include/config"), exist_ok=True)
            with open(os.path.join(srctree, "Makefile"), "w") as _fh:
                _fh.write("VERSION = 6\n")
            with open(os.path.join(srctree, "scripts/link-vmlinux.sh"), "w") as _fh:
                _fh.write("#!/bin/sh\n")
            with open(os.path.join(objtree, "include/config/auto.conf"), "w") as _fh:
                _fh.write("CONFIG_KERNEL_LZ4=y\n")
            with open(os.path.join(objtree, "vmlinux.unstripped"), "wb") as _fh:
                _fh.write(b"ELF")
            with open(os.path.join(objtree, "vmlinux"), "wb") as _fh:
                _fh.write(b"ELF")
            with open(os.path.join(objtree, "System.map"), "w") as _fh:
                _fh.write("0 T _text\n")
            with open(os.path.join(objtree, "arch/x86/boot/compressed/vmlinux.bin"), "wb") as _fh:
                _fh.write(b"A" * 1248)
            with open(os.path.join(objtree, "arch/x86/boot/compressed/vmlinux.relocs"), "wb") as _fh:
                _fh.write(b"R" * 16)
            with open(os.path.join(objtree, "arch/x86/boot/compressed/vmlinux.bin.lz4"), "wb") as _fh:
                _fh.write(b"LZ4")
            trace_path = os.path.join(td, "trace.jsonl")
            recs = [
                {
                    "target": "vmlinux.unstripped",
                    "cwd": objtree,
                    "phony": False,
                    "deps": [],
                    "also_make": [],
                    "lines": [{"cmd": f"bash {srctree}/scripts/link-vmlinux.sh ld '' '' vmlinux.unstripped; true"}],
                    "env": {},
                },
                {
                    "target": "arch/x86/boot/compressed/vmlinux.relocs",
                    "cwd": objtree,
                    "phony": False,
                    "deps": [{"name": "vmlinux.unstripped", "phony": False}],
                    "also_make": [],
                    "lines": [{"cmd": "arch/x86/tools/relocs vmlinux.unstripped > arch/x86/boot/compressed/vmlinux.relocs"}],
                    "env": {},
                },
                {
                    "target": "arch/x86/boot/compressed/vmlinux.bin.lz4",
                    "cwd": objtree,
                    "phony": False,
                    "deps": [
                        {"name": "arch/x86/boot/compressed/vmlinux.bin", "phony": False},
                        {"name": "arch/x86/boot/compressed/vmlinux.relocs", "phony": False},
                    ],
                    "also_make": [],
                    "lines": [{"cmd": r"{ cat arch/x86/boot/compressed/vmlinux.bin arch/x86/boot/compressed/vmlinux.relocs | lz4 -l -9 - -; printf \\340\\004\\000\\000; } > arch/x86/boot/compressed/vmlinux.bin.lz4"}],
                    "env": {},
                },
            ]
            with open(trace_path, "w") as tf:
                for r in recs:
                    tf.write(json.dumps(r) + "\n")
            ir = normalize_ir.normalize_trace(
                trace_path=trace_path,
                srctree=srctree,
                objtree=objtree,
                shim_dir=td,
                tool_paths={},
                config_meta={
                    "arch": "x86_64", "srcarch": "x86", "kernel_version": "6.18.69",
                    "compiler": "clang", "variant": "base",
                    "boot_image_rel": "arch/x86/boot/compressed/vmlinux.bin.lz4",
                },
                root_targets=["arch/x86/boot/compressed/vmlinux.bin.lz4"],
            )
            # Linux 6.18 standalone vmlinux.relocs must NOT be claimed by vmlinux.unstripped!
            self.assertIn("arch/x86/boot/compressed/vmlinux.relocs", ir["nodes"])
            self.assertNotIn("arch/x86/boot/compressed/vmlinux.relocs", ir["nodes"]["vmlinux.unstripped"]["out_rels"])
            # Dynamic runtime size_append replaces hardcoded stub-CC octal bytes!
            lz4_cmd = ir["nodes"]["arch/x86/boot/compressed/vmlinux.bin.lz4"]["cmds"][0]
            self.assertNotIn(r"\340\004\000\000", lz4_cmd)
            self.assertIn("wc -c", lz4_cmd)


    def test_multiconfig_per_config_compact_mode_and_exact_config_groups(self):
        # 3 configs x 4 TUs each = 12 total TUs (> compact_threshold=10 if summed!),
        # but max_cc_per_cfg = 4 <= 10, so compact_mode must stay False and CONFIG_GROUPS must be 100% lossless
        # without CONFIG_BUNDLES!
        def _mk_ir(variant, extra_sym=None):
            nodes = {}
            for i in range(4):
                syms = ["64BIT", "PRINTK", f"SYM_{i}"]
                if extra_sym and i == 0:
                    syms.append(extra_sym)
                nodes[f"mm/t{i}.o"] = {
                    "kind": "cc_object", "src_tree": "src", "src_rel": f"mm/t{i}.c",
                    "copts": ["-O2"], "src_hdrs": ["include/linux/z.h", f"include/linux/a{i}.h"],
                    "gen_deps": ["include/generated/autoconf.h"],
                    "src_incbins": [], "gen_incbins": [], "config_syms": syms, "objtool_args": None,
                }
            nodes["vmlinux"] = {"kind": "gen_action", "cmds": ["true"], "env": {}, "src_deps": [], "gen_deps": list(nodes.keys()), "out_rels": ["vmlinux"]}
            return {
                "meta": {
                    "arch": "x86_64", "srcarch": "x86", "kernel_version": "6.12.123",
                    "compiler": "clang" if variant != "gcc" else "gcc",
                    "variant": "debug" if extra_sym else "base",
                    "base_config": "allnoconfig", "fragments": [], "config_sha256": "0" * 64,
                    "boot_image_rel": "vmlinux",
                },
                "nodes": nodes, "aliases": {}, "in_tree_kos": [], "in_tree_dtbs": [],
                "sdk": {"module_c_flags": [], "module_a_flags": [], "module_ld_flags": [], "module_objtool_flags": [], "generated_headers": [], "modpost_flags": ["-M"]},
            }

        irs = {
            "clang_base": _mk_ir("base"),
            "gcc_base": _mk_ir("gcc"),
            "clang_debug": _mk_ir("debug", extra_sym="IKCONFIG_PROC"),
        }
        files = emit_bazel.emit_split_packages(
            irs, "@@src", "k_multi", split_kconfig=True, repo_mode=True, compact_threshold=10,
        )
        kc = files["obj/kconfig_groups.bzl"]
        self.assertNotIn("CONFIG_BUNDLES", kc)
        # IKCONFIG_PROC must be isolated in its own exact 1-symbol class, never bucketed with SYM_1..3!
        self.assertIn('["IKCONFIG_PROC"]', kc)
        # mm/t1.o (which doesn't reference IKCONFIG_PROC) must NOT have a select() on config_deps
        mm_build = files.get("obj/mm/BUILD.bazel", files["obj/BUILD.bazel"])
        self.assertNotIn("_cb_all", mm_build)

if __name__ == "__main__":
    unittest.main()
