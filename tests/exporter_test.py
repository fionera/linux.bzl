"""Comprehensive unit tests for rules_linux exporter (Phases 1-4)."""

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

if __name__ == "__main__":
    unittest.main()
