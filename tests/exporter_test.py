"""Unit tests for rules_linux exporter (normalize_ir, emit_bazel)."""

import os
import sys
import tempfile
import unittest

RF = os.environ.get("RL_RUNFILES_ROOT", "")
sys.path.insert(0, os.path.join(RF, "_main", "linux", "exporter"))

import emit_bazel
import normalize_ir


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

    def test_parse_cc_compile_splits_objtool(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "init"))
            open(os.path.join(td, "init/main.c"), "w").close()
            line = "{{CC}} -O2 -D__KERNEL__ -c -o init/main.o {{SRCTREE}}/init/main.c ; ./tools/objtool/objtool --hacks=jump_label --orc init/main.o"
            nd = normalize_ir._try_parse_cc_compile("init/main.o", [line], td)
            self.assertIsNotNone(nd)
            self.assertEqual(nd["kind"], "cc_object")
            self.assertEqual(nd["src_tree"], "src")
            self.assertEqual(nd["src_rel"], "init/main.c")
            self.assertEqual(nd["objtool_args"], ["--hacks=jump_label", "--orc"])
            self.assertEqual(nd["copts"], ["-O2", "-D__KERNEL__"])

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
            # Already prefixed with {{BASH}} or sh -> must NOT double-prefix!
            c2 = normalize_ir._neutralize_script_shebangs("{{BASH}} {{SRCTREE}}/scripts/foo.sh arg1", td)
            self.assertEqual(c2, "{{BASH}} {{SRCTREE}}/scripts/foo.sh arg1")
            c3 = normalize_ir._neutralize_script_shebangs("sh {{SRCTREE}}/scripts/foo.sh arg1; /bin/false", td)
            self.assertEqual(c3, "sh {{SRCTREE}}/scripts/foo.sh arg1; false")

    def test_sanitize_target_name(self):
        self.assertEqual(emit_bazel.sanitize_target_name("init/main.o"), "t__init__main.o")
        self.assertEqual(emit_bazel.sanitize_target_name("fs/configfs/configfs.ko"), "t__fs__configfs__configfs.ko")


if __name__ == "__main__":
    unittest.main()
