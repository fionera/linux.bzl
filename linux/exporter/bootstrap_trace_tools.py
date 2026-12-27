"""100% from-source, zero-shell host trace-tools bootstrapper for rules_linux.

Executed by Bazel's hermetic rules_python interpreter inside `@rules_linux_trace_tools`
(once per host OS/CPU, cached by Bazel's repository cache). Compiles static host tools
using `@llvm`'s standalone `clang` / `ld.lld` / `llvm-ar` + `musl-1.2.6` (Linux) or
`@macos_sdk` (macOS) with ZERO host PATH / ZERO /bin/sh dependencies:
  - GNU Make 4.4.1 (instrumented with GNUMAKE_GRAPH_LOG)
  - Toybox 0.8.12 (coreutils, awk, sed, grep, find, xargs, tar, diff, cmp, gzip, ...)
  - GNU Bash 5.3 (zero ncurses / zero readline)
  - GNU bc 1.08.2
  - GNU M4 1.4.18
  - Flex 2.6.4
  - GNU Bison 3.3.2 (pure C, zero C++ runfiles dep)
  - Perl 5.40.2 (miniperl + pure-Perl stdlib)
  - hostcc wrapper (for compiling scripts/kconfig/conf + standalone trace hostprogs)
"""

import argparse
import concurrent.futures
import glob
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Optional, Sequence, Tuple


_MUSL_ARCH_DIRS = {
    "aarch64", "arm", "generic", "i386", "loongarch64", "m68k", "microblaze",
    "mips", "mips64", "mipsn32", "or1k", "powerpc", "powerpc64", "riscv32",
    "riscv64", "s390x", "sh", "x32", "x86_64",
}

_BASH_BUILTIN_DEFS = [
    "alias", "bind", "break", "builtin", "caller", "cd", "colon", "command",
    "declare", "echo", "enable", "eval", "getopts", "exec", "exit", "fc",
    "fg_bg", "hash", "help", "history", "jobs", "kill", "let", "read",
    "return", "set", "setattr", "shift", "source", "suspend", "test", "times",
    "trap", "type", "ulimit", "umask", "wait", "reserved", "pushd", "shopt",
    "printf", "complete", "mapfile",
]

_BASH_LIBSH_SRCS = [
    "lib/sh/anonfile.c", "lib/sh/casemod.c", "lib/sh/clktck.c", "lib/sh/clock.c",
    "lib/sh/compat.c", "lib/sh/eaccess.c", "lib/sh/fmtullong.c", "lib/sh/fmtulong.c",
    "lib/sh/fmtumax.c", "lib/sh/fnxform.c", "lib/sh/fpurge.c", "lib/sh/getenv.c",
    "lib/sh/gettimeofday.c", "lib/sh/input_avail.c", "lib/sh/itos.c", "lib/sh/mailstat.c",
    "lib/sh/makepath.c", "lib/sh/mbscasecmp.c", "lib/sh/mbschr.c", "lib/sh/mbscmp.c",
    "lib/sh/mbsncmp.c", "lib/sh/netconn.c", "lib/sh/netopen.c", "lib/sh/oslib.c",
    "lib/sh/pathcanon.c", "lib/sh/pathphys.c", "lib/sh/random.c", "lib/sh/setlinebuf.c",
    "lib/sh/shmatch.c", "lib/sh/shmbchar.c", "lib/sh/shquote.c", "lib/sh/shtty.c",
    "lib/sh/snprintf.c", "lib/sh/spell.c", "lib/sh/strchrnul.c", "lib/sh/stringlist.c",
    "lib/sh/stringvec.c", "lib/sh/strlcpy.c", "lib/sh/strnlen.c", "lib/sh/strscpy.c",
    "lib/sh/strtrans.c", "lib/sh/strvis.c", "lib/sh/timers.c", "lib/sh/timeval.c",
    "lib/sh/tmpfile.c", "lib/sh/uconvert.c", "lib/sh/ufuncs.c", "lib/sh/unicode.c",
    "lib/sh/utf8.c", "lib/sh/wcsdup.c", "lib/sh/wcsnwidth.c", "lib/sh/winsize.c",
    "lib/sh/zcatfd.c", "lib/sh/zgetline.c", "lib/sh/zmapfd.c", "lib/sh/zread.c",
    "lib/sh/zwrite.c",
]

_BASH_MAIN_SRCS = [
    "alias.c", "array.c", "arrayfunc.c", "assoc.c", "bashhist.c", "bashline.c",
    "bracecomp.c", "braces.c", "copy_cmd.c", "dispose_cmd.c", "error.c", "eval.c",
    "execute_cmd.c", "expr.c", "findcmd.c", "flags.c", "general.c", "hashcmd.c",
    "hashlib.c", "input.c", "jobs.c", "list.c", "locale.c", "mailcheck.c",
    "make_cmd.c", "pathexp.c", "pcomplete.c", "pcomplib.c", "print_cmd.c", "redir.c",
    "shell.c", "sig.c", "stringlib.c", "subst.c", "test.c", "trap.c", "unwind_prot.c",
    "variables.c", "version.c", "xmalloc.c", "y.tab.c",
]

_MAKE_SRCS = [
    "lib/concat-filename.c", "lib/findprog-in.c", "lib/fnmatch.c", "lib/glob.c",
    "src/ar.c", "src/arscan.c", "src/commands.c", "src/default.c", "src/dir.c",
    "src/expand.c", "src/file.c", "src/function.c", "src/getopt.c", "src/getopt1.c",
    "src/guile.c", "src/hash.c", "src/implicit.c", "src/job.c", "src/load.c",
    "src/loadapi.c", "src/main.c", "src/misc.c", "src/output.c", "src/posixos.c",
    "src/read.c", "src/remake.c", "src/remote-stub.c", "src/rule.c", "src/shuffle.c",
    "src/signame.c", "src/strcache.c", "src/variable.c", "src/version.c", "src/vpath.c",
]

_BC_SRCS = [
    "lib/getopt.c", "lib/getopt1.c", "lib/number.c",
    "bc/bc.c", "bc/execute.c", "bc/global.c", "bc/load.c", "bc/main.c",
    "bc/scan.c", "bc/storage.c", "bc/util.c", "bc/warranty.c",
]

_M4_GNULIB_SRCS = [
    "lib/basename-lgpl.c", "lib/c-stack.c", "lib/c-strcasecmp.c", "lib/clean-temp.c",
    "lib/cloexec.c", "lib/close-stream.c", "lib/closein.c", "lib/closeout.c",
    "lib/dup-safer.c", "lib/error.c", "lib/execute.c", "lib/exitfail.c",
    "lib/fatal-signal.c", "lib/fd-safer.c", "lib/filenamecat-lgpl.c", "lib/filenamecat.c",
    "lib/fopen-safer.c", "lib/fpending.c", "lib/freadahead.c", "lib/gl_avltree_oset.c",
    "lib/gl_linkedhash_list.c", "lib/localcharset.c", "lib/malloca.c", "lib/memchr2.c",
    "lib/mkstemp-safer.c", "lib/obstack.c", "lib/pipe-safer.c", "lib/printf-args.c",
    "lib/printf-parse.c", "lib/progname.c", "lib/quotearg.c", "lib/regex.c",
    "lib/spawn-pipe.c", "lib/tmpdir.c", "lib/vasnprintf.c", "lib/vasprintf.c",
    "lib/verror.c", "lib/version-etc-fsf.c", "lib/version-etc.c", "lib/wait-process.c",
    "lib/xalloc-die.c", "lib/xasprintf.c", "lib/xmalloc.c", "lib/xmalloca.c",
    "lib/xprintf.c", "lib/xstrndup.c", "lib/xvasprintf.c",
]

_M4_GNULIB_LINUX_SRCS = [
    "lib/binary-io.c", "lib/c-ctype.c", "lib/getprogname.c", "lib/gl_list.c",
    "lib/gl_oset.c", "lib/gl_xlist.c", "lib/gl_xoset.c", "lib/secure_getenv.c",
    "lib/sig-handler.c", "lib/xsize.c",
]

_M4_GNULIB_DARWIN_SRCS = [
    "lib/secure_getenv.c", "lib/printf-frexp.c", "lib/printf-frexpl.c", "lib/isnanl.c",
]

_BISON_GNULIB_SRCS = [
    "lib/abitset.c", "lib/argmatch.c", "lib/asnprintf.c", "lib/basename-lgpl.c",
    "lib/bitset.c", "lib/bitset_stats.c", "lib/bitsetv-print.c", "lib/bitsetv.c",
    "lib/c-strcasecmp.c", "lib/close-stream.c", "lib/closeout.c", "lib/concat-filename.c",
    "lib/dup-safer.c", "lib/ebitset.c", "lib/error.c", "lib/exitfail.c",
    "lib/fatal-signal.c", "lib/fd-safer.c", "lib/fopen-safer.c", "lib/fpending.c",
    "lib/get-errno.c", "lib/gethrxtime.c", "lib/gettime.c", "lib/gl_array_list.c",
    "lib/hash.c", "lib/lbitset.c", "lib/localcharset.c", "lib/mbswidth.c",
    "lib/obstack.c", "lib/obstack_printf.c", "lib/path-join.c", "lib/pipe-safer.c",
    "lib/printf-args.c", "lib/printf-frexp.c", "lib/printf-frexpl.c", "lib/printf-parse.c",
    "lib/progname.c", "lib/quotearg.c", "lib/spawn-pipe.c", "lib/strverscmp.c",
    "lib/timevar.c", "lib/vasnprintf.c", "lib/vbitset.c", "lib/wait-process.c",
    "lib/xalloc-die.c", "lib/xconcat-filename.c", "lib/xmalloc.c", "lib/xmemdup0.c",
    "lib/xstrndup.c",
]

_BISON_GNULIB_LINUX_SRCS = [
    "lib/bitrotate.c", "lib/c-ctype.c", "lib/getprogname.c", "lib/gl_list.c",
    "lib/gl_xlist.c", "lib/sig-handler.c", "lib/xsize.c", "lib/xtime.c",
]

_PERL_SPECIAL_SRCS = ["op.c", "perl.c", "universal.c"]
_PERL_SRCS = [
    "av.c", "builtin.c", "caretx.c", "class.c", "deb.c", "doio.c", "doop.c",
    "dquote.c", "dump.c", "globals.c", "gv.c", "hv.c", "keywords.c", "locale.c",
    "mathoms.c", "mg.c", "miniperlmain.c", "mro_core.c", "numeric.c", "pad.c",
    "peep.c", "perlio.c", "perly.c", "pp.c", "pp_ctl.c", "pp_hot.c", "pp_pack.c",
    "pp_sort.c", "pp_sys.c", "reentr.c", "regcomp.c", "regcomp_debug.c",
    "regcomp_invlist.c", "regcomp_study.c", "regcomp_trie.c", "regexec.c",
    "run.c", "scope.c", "sv.c", "taint.c", "time64.c", "toke.c", "utf8.c", "util.c",
]

_BISON_RUNFILES_STUB_C = """#include <stddef.h>
void bazel_runfiles_init(const char *argv0) { (void)argv0; }
char *bazel_runfiles_bison_pkgdatadir(void) { return NULL; }
char *bazel_runfiles_m4(void) { return NULL; }
"""

_MACOS_ENDIAN_H = """#ifndef _RULES_LINUX_MACOS_ENDIAN_H
#define _RULES_LINUX_MACOS_ENDIAN_H
#include <libkern/OSByteOrder.h>
#define htobe16(x) OSSwapHostToBigInt16(x)
#define htole16(x) OSSwapHostToLittleInt16(x)
#define be16toh(x) OSSwapBigToHostInt16(x)
#define le16toh(x) OSSwapLittleToHostInt16(x)
#define htobe32(x) OSSwapHostToBigInt32(x)
#define htole32(x) OSSwapHostToLittleInt32(x)
#define be32toh(x) OSSwapBigToHostInt32(x)
#define le32toh(x) OSSwapLittleToHostInt32(x)
#define htobe64(x) OSSwapHostToBigInt64(x)
#define htole64(x) OSSwapHostToLittleInt64(x)
#define be64toh(x) OSSwapBigToHostInt64(x)
#define le64toh(x) OSSwapLittleToHostInt64(x)
#define __BYTE_ORDER BYTE_ORDER
#define __LITTLE_ENDIAN LITTLE_ENDIAN
#define __BIG_ENDIAN BIG_ENDIAN
#endif
"""

_MACOS_BYTESWAP_H = """#ifndef _RULES_LINUX_MACOS_BYTESWAP_H
#define _RULES_LINUX_MACOS_BYTESWAP_H
#define bswap_16(x) __builtin_bswap16(x)
#define bswap_32(x) __builtin_bswap32(x)
#define bswap_64(x) __builtin_bswap64(x)
#endif
"""


def _clean_env(tmp_dir: str) -> Dict[str, str]:
    return {
        "HOME": tmp_dir,
        "TMPDIR": tmp_dir,
        "LC_ALL": "C",
        "LANG": "C",
        "TZ": "UTC",
        "SOURCE_DATE_EPOCH": "0",
        "ZERO_AR_DATE": "1",
    }


def _run(cmd: Sequence[str], cwd: Optional[str], env: Dict[str, str]) -> None:
    res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={res.returncode}): {' '.join(cmd[:12])}...\n"
            f"STDOUT:\n{res.stdout[-2000:]}\nSTDERR:\n{res.stderr[-4000:]}"
        )


def _find_resource_dir(llvm_dir: str) -> str:
    cands = sorted(glob.glob(os.path.join(llvm_dir, "lib", "clang", "*")))
    for c in cands:
        if os.path.isfile(os.path.join(c, "include", "stddef.h")):
            return c
    raise RuntimeError(f"Could not find Clang resource dir under {llvm_dir}/lib/clang/*")


def _mkalltypes(in_paths: Sequence[str]) -> str:
    out_lines: List[str] = []
    re_typedef = re.compile(r"^TYPEDEF (.*) ([^ ]+);$")
    re_struct = re.compile(r"^STRUCT * ([^ ]+) (.*);$")
    re_union = re.compile(r"^UNION * ([^ ]+) (.*);$")
    for p in in_paths:
        with open(p, "r", encoding="utf-8") as f:
            for raw in f:
                ln = raw.rstrip("\r\n")
                m = re_typedef.match(ln)
                if m:
                    decl, nm = m.group(1), m.group(2)
                    out_lines.append(
                        f"#if defined(__NEED_{nm}) && !defined(__DEFINED_{nm})\n"
                        f"typedef {decl} {nm};\n"
                        f"#define __DEFINED_{nm}\n"
                        f"#endif\n"
                    )
                    continue
                m = re_struct.match(ln)
                if m:
                    nm, body = m.group(1), m.group(2)
                    out_lines.append(
                        f"#if defined(__NEED_struct_{nm}) && !defined(__DEFINED_struct_{nm})\n"
                        f"struct {nm} {body};\n"
                        f"#define __DEFINED_struct_{nm}\n"
                        f"#endif\n"
                    )
                    continue
                m = re_union.match(ln)
                if m:
                    nm, body = m.group(1), m.group(2)
                    out_lines.append(
                        f"#if defined(__NEED_union_{nm}) && !defined(__DEFINED_union_{nm})\n"
                        f"union {nm} {body};\n"
                        f"#define __DEFINED_union_{nm}\n"
                        f"#endif\n"
                    )
                    continue
                out_lines.append(ln + "\n")
    return "".join(out_lines)


def _parallel_compile(
    pool: concurrent.futures.ThreadPoolExecutor,
    tasks: List[Tuple[List[str], Optional[str]]],
    env: Dict[str, str],
) -> None:
    futs = [pool.submit(_run, cmd, cwd, env) for cmd, cwd in tasks]
    for fut in concurrent.futures.as_completed(futs):
        fut.result()


class HostCompiler:
    """Minimal self-contained C99/C11 compiler+linker driver using @llvm minimal clang."""

    def __init__(
        self,
        host_os: str,
        host_cpu: str,
        llvm_dir: str,
        resource_dir: str,
        sysroot_dir: str,
        kernel_headers_inc: str,
        env: Dict[str, str],
    ):
        self.host_os = host_os
        self.host_cpu = host_cpu
        self.llvm_dir = llvm_dir
        self.clang = os.path.join(llvm_dir, "bin", "clang")
        self.llvm_ar = os.path.join(llvm_dir, "bin", "llvm-ar")
        self.ld_lld = os.path.join(llvm_dir, "bin", "ld.lld")
        self.ld64_lld = os.path.join(llvm_dir, "bin", "ld64.lld")
        self.resource_dir = resource_dir
        self.sysroot_dir = sysroot_dir
        self.kernel_headers_inc = kernel_headers_inc
        self.env = env
        if host_os == "linux":
            self.target = f"{host_cpu}-linux-musl"
        else:
            darwin_cpu = "arm64" if host_cpu == "aarch64" else host_cpu
            self.target = f"{darwin_cpu}-apple-darwin"

    def base_cflags(self) -> List[str]:
        if self.host_os == "linux":
            return [
                f"--target={self.target}",
                f"-resource-dir={self.resource_dir}",
                "-nostdinc",
                "-isystem", os.path.join(self.resource_dir, "include"),
                "-isystem", os.path.join(self.sysroot_dir, "include"),
            ] + (["-isystem", self.kernel_headers_inc] if self.kernel_headers_inc else []) + [
                "-O2",
                "-fno-stack-protector",
                "-Wno-everything",
            ]
        return [
            f"--target={self.target}",
            f"-resource-dir={self.resource_dir}",
            "-isysroot", self.sysroot_dir,
            "-O2",
            "-Wno-everything",
        ]

    def compile_obj_cmd(
        self,
        src: str,
        out_o: str,
        extra_flags: Sequence[str],
    ) -> List[str]:
        os.makedirs(os.path.dirname(out_o), exist_ok=True)
        return [self.clang] + self.base_cflags() + list(extra_flags) + ["-c", src, "-o", out_o]

    def link_exe(
        self,
        objs: Sequence[str],
        out_bin: str,
        extra_ldflags: Sequence[str] = (),
    ) -> None:
        os.makedirs(os.path.dirname(out_bin), exist_ok=True)
        if self.host_os == "linux":
            lib_dir = os.path.join(self.sysroot_dir, "lib")
            cmd = [
                self.ld_lld,
                "-static",
                "--gc-sections",
                "-o", out_bin,
                os.path.join(lib_dir, "crt1.o"),
                os.path.join(lib_dir, "crti.o"),
            ] + list(objs) + [
                os.path.join(lib_dir, "libc.a"),
                os.path.join(lib_dir, "crtn.o"),
            ] + list(extra_ldflags)
        else:
            cmd = [
                self.clang,
                f"--target={self.target}",
                f"-resource-dir={self.resource_dir}",
                "-isysroot", self.sysroot_dir,
                f"-fuse-ld={self.ld64_lld}",
                "-o", out_bin,
            ] + list(objs) + list(extra_ldflags)
        _run(cmd, cwd=None, env=self.env)
        os.chmod(out_bin, 0o755)


def build_musl_sysroot(
    pool: concurrent.futures.ThreadPoolExecutor,
    musl_dir: str,
    llvm_dir: str,
    resource_dir: str,
    host_cpu: str,
    sysroot_dir: str,
    build_tmp: str,
    env: Dict[str, str],
) -> None:
    """Compiles musl-1.2.6 static libc.a + crt{1,i,n}.o + headers into sysroot_dir."""
    t0 = time.monotonic()
    clang = os.path.join(llvm_dir, "bin", "clang")
    llvm_ar = os.path.join(llvm_dir, "bin", "llvm-ar")
    target = f"{host_cpu}-linux-musl"

    inc_out = os.path.join(sysroot_dir, "include")
    lib_out = os.path.join(sysroot_dir, "lib")
    gen_int = os.path.join(build_tmp, "musl_obj", "src", "internal")
    gen_inc = os.path.join(build_tmp, "musl_obj", "include")
    obj_root = os.path.join(build_tmp, "musl_obj", "objs")
    os.makedirs(os.path.join(gen_inc, "bits"), exist_ok=True)
    os.makedirs(gen_int, exist_ok=True)
    os.makedirs(lib_out, exist_ok=True)
    os.makedirs(obj_root, exist_ok=True)

    # 1. Generate version.h, bits/alltypes.h, bits/syscall.h
    with open(os.path.join(gen_int, "version.h"), "w", encoding="utf-8") as f:
        f.write('#define VERSION "1.2.6"\n')

    alltypes_txt = _mkalltypes([
        os.path.join(musl_dir, "arch", host_cpu, "bits", "alltypes.h.in"),
        os.path.join(musl_dir, "include", "alltypes.h.in"),
    ])
    with open(os.path.join(gen_inc, "bits", "alltypes.h"), "w", encoding="utf-8") as f:
        f.write(alltypes_txt)

    with open(os.path.join(musl_dir, "arch", host_cpu, "bits", "syscall.h.in"), "r", encoding="utf-8") as f:
        sc_in = f.read()
    with open(os.path.join(gen_inc, "bits", "syscall.h"), "w", encoding="utf-8") as f:
        f.write(sc_in)
        f.write("\n")
        for ln in sc_in.splitlines():
            if "__NR_" in ln:
                f.write(ln.replace("__NR_", "SYS_") + "\n")

    # 2. Assemble unified public sysroot/include/ (generic < arch < generated)
    shutil.copytree(os.path.join(musl_dir, "include"), inc_out, dirs_exist_ok=True)
    shutil.copytree(os.path.join(musl_dir, "arch", "generic", "bits"), os.path.join(inc_out, "bits"), dirs_exist_ok=True)
    shutil.copytree(os.path.join(musl_dir, "arch", host_cpu, "bits"), os.path.join(inc_out, "bits"), dirs_exist_ok=True)
    shutil.copy2(os.path.join(gen_inc, "bits", "alltypes.h"), os.path.join(inc_out, "bits", "alltypes.h"))
    shutil.copy2(os.path.join(gen_inc, "bits", "syscall.h"), os.path.join(inc_out, "bits", "syscall.h"))

    # 3. Collect musl source files using exact arch-override rules from musl Makefile
    all_srcs: Dict[str, str] = {}
    src_root = os.path.join(musl_dir, "src")
    for root, _, files in os.walk(src_root):
        rel_dir = os.path.relpath(root, musl_dir).replace(os.sep, "/")
        if rel_dir.startswith("src/malloc/oldmalloc"):
            continue
        for fn in files:
            if fn.endswith((".c", ".s", ".S")):
                rel = f"{rel_dir}/{fn}"
                all_srcs[rel] = os.path.join(root, fn)

    selected: List[str] = []
    for rel in sorted(all_srcs.keys()):
        dir_part, base = rel.rsplit("/", 1)
        noext = base.rsplit(".", 1)[0]
        dir_base = dir_part.rsplit("/", 1)[-1]
        if dir_base in _MUSL_ARCH_DIRS:
            if dir_base == host_cpu:
                selected.append(rel)
            continue
        found_override = False
        for ext in (".s", ".S", ".c"):
            cand = f"{dir_part}/{host_cpu}/{noext}{ext}"
            if cand in all_srcs:
                found_override = True
                break
        if not found_override:
            selected.append(rel)

    musl_cflags = [
        f"--target={target}",
        f"-resource-dir={resource_dir}",
        "-std=c99",
        "-nostdinc",
        "-ffreestanding",
        "-fexcess-precision=standard",
        "-frounding-math",
        "-fno-strict-aliasing",
        "-Wa,--noexecstack",
        "-D_XOPEN_SOURCE=700",
        "-O2",
        "-fno-align-functions",
        "-fomit-frame-pointer",
        "-fno-unwind-tables",
        "-fno-asynchronous-unwind-tables",
        "-ffunction-sections",
        "-fdata-sections",
        "-fno-stack-protector",
        "-w",
        "-Qunused-arguments",
        f"-I{os.path.join(musl_dir, 'arch', host_cpu)}",
        f"-I{os.path.join(musl_dir, 'arch', 'generic')}",
        f"-I{gen_int}",
        f"-I{os.path.join(musl_dir, 'src', 'include')}",
        f"-I{os.path.join(musl_dir, 'src', 'internal')}",
        f"-I{gen_inc}",
        f"-I{os.path.join(musl_dir, 'include')}",
        f"-isystem{os.path.join(resource_dir, 'include')}",
    ]

    tasks: List[Tuple[List[str], Optional[str]]] = []
    obj_paths: List[str] = []
    for rel in selected:
        out_o = os.path.join(obj_root, rel.replace("/", "__") + ".o")
        obj_paths.append(out_o)
        extra = ["-O3"] if ("string/" in rel or "malloc/" in rel) else []
        tasks.append(([clang] + musl_cflags + extra + ["-c", all_srcs[rel], "-o", out_o], None))

    # Compile CRT objects too
    crt1_o = os.path.join(lib_out, "crt1.o")
    crti_o = os.path.join(lib_out, "crti.o")
    crtn_o = os.path.join(lib_out, "crtn.o")
    tasks.append(([clang] + musl_cflags + ["-DCRT", "-fno-addrsig", "-c", os.path.join(musl_dir, "crt", "crt1.c"), "-o", crt1_o], None))
    crti_src = os.path.join(musl_dir, "crt", host_cpu, "crti.s")
    crtn_src = os.path.join(musl_dir, "crt", host_cpu, "crtn.s")
    if not os.path.exists(crti_src):
        crti_src = os.path.join(musl_dir, "crt", "crti.c")
    if not os.path.exists(crtn_src):
        crtn_src = os.path.join(musl_dir, "crt", "crtn.c")
    tasks.append(([clang] + musl_cflags + ["-DCRT", "-c", crti_src, "-o", crti_o], None))
    tasks.append(([clang] + musl_cflags + ["-DCRT", "-c", crtn_src, "-o", crtn_o], None))

    _parallel_compile(pool, tasks, env)

    # Archive libc.a deterministically using an @rspfile so argv stays short
    rsp = os.path.join(build_tmp, "musl_objs.rsp")
    with open(rsp, "w", encoding="utf-8") as f:
        for p in sorted(obj_paths):
            f.write(p + "\n")
    libc_a = os.path.join(lib_out, "libc.a")
    _run([llvm_ar, "rcD", libc_a, f"@{rsp}"], cwd=None, env=env)
    print(f"[trace_tools] built musl-1.2.6 ({len(obj_paths)} objs) in {time.monotonic() - t0:.2f}s", flush=True)


def build_make(pool, hc: HostCompiler, make_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "make")
    gen = os.path.join(od, "gen")
    os.makedirs(gen, exist_ok=True)
    shutil.copy2(os.path.join(make_dir, "lib", "glob.in.h"), os.path.join(gen, "glob.h"))
    shutil.copy2(os.path.join(make_dir, "lib", "fnmatch.in.h"), os.path.join(gen, "fnmatch.h"))
    with open(os.path.join(make_dir, "src", "config.h"), "r", encoding="utf-8") as cf:
        mcfg = cf.read()
    if hc.host_os == "linux":
        mcfg = mcfg.replace("#define HAVE_DECL_BSD_SIGNAL 0", "#define HAVE_DECL_BSD_SIGNAL 1")
    with open(os.path.join(gen, "config.h"), "w", encoding="utf-8") as cf:
        cf.write(mcfg)
    flags = [
        "-DHAVE_CONFIG_H", "-D_GNU_SOURCE",
        "-include", os.path.join(gen, "config.h"),
        f"-I{gen}",
        f"-I{os.path.join(make_dir, 'src')}",
        f"-I{os.path.join(make_dir, 'lib')}",
    ]
    tasks = []
    objs = []
    for rel in _MAKE_SRCS:
        o = os.path.join(od, rel.replace("/", "__") + ".o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(os.path.join(make_dir, rel), o, flags), None))
    _parallel_compile(pool, tasks, hc.env)
    hc.link_exe(objs, out_bin)
    print(f"[trace_tools] built make in {time.monotonic() - t0:.2f}s", flush=True)


def build_bc(pool, hc: HostCompiler, bc_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "bc")
    flags = [
        "-DHAVE_CONFIG_H",
        f"-I{bc_dir}",
        f"-I{os.path.join(bc_dir, 'bc')}",
        f"-I{os.path.join(bc_dir, 'h')}",
    ]
    tasks = []
    objs = []
    for rel in _BC_SRCS:
        o = os.path.join(od, rel.replace("/", "__") + ".o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(os.path.join(bc_dir, rel), o, flags), None))
    _parallel_compile(pool, tasks, hc.env)
    hc.link_exe(objs, out_bin)
    print(f"[trace_tools] built bc in {time.monotonic() - t0:.2f}s", flush=True)


def build_toybox(pool, hc: HostCompiler, toybox_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "toybox")
    flags = [
        "-std=gnu11",
        "-D_GNU_SOURCE",
        f"-I{toybox_dir}",
        "-include", os.path.join(toybox_dir, "toybox_ver.h"),
    ]
    srcs = sorted(glob.glob(os.path.join(toybox_dir, "lib", "*.c")))
    for sub in ("toys/lsb", "toys/net", "toys/other", "toys/pending", "toys/posix"):
        for p in sorted(glob.glob(os.path.join(toybox_dir, sub, "*.c"))):
            bn = os.path.basename(p)
            if bn in ("passwd.c", "chcon.c") or bn.startswith("git"):
                continue
            srcs.append(p)
    if hc.host_os == "linux":
        os.makedirs(od, exist_ok=True)
        sn = os.path.join(od, "syslog_names.c")
        open(sn, "w").write("typedef struct { char *c_name; int c_val; } CODE; CODE facilitynames[] = {{0,-1}}; CODE prioritynames[] = {{0,-1}};\n")
        srcs.append(sn)
    else:
        srcs.append(os.path.join(toybox_dir, "stub_crypt.c"))
    srcs.append(os.path.join(toybox_dir, "main.c"))

    tasks = []
    objs = []
    for s in srcs:
        rel = os.path.relpath(s, toybox_dir).replace(os.sep, "__")
        o = os.path.join(od, rel + ".o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(s, o, flags), None))
    _parallel_compile(pool, tasks, hc.env)
    extra_ld = ["-lm"] if hc.host_os != "linux" else []
    hc.link_exe(objs, out_bin, extra_ld)
    print(f"[trace_tools] built toybox ({len(objs)} objs) in {time.monotonic() - t0:.2f}s", flush=True)


def build_bash(pool, hc: HostCompiler, bash_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "bash")
    gen_dir = os.path.join(od, "gen")
    os.makedirs(os.path.join(gen_dir, "builtins"), exist_ok=True)
    # Copy stdckdint.in.h -> gen/stdckdint.h
    shutil.copy2(os.path.join(bash_dir, "include", "stdckdint.in.h"), os.path.join(gen_dir, "stdckdint.h"))

    # On Linux musl, undefine glibc-only HAVE_DECL_SBRK/HAVE_SBRK/HAVE_SIGSETMASK quirks if needed via overlay
    base_inc = [
        f"-I{gen_dir}",
        f"-I{os.path.join(gen_dir, 'builtins')}",
        f"-I{bash_dir}",
        f"-I{os.path.join(bash_dir, 'builtins')}",
        f"-I{os.path.join(bash_dir, 'include')}",
        f"-I{os.path.join(bash_dir, 'lib')}",
        f"-I{os.path.join(bash_dir, 'lib', 'glob')}",
        f"-I{os.path.join(bash_dir, 'lib', 'sh')}",
        f"-I{os.path.join(bash_dir, 'lib', 'tilde')}",
    ]
    bt_flags = ["-std=gnu17", "-DHAVE_CONFIG_H", "-DBUILDTOOL", "-D_GNU_SOURCE"] + base_inc

    # Stage 1: build mkbuiltins, mksyntax, mksignames
    mkb_o = os.path.join(od, "mkbuiltins.o")
    mks_o = os.path.join(od, "mksyntax.o")
    mkg1_o = os.path.join(od, "mksignames.o")
    mkg2_o = os.path.join(od, "signames.o")
    _parallel_compile(pool, [
        (hc.compile_obj_cmd(os.path.join(bash_dir, "builtins", "mkbuiltins.c"), mkb_o, bt_flags), None),
        (hc.compile_obj_cmd(os.path.join(bash_dir, "mksyntax.c"), mks_o, bt_flags), None),
        (hc.compile_obj_cmd(os.path.join(bash_dir, "support", "mksignames.c"), mkg1_o, bt_flags), None),
        (hc.compile_obj_cmd(os.path.join(bash_dir, "support", "signames.c"), mkg2_o, bt_flags), None),
    ], hc.env)
    mkb_bin = os.path.join(od, "mkbuiltins")
    mks_bin = os.path.join(od, "mksyntax")
    mkg_bin = os.path.join(od, "mksignames")
    hc.link_exe([mkb_o], mkb_bin)
    hc.link_exe([mks_o], mks_bin)
    hc.link_exe([mkg1_o, mkg2_o], mkg_bin)

    # Run generators
    _run([mks_bin, "-o", os.path.join(gen_dir, "syntax.c")], cwd=None, env=hc.env)
    _run([mkg_bin, os.path.join(gen_dir, "signames.h")], cwd=None, env=hc.env)
    def_files = [os.path.join(bash_dir, "builtins", f"{d}.def") for d in _BASH_BUILTIN_DEFS]
    _run(
        [
            mkb_bin,
            "-externfile", "builtext.h",
            "-structfile", "builtins.c",
            "-includefile", "builtext.h",
            "-D", os.path.join(bash_dir, "builtins"),
        ] + def_files,
        cwd=os.path.join(gen_dir, "builtins"),
        env=hc.env,
    )

    # Stage 2: compile Bash
    sh_flags = ["-std=gnu17", "-DHAVE_CONFIG_H", "-DSHELL", "-D_GNU_SOURCE"] + base_inc
    srcs: List[str] = [
        os.path.join(bash_dir, "lib/glob/glob.c"),
        os.path.join(bash_dir, "lib/glob/gmisc.c"),
        os.path.join(bash_dir, "lib/glob/smatch.c"),
        os.path.join(bash_dir, "lib/glob/strmatch.c"),
        os.path.join(bash_dir, "lib/glob/xmbsrtowcs.c"),
        os.path.join(bash_dir, "lib/tilde/tilde.c"),
        os.path.join(bash_dir, "builtins/bashgetopt.c"),
        os.path.join(bash_dir, "builtins/common.c"),
        os.path.join(bash_dir, "builtins/evalfile.c"),
        os.path.join(bash_dir, "builtins/evalstring.c"),
        os.path.join(bash_dir, "builtins/getopt.c"),
        os.path.join(gen_dir, "builtins/builtins.c"),
        os.path.join(gen_dir, "syntax.c"),
    ]
    for d in _BASH_BUILTIN_DEFS:
        if d != "reserved":
            srcs.append(os.path.join(gen_dir, "builtins", f"{d}.c"))
    for rel in _BASH_LIBSH_SRCS:
        srcs.append(os.path.join(bash_dir, rel))
    for rel in _BASH_MAIN_SRCS:
        srcs.append(os.path.join(bash_dir, rel))

    tasks = []
    objs = []
    for idx, s in enumerate(srcs):
        o = os.path.join(od, f"o_{idx:03d}_{os.path.basename(s)}.o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(s, o, sh_flags), None))
    _parallel_compile(pool, tasks, hc.env)
    extra_ld = ["-liconv"] if hc.host_os == "macos" else []
    hc.link_exe(objs, out_bin, extra_ld)
    print(f"[trace_tools] built bash ({len(objs)} objs) in {time.monotonic() - t0:.2f}s", flush=True)


def build_m4(pool, hc: HostCompiler, m4_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "m4")
    cfg_dir = os.path.join(m4_dir, "gnulib", "config-darwin" if hc.host_os == "macos" else "config-linux")
    gnulib_inc = os.path.join(m4_dir, "gnulib", "lib")
    flags = [
        "-DHAVE_CONFIG_H", "-UDEBUG", "-D_GNU_SOURCE",
        f"-I{cfg_dir}",
        f"-I{gnulib_inc}",
        f"-I{m4_dir}",
        f"-I{os.path.join(m4_dir, 'src')}",
    ]
    srcs = [os.path.join(m4_dir, "gnulib", r) for r in _M4_GNULIB_SRCS]
    if hc.host_os == "macos":
        srcs += [os.path.join(m4_dir, "gnulib", r) for r in _M4_GNULIB_DARWIN_SRCS]
    else:
        srcs += [os.path.join(m4_dir, "gnulib", r) for r in _M4_GNULIB_LINUX_SRCS]
    for p in sorted(glob.glob(os.path.join(m4_dir, "src", "*.c"))):
        if os.path.basename(p) in ("stackovf.c", "ansi2knr.c"):
            continue
        srcs.append(p)

    tasks = []
    objs = []
    for idx, s in enumerate(srcs):
        o = os.path.join(od, f"o_{idx:03d}_{os.path.basename(s)}.o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(s, o, flags), None))
    _parallel_compile(pool, tasks, hc.env)
    hc.link_exe(objs, out_bin)
    print(f"[trace_tools] built m4 ({len(objs)} objs) in {time.monotonic() - t0:.2f}s", flush=True)


def build_flex(pool, hc: HostCompiler, flex_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "flex")
    flags = [
        "-DHAVE_ASSERT_H", "-DHAVE_LIMITS_H", "-DHAVE_NETINET_IN_H",
        "-DHAVE_REGEX_H", "-DHAVE_SYS_STAT_H", "-DHAVE_SYS_WAIT_H",
        "-DHAVE_UNISTD_H", "-DSTDC_HEADERS", '-DVERSION="2.6.4"',
        '-DM4="/bin/false"',
        f"-I{os.path.join(flex_dir, 'src')}",
    ]
    srcs = [
        p for p in sorted(glob.glob(os.path.join(flex_dir, "src", "*.c")))
        if not os.path.basename(p).startswith("lib")
    ]
    tasks = []
    objs = []
    for idx, s in enumerate(srcs):
        o = os.path.join(od, f"o_{idx:03d}_{os.path.basename(s)}.o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(s, o, flags), None))
    _parallel_compile(pool, tasks, hc.env)
    hc.link_exe(objs, out_bin)
    print(f"[trace_tools] built flex ({len(objs)} objs) in {time.monotonic() - t0:.2f}s", flush=True)


def build_bison(pool, hc: HostCompiler, bison_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "bison")
    os.makedirs(od, exist_ok=True)
    stub_c = os.path.join(od, "bazel_runfiles_stub.c")
    with open(stub_c, "w", encoding="utf-8") as f:
        f.write(_BISON_RUNFILES_STUB_C)

    cfg_dir = os.path.join(bison_dir, "gnulib", "config-darwin" if hc.host_os == "macos" else "config-linux")
    gnulib_inc = os.path.join(bison_dir, "gnulib", "lib")
    flags = [
        "-std=c99", "-DHAVE_CONFIG_H", "-D_GNU_SOURCE",
        f"-I{cfg_dir}",
        f"-I{gnulib_inc}",
        f"-I{os.path.join(bison_dir, 'bison-lib')}",
        f"-I{os.path.join(bison_dir, 'lib')}",
        f"-I{bison_dir}",
        f"-I{os.path.join(bison_dir, 'src')}",
    ]

    srcs: List[str] = [stub_c]
    for r in _BISON_GNULIB_SRCS:
        # musl provides __fpending natively in libc.a; gnulib fpending.c expects glibc FILE internals
        if hc.host_os == "linux" and r == "lib/fpending.c":
            continue
        p = os.path.join(bison_dir, "gnulib", r)
        if os.path.isfile(p):
            srcs.append(p)
    for p in sorted(glob.glob(os.path.join(bison_dir, "gnulib", "lib", "bitset", "*.c"))):
        srcs.append(p)
    if hc.host_os != "macos":
        for r in _BISON_GNULIB_LINUX_SRCS:
            p = os.path.join(bison_dir, "gnulib", r)
            if os.path.isfile(p):
                srcs.append(p)
    for p in sorted(glob.glob(os.path.join(bison_dir, "bison-lib", "*.c"))):
        srcs.append(p)
    for p in sorted(glob.glob(os.path.join(bison_dir, "src", "*.c"))):
        bn = os.path.basename(p)
        if bn.startswith("scan-") and not bn.endswith("-c.c"):
            continue
        srcs.append(p)

    tasks = []
    objs = []
    for idx, s in enumerate(srcs):
        o = os.path.join(od, f"o_{idx:03d}_{os.path.basename(s)}.o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(s, o, flags), None))
    _parallel_compile(pool, tasks, hc.env)
    hc.link_exe(objs, out_bin)
    print(f"[trace_tools] built bison ({len(objs)} objs) in {time.monotonic() - t0:.2f}s", flush=True)



_GAWK_CONFIG_H = '''#ifndef _RULES_LINUX_GAWK_CONFIG_H
#define _RULES_LINUX_GAWK_CONFIG_H
#define GETGROUPS_T gid_t
#define GETPGRP_VOID 1
#define HAVE_ARPA_INET_H 1
#define HAVE_ATEXIT 1
#define HAVE_BTOWC 1
#define HAVE_CLOCK_GETTIME 1
#define HAVE_C_VARARRAYS 1
#define HAVE_FCNTL_H 1
#define HAVE_FMOD 1
#define HAVE_GAI_STRERROR 1
#define HAVE_GETADDRINFO 1
#define HAVE_GETDTABLESIZE 1
#define HAVE_GETGRENT 1
#define HAVE_GETGROUPS 1
#define HAVE_GETTIMEOFDAY 1
#define HAVE_GRANTPT 1
#define HAVE_ICONV 1
#define HAVE_INTMAX_T 1
#define HAVE_INTTYPES_H 1
#define HAVE_ISASCII 1
#define HAVE_ISBLANK 1
#define HAVE_LANGINFO_CODESET 1
#define HAVE_LC_MESSAGES 1
#define HAVE_LOCALE_H 1
#define HAVE_LONG_LONG_INT 1
#define HAVE_LSTAT 1
#define HAVE_MBRTOWC 1
#define HAVE_MEMORY_H 1
#define HAVE_NETDB_H 1
#define HAVE_NETINET_IN_H 1
#define HAVE_POSIX_OPENPT 1
#define HAVE_POSIX_SPAWNP 1
#define HAVE_SETENV 1
#define HAVE_SETLOCALE 1
#define HAVE_SETSID 1
#define HAVE_SIGPROCMASK 1
#define HAVE_SOCKADDR_STORAGE 1
#define HAVE_SOCKETS 1
#define HAVE_SPAWN_H 1
#define HAVE_STDBOOL_H 1
#define HAVE_STDDEF_H 1
#define HAVE_STDINT_H 1
#define HAVE_STDIO_H 1
#define HAVE_STDLIB_H 1
#define HAVE_STRCASECMP 1
#define HAVE_STRCOLL 1
#define HAVE_STRFTIME 1
#define HAVE_STRINGIZE 1
#define HAVE_STRINGS_H 1
#define HAVE_STRING_H 1
#define HAVE_STRNCASECMP 1
#define HAVE_STRSIGNAL 1
#define HAVE_STRUCT_GROUP_GR_PASSWD 1
#define HAVE_STRUCT_PASSWD_PW_PASSWD 1
#define HAVE_STRUCT_STAT_ST_BLKSIZE 1
#define HAVE_SYS_IOCTL_H 1
#define HAVE_SYS_PARAM_H 1
#define HAVE_SYS_SELECT_H 1
#define HAVE_SYS_SOCKET_H 1
#define HAVE_SYS_STAT_H 1
#define HAVE_SYS_TIME_H 1
#define HAVE_SYS_TYPES_H 1
#define HAVE_SYS_WAIT_H 1
#define HAVE_TERMIOS_H 1
#define HAVE_TIMEGM 1
#define HAVE_UINTMAX_T 1
#define HAVE_UNISTD_H 1
#define HAVE_UNSIGNED_LONG_LONG_INT 1
#define HAVE_WAITPID 1
#define HAVE_WCHAR_H 1
#define HAVE_WCTYPE 1
#define HAVE_WCTYPE_H 1
#define HAVE_WCTYPE_T 1
#define HAVE_WINT_T 1
#if defined(__linux__)
#define HAVE_FWRITE_UNLOCKED 1
#define HAVE_UCHAR_H 1
#define HAVE_C32RTOMB 1
#define HAVE_MBRTOC32 1
#endif
#define PACKAGE "gawk"
#define PACKAGE_BUGREPORT "bug-gawk@gnu.org"
#define PACKAGE_NAME "GNU Awk"
#define PACKAGE_STRING "GNU Awk 5.4.0"
#define PACKAGE_TARNAME "gawk"
#define PACKAGE_URL "https://www.gnu.org/software/gawk/"
#define PACKAGE_VERSION "5.4.0"
#define PRINTF_HAS_A_FORMAT 1
#define PRINTF_HAS_F_FORMAT 1
#define SIZEOF_UNSIGNED_INT 4
#define SIZEOF_UNSIGNED_LONG 8
#define SIZEOF_VOID_P 8
#define STDC_HEADERS 1
#define TIME_T_IN_SYS_TYPES_H 1
#define VERSION "5.4.0"
#define _FILE_OFFSET_BITS 64
#define restrict __restrict__
#define FLEXIBLE_ARRAY_MEMBER /**/
#define _GL_ATTRIBUTE_PURE
#define _GL_ATTRIBUTE_CONST
#define _GL_ATTRIBUTE_MALLOC
#define _GL_ATTRIBUTE_DEALLOC_FREE
#define _GL_ATTRIBUTE_DEALLOC(f, i)
#define _GL_ATTRIBUTE_RETURNS_NONNULL
#define _GL_ATTRIBUTE_COLD
#define _GL_ATTRIBUTE_FALLTHROUGH
#define _GL_ATTRIBUTE_NONNULL(p)
#define _GL_ATTRIBUTE_MAYBE_UNUSED
#define _GL_ATTRIBUTE_NODISCARD
#define _GL_ATTRIBUTE_FORMAT(s)
#define _GL_INLINE static inline
#define _GL_EXTERN_INLINE static inline
#define _GL_INLINE_HEADER_BEGIN
#define _GL_INLINE_HEADER_END
#define _GL_UNUSED
#include <stdbool.h>
#include "custom.h"
#endif
'''

_GAWK_SRCS = [
    "support/dfa.c", "support/getopt.c", "support/getopt1.c", "support/localeinfo.c",
    "support/malloc/dynarray_at_failure.c", "support/malloc/dynarray_emplace_enlarge.c",
    "support/malloc/dynarray_finalize.c", "support/malloc/dynarray_resize.c",
    "support/malloc/dynarray_resize_clear.c", "support/minrx.c", "support/random.c",
    "support/regex.c",
    "array.c", "awkgram.c", "builtin.c", "cint_array.c", "command.c", "debug.c",
    "eval.c", "ext.c", "field.c", "floatcomp.c", "gawkapi.c", "gawkmisc.c",
    "int_array.c", "io.c", "main.c", "mpfr.c", "msg.c", "node.c", "printf.c",
    "profile.c", "re.c", "replace.c", "str_array.c", "symbol.c", "version.c",
]


def build_gawk(pool, hc: HostCompiler, gawk_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "gawk")
    gen = os.path.join(od, "gen")
    os.makedirs(gen, exist_ok=True)
    with open(os.path.join(gen, "config.h"), "w", encoding="utf-8") as cf:
        cf.write(_GAWK_CONFIG_H)
    flags = [
        "-std=gnu11", "-DHAVE_CONFIG_H", "-DGAWK", "-D_GNU_SOURCE",
        '-DDEFPATH=".:/nonexistent/awk"',
        '-DDEFLIBPATH="/nonexistent/gawk"',
        '-DSHLIBEXT="so"',
        '-DLOCALEDIR="/nonexistent/locale"',
        f"-I{gen}",
        f"-I{gawk_dir}",
        f"-I{os.path.join(gawk_dir, 'support')}",
    ]
    tasks = []
    objs = []
    for idx, rel in enumerate(_GAWK_SRCS):
        o = os.path.join(od, f"g_{idx:03d}_{os.path.basename(rel)}.o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(os.path.join(gawk_dir, rel), o, flags), None))
    _parallel_compile(pool, tasks, hc.env)
    extra_ld = ["-lm", "-liconv"] if hc.host_os == "macos" else []
    hc.link_exe(objs, out_bin, extra_ld)
    print(f"[trace_tools] built gawk ({len(objs)} objs) in {time.monotonic() - t0:.2f}s", flush=True)


def build_perl(pool, hc: HostCompiler, perl_dir: str, out_bin: str, tmp: str) -> None:
    t0 = time.monotonic()
    od = os.path.join(tmp, "perl")
    gen_dir = os.path.join(od, "gen")
    os.makedirs(gen_dir, exist_ok=True)

    # Create musl-compatible config.h overlay on Linux (musl lacks execinfo.h / ustat.h / glibc internals)
    with open(os.path.join(perl_dir, "config.h"), "r", encoding="utf-8") as f:
        cfg_txt = f.read()
    if hc.host_os == "linux":
        for sym in ("HAS_GNULIBC", "HAS_BACKTRACE", "I_EXECINFO", "HAS_USTAT", "HAS_SYS_ERRLIST", "HAS_DLADDR", "PERL_LC_ALL_USES_NAME_VALUE_PAIRS"):
            cfg_txt = cfg_txt.replace(f"#define {sym}", f"/* #undef {sym} */")
        cfg_txt = cfg_txt.replace("#define I_SYS_FILE", "#define I_FCNTL\n#define I_SYS_FILE")
    with open(os.path.join(gen_dir, "config.h"), "w", encoding="utf-8") as f:
        f.write(cfg_txt)

    # Stage 1: build & run generate_uudmap
    uud_o = os.path.join(od, "generate_uudmap.o")
    _run(hc.compile_obj_cmd(os.path.join(perl_dir, "generate_uudmap.c"), uud_o, [f"-I{gen_dir}", f"-I{perl_dir}"]), None, hc.env)
    uud_bin = os.path.join(od, "generate_uudmap")
    hc.link_exe([uud_o], uud_bin)
    _run(
        [
            uud_bin,
            os.path.join(gen_dir, "uudmap.h"),
            os.path.join(gen_dir, "bitcount.h"),
            os.path.join(gen_dir, "mg_data.h"),
        ],
        cwd=None,
        env=hc.env,
    )

    # Stage 2: compile miniperl
    common = [
        "-DPERL_CORE", "-DNO_LOCALE", "-fno-strict-aliasing", "-D_LARGEFILE_SOURCE",
        "-D_FILE_OFFSET_BITS=64", "-D_GNU_SOURCE",
        "-include", os.path.join(gen_dir, "config.h"),
        f"-I{gen_dir}",
        f"-I{perl_dir}",
    ]
    special = common + ["-DPERL_IS_MINIPERL", "-DPERL_EXTERNAL_GLOB"]

    tasks = []
    objs = []
    for rel in _PERL_SPECIAL_SRCS:
        o = os.path.join(od, f"sp_{rel}.o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(os.path.join(perl_dir, rel), o, special), None))
    for rel in _PERL_SRCS:
        o = os.path.join(od, f"p_{rel}.o")
        objs.append(o)
        tasks.append((hc.compile_obj_cmd(os.path.join(perl_dir, rel), o, common), None))
    _parallel_compile(pool, tasks, hc.env)
    extra_ld = ["-lm"] if hc.host_os != "linux" else []
    hc.link_exe(objs, out_bin, extra_ld)
    print(f"[trace_tools] built perl ({len(objs)} objs) in {time.monotonic() - t0:.2f}s", flush=True)


def write_hostcc_wrapper(
    out_path: str,
    bash_bin: str,
    hc: HostCompiler,
    macos_compat_inc: str,
) -> None:
    """Writes a self-contained hostcc wrapper using @llvm minimal clang + our sysroot."""
    if hc.host_os == "linux":
        lib_dir = os.path.join(hc.sysroot_dir, "lib")
        cflags = " ".join(shlex.quote(x) for x in hc.base_cflags())
        body = f"""#!{bash_bin}
COMPILE_ONLY=0
PREPROC=0
OUT=""
ARGS=()
prev=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then OUT="$a"; prev=""; ARGS+=("$a"); continue; fi
  case "$a" in
    -o) prev="-o"; ARGS+=("$a") ;;
    -c|-S) COMPILE_ONLY=1; ARGS+=("$a") ;;
    -E|-M|-MM) PREPROC=1; COMPILE_ONLY=1; ARGS+=("$a") ;;
    -lpthread|-pthread|-rdynamic|-ldl|-lm|-lrt|-lutil|-lresolv|-lc) ;;
    *) ARGS+=("$a") ;;
  esac
done
if [ "$COMPILE_ONLY" = 1 ]; then
  exec {shlex.quote(hc.clang)} {cflags} "${{ARGS[@]}}"
else
  exec {shlex.quote(hc.clang)} {cflags} -static -nostdlib -fuse-ld={shlex.quote(hc.ld_lld)} \\
    {shlex.quote(os.path.join(lib_dir, "crt1.o"))} {shlex.quote(os.path.join(lib_dir, "crti.o"))} \\
    "${{ARGS[@]}}" \\
    {shlex.quote(os.path.join(lib_dir, "libc.a"))} {shlex.quote(os.path.join(lib_dir, "crtn.o"))}
fi
"""
    else:
        cflags = " ".join(shlex.quote(x) for x in hc.base_cflags() + ["-isystem", macos_compat_inc])
        body = f"""#!{bash_bin}
COMPILE_ONLY=0
ARGS=()
for a in "$@"; do
  case "$a" in
    -c|-S|-E|-M|-MM) COMPILE_ONLY=1; ARGS+=("$a") ;;
    *) ARGS+=("$a") ;;
  esac
done
if [ "$COMPILE_ONLY" = 1 ]; then
  exec {shlex.quote(hc.clang)} {cflags} "${{ARGS[@]}}"
else
  exec {shlex.quote(hc.clang)} {cflags} -fuse-ld={shlex.quote(hc.ld64_lld)} "${{ARGS[@]}}"
fi
"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(body)
    os.chmod(out_path, 0o755)


def main() -> int:
    ap = argparse.ArgumentParser(description="Bootstrap 100% from-source trace tools for rules_linux")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--host-os", required=True, choices=("linux", "macos"))
    ap.add_argument("--host-cpu", required=True, choices=("x86_64", "aarch64"))
    ap.add_argument("--llvm-dir", required=True)
    ap.add_argument("--musl-dir", required=True)
    ap.add_argument("--macos-sdk-dir", default="")
    ap.add_argument("--kernel-headers-dir", default="")
    ap.add_argument("--make-dir", required=True)
    ap.add_argument("--toybox-dir", required=True)
    ap.add_argument("--bash-dir", required=True)
    ap.add_argument("--bc-dir", required=True)
    ap.add_argument("--m4-dir", required=True)
    ap.add_argument("--flex-dir", required=True)
    ap.add_argument("--bison-dir", required=True)
    ap.add_argument("--perl-dir", required=True)
    ap.add_argument("--gawk-dir", required=True)
    args = ap.parse_args()

    t_all = time.monotonic()
    out_dir = os.path.abspath(args.out_dir)
    bin_dir = os.path.join(out_dir, "bin")
    share_dir = os.path.join(out_dir, "share")
    os.makedirs(bin_dir, exist_ok=True)
    os.makedirs(share_dir, exist_ok=True)

    llvm_dir = os.path.realpath(args.llvm_dir)
    musl_dir = os.path.realpath(args.musl_dir)
    resource_dir = _find_resource_dir(llvm_dir)

    with tempfile.TemporaryDirectory(prefix="rl_bootstrap_") as tmp:
        env = _clean_env(tmp)
        max_workers = max(1, os.cpu_count() or 4)
        macos_compat_inc = ""
        if args.host_os == "linux":
            sysroot_dir = os.path.join(out_dir, "sysroot")
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                build_musl_sysroot(pool, musl_dir, llvm_dir, resource_dir, args.host_cpu, sysroot_dir, tmp, env)
        else:
            sysroot_dir = os.path.join(os.path.realpath(args.macos_sdk_dir), "sysroot")
            macos_compat_inc = os.path.join(out_dir, "sysroot", "elf_compat")
            os.makedirs(macos_compat_inc, exist_ok=True)
            shutil.copy2(os.path.join(musl_dir, "include", "elf.h"), os.path.join(macos_compat_inc, "elf.h"))
            with open(os.path.join(macos_compat_inc, "endian.h"), "w", encoding="utf-8") as f:
                f.write(_MACOS_ENDIAN_H)
            with open(os.path.join(macos_compat_inc, "byteswap.h"), "w", encoding="utf-8") as f:
                f.write(_MACOS_BYTESWAP_H)

        kh_inc = ""
        if args.host_os == "linux" and args.kernel_headers_dir:
            kh_inc = os.path.join(os.path.realpath(args.kernel_headers_dir), "include")
        hc = HostCompiler(args.host_os, args.host_cpu, llvm_dir, resource_dir, sysroot_dir, kh_inc, env)

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            build_make(pool, hc, os.path.realpath(args.make_dir), os.path.join(bin_dir, "make"), tmp)
            build_bc(pool, hc, os.path.realpath(args.bc_dir), os.path.join(bin_dir, "bc"), tmp)
            build_toybox(pool, hc, os.path.realpath(args.toybox_dir), os.path.join(bin_dir, "toybox"), tmp)
            build_bash(pool, hc, os.path.realpath(args.bash_dir), os.path.join(bin_dir, "bash"), tmp)
            build_m4(pool, hc, os.path.realpath(args.m4_dir), os.path.join(bin_dir, "m4"), tmp)
            build_flex(pool, hc, os.path.realpath(args.flex_dir), os.path.join(bin_dir, "flex"), tmp)
            build_bison(pool, hc, os.path.realpath(args.bison_dir), os.path.join(bin_dir, "bison"), tmp)
            build_gawk(pool, hc, os.path.realpath(args.gawk_dir), os.path.join(bin_dir, "gawk"), tmp)
            build_perl(pool, hc, os.path.realpath(args.perl_dir), os.path.join(bin_dir, "perl"), tmp)

        bison_data_dst = os.path.join(share_dir, "bison")
        if os.path.exists(bison_data_dst):
            shutil.rmtree(bison_data_dst)
        shutil.copytree(os.path.join(os.path.realpath(args.bison_dir), "data"), bison_data_dst)

        perl_share = os.path.join(share_dir, "perl")
        if os.path.lexists(perl_share):
            os.unlink(perl_share)
        os.symlink(os.path.realpath(args.perl_dir), perl_share)

        hostcc_path = os.path.join(bin_dir, "hostcc")
        write_hostcc_wrapper(hostcc_path, os.path.join(bin_dir, "bash"), hc, macos_compat_inc)

        stub_c = os.path.join(tmp, "empty_host_stub.c")
        with open(stub_c, "w", encoding="utf-8") as sf:
            sf.write("static int _rl_host_stub = 0;\n")
        empty_host_o = os.path.join(out_dir, "share", "empty_host.o")
        _run(hc.compile_obj_cmd(stub_c, empty_host_o, []), cwd=None, env=env)

    # Mark installed host binaries read-only (0555) so no downstream symlink can ever overwrite them
    for fn in os.listdir(bin_dir):
        fp = os.path.join(bin_dir, fn)
        if os.path.isfile(fp) and not os.path.islink(fp):
            os.chmod(fp, 0o555)

    manifest = {
        "host_os": args.host_os,
        "host_cpu": args.host_cpu,
        "llvm_dir": llvm_dir,
        "resource_dir": resource_dir,
        "clang": os.path.join(llvm_dir, "bin", "clang"),
        "ld_lld": os.path.join(llvm_dir, "bin", "ld.lld"),
        "llvm_ar": os.path.join(llvm_dir, "bin", "llvm-ar"),
        "llvm_nm": os.path.join(llvm_dir, "bin", "llvm-nm"),
        "llvm_objcopy": os.path.join(llvm_dir, "bin", "llvm-objcopy"),
        "llvm_objdump": os.path.join(llvm_dir, "bin", "llvm-objdump"),
        "llvm_readelf": os.path.join(llvm_dir, "bin", "llvm-readelf"),
        "llvm_strip": os.path.join(llvm_dir, "bin", "llvm-strip"),
        "make": os.path.join(bin_dir, "make"),
        "toybox": os.path.join(bin_dir, "toybox"),
        "bash": os.path.join(bin_dir, "bash"),
        "bc": os.path.join(bin_dir, "bc"),
        "m4": os.path.join(bin_dir, "m4"),
        "flex": os.path.join(bin_dir, "flex"),
        "bison": os.path.join(bin_dir, "bison"),
        "bison_pkgdatadir": os.path.join(share_dir, "bison"),
        "gawk": os.path.join(bin_dir, "gawk"),
        "perl": os.path.join(bin_dir, "perl"),
        "perl_root": os.path.join(share_dir, "perl"),
        "hostcc": os.path.join(bin_dir, "hostcc"),
        "empty_host_o": os.path.join(share_dir, "empty_host.o"),
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
        f.write("\n")

    print(f"[trace_tools] ALL 8 tools + musl sysroot built in {time.monotonic() - t_all:.2f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
