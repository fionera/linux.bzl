"""Comprehensive unit tests for rules_linux exporter (Phases 1-4)."""

import os
import sys
import tempfile
import unittest

RF = os.environ.get("RL_RUNFILES_ROOT", "")
sys.path.insert(0, os.path.join(RF, "_main", "linux", "exporter"))

import emit_bazel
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


if __name__ == "__main__":
    unittest.main()
