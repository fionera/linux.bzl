"""Hermetic Kbuild graph exporter driven by source-built instrumented GNU Make 4.4.1.

Supports two zero-shell modes (PATH=/none BAZEL_SH=/none):
  1. Runnable `linux_kernel_sync` mode (invoked by sync_launcher.c via rules_python).
  2. Reproducible Bzlmod `--repo-mode` (invoked inside `linux_kernels` repository_rule
     using `@rules_linux_trace_tools`, emitting BUILD.bazel/graph_data.bzl directly
     inside `external/+linux_kernels+<name>/` with ZERO checked-in rendered files).
"""

import argparse
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from emit_bazel import build_compile_commands_manifest_json, emit_split_packages, emit_unified_package
from normalize_ir import normalize_trace

_TOYBOX_ALL_APPLETS = (
    "awk", "basename", "bunzip2", "bzcat", "cat", "chmod", "chown", "cksum",
    "cmp", "comm", "cp", "cpio", "cut", "date", "dd", "diff", "dirname",
    "echo", "env", "expr", "false", "file", "find", "grep",
    "head", "hostname", "id", "install", "ln", "ls", "md5sum", "mkdir",
    "mktemp", "mv", "nproc", "od", "paste", "patch", "printf", "pwd",
    "readlink", "realpath", "rm", "rmdir", "sed", "seq", "sleep", "sort",
    "split", "stat", "sync", "tail", "tar", "tee", "test", "touch", "tr",
    "true", "truncate", "uname", "uniq", "wc", "which", "whoami", "xargs",
    "xzcat", "yes",
)

_PERL_STDLIB_SUBDIRS = (
    "lib", "dist/PathTools", "dist/PathTools/lib", "dist/Exporter/lib",
    "dist/constant/lib", "dist/Carp/lib", "cpan/Getopt-Long/lib",
    "cpan/File-Path/lib", "cpan/Text-Tabs/lib", "ext/File-Find/lib",
)

_ARCH_TO_TRIPLE = {
    "x86_64": "x86_64-linux-gnu",
    "i386": "i686-linux-gnu",
    "arm64": "aarch64-linux-gnu",
    "aarch64": "aarch64-linux-gnu",
    "arm": "arm-linux-gnueabihf",
    "riscv": "riscv64-linux-gnu",
    "riscv64": "riscv64-linux-gnu",
}

_PORTABLE_PKG_CONFIG_BODY = """want_cflags=0; want_libs=0; want_exists=0; want_modver=0; pkgs=""
for a in "$@"; do
  case "$a" in
    --cflags|--cflags-only-I) want_cflags=1 ;;
    --libs|--libs-only-l|--libs-only-L|--static) want_libs=1 ;;
    --exists) want_exists=1 ;;
    --modversion) want_modver=1 ;;
    -*) ;;
    *) pkgs="$pkgs $a" ;;
  esac
done
out=""
for p in $pkgs; do
  case "$p" in
    libelf)
      [ "$want_modver" = 1 ] && { echo "0.195"; exit 0; }
      [ "$want_libs" = 1 ] && out="$out -lelf -lz"
      ;;
    libdw)
      [ "$want_modver" = 1 ] && { echo "0.195"; exit 0; }
      [ "$want_libs" = 1 ] && out="$out -ldw -lelf -lz"
      ;;
    zlib)
      [ "$want_modver" = 1 ] && { echo "1.4"; exit 0; }
      [ "$want_libs" = 1 ] && out="$out -lz"
      ;;
    libcrypto|openssl)
      [ "$want_modver" = 1 ] && { echo "4.1.1"; exit 0; }
      [ "$want_libs" = 1 ] && out="$out -lcrypto"
      ;;
    *) [ "$want_exists" = 1 ] && exit 1 ;;
  esac
done
[ "$want_exists" = 1 ] && exit 0
echo "$out"
"""


def _resolve_rf(rf_root: str, rel: str) -> str:
    if not rel:
        return ""
    if os.path.isabs(rel):
        return rel
    if rel.startswith("../"):
        return os.path.abspath(os.path.join(rf_root, rel[3:]))
    p1 = os.path.join(rf_root, "_main", rel)
    if os.path.exists(p1):
        return os.path.abspath(p1)
    return os.path.abspath(os.path.join(rf_root, rel))



_KCONFIG_SPACED_EQ_RE = re.compile(rb"^[ \t]*(CONFIG_[A-Za-z0-9_]+)[ \t]*=[ \t]*", re.MULTILINE)


def _normalize_kconfig_fragment(data: bytes) -> bytes:
    """Normalize 'CONFIG_FOO = val' -> 'CONFIG_FOO=val' so scripts/kconfig/conf reads spaced fragments."""
    return _KCONFIG_SPACED_EQ_RE.sub(rb"\1=", data)

def _canonical_autoconf_sha256(path: str) -> str:
    lines = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            lines.append(s)
    lines.sort()
    h = hashlib.sha256()
    for s in lines:
        h.update((s + "\n").encode("utf-8"))
    return h.hexdigest()


def _write_exec_script(path: str, bash_bin: str, body: str) -> None:
    if os.path.lexists(path):
        os.unlink(path)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"#!{bash_bin}\n{body}\n")
    os.chmod(path, 0o755)


def _write_minimal_btf_blob(path: str) -> None:
    # Minimal valid BTF header (24 bytes): magic=0xeb9f, version=1, flags=0, hdr_len=24
    with open(path, "wb") as f:
        f.write(struct.pack("<HBBIIIII", 0xEB9F, 1, 0, 24, 0, 0, 0, 0))


def _write_stub_cc_and_ld(
    shim_dir: str,
    bash_abs: str,
    stubs_dir: str,
    cfg: Dict[str, Any],
    t_cc: str,
    t_ld: str,
    t_objcopy: str,
    t_pref: List[str],
    stub_files: Dict[str, str],
    pahole_bin: Optional[str],
    use_stub_cc: bool,
) -> None:
    t_pref_q = " ".join(shlex.quote(x) for x in t_pref)
    if not use_stub_cc:
        _write_exec_script(
            os.path.join(shim_dir, "kbuild-cc"),
            bash_abs,
            f'exec {shlex.quote(t_cc)} {t_pref_q} "$@"',
        )
        _write_exec_script(os.path.join(shim_dir, "kbuild-ld"), bash_abs, f'exec {shlex.quote(t_ld)} "$@"')
        return

    os.makedirs(stubs_dir, exist_ok=True)
    stub_empty_o = os.path.join(stubs_dir, "empty.o")
    stub_mod_o = os.path.join(stubs_dir, "empty_mod.o")
    stub_lto_o = os.path.join(stubs_dir, "empty_lto.o")
    stub_lto_mod_o = os.path.join(stubs_dir, "empty_lto_mod.o")
    stub_vmlinux = os.path.join(stubs_dir, "empty_vmlinux")

    empty_c = stub_files["empty_c"]
    empty_mod_c = stub_files["empty_mod_c"]
    empty_vm_s = stub_files[cfg["srcarch"]] if cfg["srcarch"] in stub_files else stub_files["x86"]
    stub_env = {"PATH": shim_dir, "HOME": stubs_dir}
    arch_stub_flags = ["-mabi=lp64", "-march=rv64imac"] if cfg["srcarch"] == "riscv" else []

    subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-g", "-O2", "-fno-asynchronous-unwind-tables", "-fomit-frame-pointer", "-c", empty_c, "-o", stub_empty_o], env=stub_env, check=True)
    subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-g", "-O2", "-fno-asynchronous-unwind-tables", "-fomit-frame-pointer", "-c", empty_mod_c, "-o", stub_mod_o], env=stub_env, check=True)
    if cfg.get("compiler", "clang") == "clang":
        subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-flto=thin", "-O2", "-c", empty_c, "-o", stub_lto_o], env=stub_env, check=True)
        subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-flto=thin", "-O2", "-c", empty_mod_c, "-o", stub_lto_mod_o], env=stub_env, check=True)
    vm_o = os.path.join(stubs_dir, "empty_vmlinux.o")
    subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-g", "-c", empty_vm_s, "-o", vm_o], env=stub_env, check=True)
    subprocess.run([t_ld, "-o", stub_vmlinux, vm_o, stub_empty_o], env=stub_env, check=True)
    # Embed a valid minimal .BTF section in stub_vmlinux so BTF [M] / link-vmlinux.sh objcopy succeeds during stub-CC trace
    if pahole_bin:
        subprocess.run([pahole_bin, "-J", "-j1", stub_vmlinux], env=dict(stub_env, LLVM_OBJCOPY=t_objcopy), check=True)
    else:
        btf_blob = os.path.join(stubs_dir, "min.btf")
        _write_minimal_btf_blob(btf_blob)
        subprocess.run([t_objcopy, "--add-section", f".BTF={btf_blob}", stub_vmlinux], env=stub_env, check=True)

    cc_body = f"""OUT=""
DEP=""
IS_C=0
IS_MOD=0
IS_LTO=0
PASS=0
prev=""
for a in "$@"; do
  case "$prev" in
    -o) OUT="$a"; prev=""; continue ;;
    -MF) DEP="$a"; prev=""; continue ;;
  esac
  case "$a" in
    -c) IS_C=1 ;;
    -DMODULE) IS_MOD=1 ;;
    -flto|-flto=*) IS_LTO=1 ;;
    -E|-S|-v|--version|-dM) PASS=1 ;;
    -o|-MF) prev="$a" ;;
    -Wp,-MMD,*|-Wp,-MD,*) DEP="${{a#*,*,}}" ;;
    /dev/null|*.lds.S|*bounds.c|*asm-offsets.c|*rq-offsets.c|*devicetable-offsets.c) PASS=1 ;;
  esac
done
case "$OUT" in
  ""|/dev/null|*.s|*.lds|*.tmp*|*vdso*|*realmode*|*.nvhe.o|*.pi.o|*arch/arm64/kvm/hyp/nvhe/*|*arch/arm64/kernel/pi/*|*arch/x86/boot/*|*arch/arm64/boot/*|*arch/arm/boot/*|*arch/riscv/boot/*|*drivers/firmware/efi/libstub/*|*.dtb*|*.dtbo*|*.dts*|*rust/*|scripts/*|./scripts/*|tools/*|./tools/*|*kernel/module/version.o) PASS=1 ;;
esac
if [ "$PASS" = 1 ] || [ "$IS_C" = 0 ]; then
  exec {shlex.quote(t_cc)} {t_pref_q} "$@"
fi
_OUT_DIR="${{OUT%/*}}"
[ "$_OUT_DIR" != "$OUT" ] && [ ! -d "$_OUT_DIR" ] && mkdir -p "$_OUT_DIR"
if [ "$IS_LTO" = 1 ] && [ -f {shlex.quote(stub_lto_o)} ]; then
  if [ "$IS_MOD" = 1 ]; then cp {shlex.quote(stub_lto_mod_o)} "$OUT"; else cp {shlex.quote(stub_lto_o)} "$OUT"; fi
elif [ "$IS_MOD" = 1 ]; then
  cp {shlex.quote(stub_mod_o)} "$OUT"
else
  cp {shlex.quote(stub_empty_o)} "$OUT"
fi
if [ -n "$DEP" ]; then
  _DEP_DIR="${{DEP%/*}}"
  [ "$_DEP_DIR" != "$DEP" ] && [ ! -d "$_DEP_DIR" ] && mkdir -p "$_DEP_DIR"
  printf '%s: %s\n' "$OUT" "$OUT" > "$DEP"
fi
"""
    _write_exec_script(os.path.join(shim_dir, "kbuild-cc"), bash_abs, cc_body)

    ld_body = f"""OUT=""
MAP=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then OUT="$a"; prev=""; continue; fi
  if [ "$prev" = "-Map" ]; then MAP="$a"; prev=""; continue; fi
  case "$a" in
    -o|-Map) prev="$a" ;;
    -Map=*) MAP="${{a#-Map=}}" ;;
    --Map=*) MAP="${{a#--Map=}}" ;;
  esac
done
case "$OUT" in
  vmlinux|vmlinux.unstripped|.tmp_vmlinux*)
    cp {shlex.quote(stub_vmlinux)} "$OUT"
    [ -n "$MAP" ] && : > "$MAP"
    exit 0
    ;;
esac
exec {shlex.quote(t_ld)} "$@"
"""
    _write_exec_script(os.path.join(shim_dir, "kbuild-ld"), bash_abs, ld_body)


def _setup_sealed_shim_dir(
    shim_dir: str,
    rf_root: str,
    host_tools: Dict[str, Any],
    cfg: Dict[str, Any],
    stubs_dir: str,
    use_stub_cc: bool,
) -> Dict[str, str]:
    """Populates a 100% sealed $SHIM_DIR for linux_kernel_sync mode."""
    os.makedirs(shim_dir, exist_ok=True)
    bash_abs = _resolve_rf(rf_root, host_tools["bash"])

    for nm in ("bash", "sh"):
        os.symlink(bash_abs, os.path.join(shim_dir, nm))
    os.symlink(os.path.abspath(sys.executable), os.path.join(shim_dir, "python3"))

    cu_abs = _resolve_rf(rf_root, host_tools["coreutils"])
    for app in host_tools["coreutils_applets"].split(","):
        if app:
            dst = os.path.join(shim_dir, app)
            if not os.path.lexists(dst):
                os.symlink(cu_abs, dst)

    tb_abs = _resolve_rf(rf_root, host_tools["toybox"])
    for app in host_tools["toybox_applets"].split(","):
        if app:
            dst = os.path.join(shim_dir, app)
            if not os.path.lexists(dst):
                os.symlink(tb_abs, dst)

    direct_tools = {
        "bc": host_tools["bc"],
        "awk": host_tools["gawk"],
        "gawk": host_tools["gawk"],
        "sed": host_tools["sed"],
        "patch": host_tools["patch"],
        "pkg-config": host_tools["pkgconf"],
        "gzip": host_tools["gzip"],
        "pigz": host_tools["pigz"],
        "bzip2": host_tools["bzip2"],
        "xz": host_tools["xz"],
        "lzma": host_tools["xz"],
        "lz4": host_tools["lz4"],
        "lz4c": host_tools["lz4"],
        "zstd": host_tools["zstd"],
        "cpio": host_tools["cpio"],
        "openssl": host_tools["openssl"],
        "make": host_tools["make"],
        "m4": host_tools["m4"],
        "flex": host_tools["flex"],
        "lex": host_tools["flex"],
        "bison": host_tools["bison"],
        "yacc": host_tools["bison"],
        "depmod": host_tools["depmod"],
    }
    resolved_tools: Dict[str, str] = {"BASH": bash_abs}
    for nm, rel in direct_tools.items():
        if not rel:
            continue
        ap = _resolve_rf(rf_root, rel)
        dst = os.path.join(shim_dir, nm)
        if os.path.lexists(dst):
            os.unlink(dst)
        os.symlink(ap, dst)
        resolved_tools[nm.upper().replace("-", "_")] = ap

    elf_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["libelf_libs"])
    dw_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["libdw_libs"])
    z_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["zlib_libs"])
    cr_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["crypto_libs"])
    elf_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["libelf_incs"])
    dw_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["libdw_incs"])
    z_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["zlib_incs"])
    cr_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["crypto_incs"])

    _write_exec_script(os.path.join(shim_dir, "kbuild-pkg-config"), bash_abs, _PORTABLE_PKG_CONFIG_BODY)
    pahole_abs = _resolve_rf(rf_root, host_tools["pahole"])
    resolved_tools["PAHOLE"] = pahole_abs
    pahole_body = f"""ARGS=()
for a in "$@"; do
  case "$a" in
    -j|-j[0-9]*) ARGS+=("-j1") ;;
    *) ARGS+=("$a") ;;
  esac
done
exec {shlex.quote(pahole_abs)} "${{ARGS[@]}}"
"""
    _write_exec_script(os.path.join(shim_dir, "pahole"), bash_abs, pahole_body)
    perl_abs = _resolve_rf(rf_root, host_tools["perl"])
    perl_root_abs = _resolve_rf(rf_root, host_tools["perl_root"])
    resolved_tools["PERL"] = perl_abs
    p5l = ":".join(os.path.join(perl_root_abs, d) for d in _PERL_STDLIB_SUBDIRS)
    _write_exec_script(
        os.path.join(shim_dir, "perl"),
        bash_abs,
        f'export PERL5LIB={shlex.quote(p5l)}\nexec {shlex.quote(perl_abs)} "$@"',
    )
    if host_tools.get("rustc"):
        rustc_abs = _resolve_rf(rf_root, host_tools["rustc"])
        bindgen_abs = _resolve_rf(rf_root, host_tools["bindgen"])
        rlib_src_abs = _resolve_rf(rf_root, host_tools["rust_lib_src"])
        libclang_abs = _resolve_rf(rf_root, host_tools["libclang"]) if host_tools.get("libclang") else ""
        resolved_tools["RUSTC"] = rustc_abs
        resolved_tools["BINDGEN"] = bindgen_abs
        resolved_tools["RUST_LIB_SRC"] = rlib_src_abs
        _write_exec_script(os.path.join(shim_dir, "kbuild-rustc"), bash_abs, f'exec {shlex.quote(rustc_abs)} "$@"')
        bg_prefix = f'export LIBCLANG_PATH={shlex.quote(os.path.dirname(libclang_abs))}\n' if libclang_abs else ""
        _write_exec_script(os.path.join(shim_dir, "kbuild-bindgen"), bash_abs, f'{bg_prefix}exec {shlex.quote(bindgen_abs)} "$@"')

    def reloc_flags(fls: List[str]) -> List[str]:
        out = []
        i = 0
        while i < len(fls):
            fl = fls[i]
            if fl in ("-isystem", "-I", "-L", "-B", "-resource-dir", "-internal-isystem", "-internal-externc-isystem") and i + 1 < len(fls):
                nxt = fls[i + 1]
                out.append(fl)
                out.append(_resolve_rf(rf_root, nxt) if not nxt.startswith(("/", "-")) else nxt)
                i += 2
                continue
            for pref in ("-isystem", "-I", "-L", "-B", "--sysroot=", "-resource-dir="):
                if fl.startswith(pref) and len(fl) > len(pref) and not fl[len(pref):].startswith("/"):
                    fl = pref + _resolve_rf(rf_root, fl[len(pref):])
                    break
            else:
                if fl.startswith(("external/", "bazel-out/", "../")):
                    fl = _resolve_rf(rf_root, fl)
            out.append(fl)
            i += 1
        return out

    exec_cc_abs = _resolve_rf(rf_root, host_tools["exec_cc"])
    exec_cf = reloc_flags(host_tools["exec_cflags"])
    exec_lf = reloc_flags(host_tools["exec_ldflags"])
    cf_q = " ".join(shlex.quote(x) for x in exec_cf)
    lf_q = " ".join(shlex.quote(x) for x in exec_lf)
    hostcc_body = f"""COMPILE_ONLY=0
NEW_ARGS=()
for a in "$@"; do
  case "$a" in
    -c|-E|-S) COMPILE_ONLY=1; NEW_ARGS+=("$a") ;;
    -lelf) NEW_ARGS+=({elf_libs} {z_libs}) ;;
    -ldw) NEW_ARGS+=({dw_libs} {elf_libs} {z_libs}) ;;
    -lz) NEW_ARGS+=({z_libs}) ;;
    -lcrypto) NEW_ARGS+=({cr_libs}) ;;
    *) NEW_ARGS+=("$a") ;;
  esac
done
if [ "$COMPILE_ONLY" = 1 ]; then
  exec {shlex.quote(exec_cc_abs)} {cf_q} "${{NEW_ARGS[@]}}" {elf_sys} {dw_sys} {z_sys} {cr_sys} -Wno-unknown-warning-option
else
  exec {shlex.quote(exec_cc_abs)} {cf_q} {lf_q} "${{NEW_ARGS[@]}}" {elf_sys} {dw_sys} {z_sys} {cr_sys} -Wno-unknown-warning-option {elf_libs} {z_libs} -lpthread -ldl
fi
"""
    _write_exec_script(os.path.join(shim_dir, "kbuild-hostcc"), bash_abs, hostcc_body)
    _write_exec_script(os.path.join(shim_dir, "kbuild-hostcxx"), bash_abs, hostcc_body)
    exec_ar_abs = _resolve_rf(rf_root, host_tools["exec_ar"])
    exec_ld_abs = _resolve_rf(rf_root, host_tools["exec_ld"])
    for hnm, hap in [("kbuild-hostar", exec_ar_abs), ("llvm-ar", exec_ar_abs), ("kbuild-hostld", exec_ld_abs), ("ld.lld", exec_ld_abs)]:
        if hap:
            _write_exec_script(os.path.join(shim_dir, hnm), bash_abs, f'exec {shlex.quote(hap)} "$@"')

    t_cc = _resolve_rf(rf_root, cfg["cc"])
    t_ld = _resolve_rf(rf_root, cfg["ld"])
    t_ar = _resolve_rf(rf_root, cfg["ar"])
    t_nm = _resolve_rf(rf_root, cfg["nm"])
    t_objcopy = _resolve_rf(rf_root, cfg["objcopy"])
    t_objdump = _resolve_rf(rf_root, cfg["objdump"])
    t_readelf = _resolve_rf(rf_root, cfg["readelf"])
    t_strip = _resolve_rf(rf_root, cfg["strip"])
    t_pref = reloc_flags(cfg["cc_prefix_flags"])

    stub_files = {
        "empty_c": _resolve_rf(rf_root, host_tools["stub_empty_c"]),
        "empty_mod_c": _resolve_rf(rf_root, host_tools["stub_empty_mod_c"]),
        "x86": _resolve_rf(rf_root, host_tools["stub_vmlinux_x86_64_s"]),
        "arm64": _resolve_rf(rf_root, host_tools["stub_vmlinux_arm64_s"]),
        "arm": _resolve_rf(rf_root, host_tools["stub_vmlinux_arm_s"]),
        "riscv": _resolve_rf(rf_root, host_tools["stub_vmlinux_riscv64_s"]),
    }
    cfg["_stub_cc_active"] = bool(use_stub_cc)
    _write_stub_cc_and_ld(
        shim_dir, bash_abs, stubs_dir, cfg, t_cc, t_ld, t_objcopy, t_pref, stub_files, pahole_abs, use_stub_cc
    )

    for nm, ap in [
        ("kbuild-ar", t_ar),
        ("kbuild-nm", t_nm),
        ("kbuild-objcopy", t_objcopy),
        ("kbuild-objdump", t_objdump),
        ("kbuild-readelf", t_readelf),
        ("kbuild-strip", t_strip),
    ]:
        if ap:
            _write_exec_script(os.path.join(shim_dir, nm), bash_abs, f'exec {shlex.quote(ap)} "$@"')

    resolved_tools.update({
        "CC": t_cc, "LD": t_ld, "AR": t_ar, "NM": t_nm,
        "OBJCOPY": t_objcopy, "OBJDUMP": t_objdump, "READELF": t_readelf,
        "STRIP": t_strip, "HOSTCC": exec_cc_abs,
    })
    return resolved_tools


def _find_gcc_tool(bin_dir: str, suffixes: List[str]) -> str:
    for suf in suffixes:
        cands = sorted(glob.glob(os.path.join(bin_dir, f"*{suf}")))
        for c in cands:
            bn = os.path.basename(c)
            if bn.endswith(suf) and not bn.startswith("x86_64-linux-x86_64"):
                return c
    raise RuntimeError(f"Could not find GCC tool matching {suffixes} in {bin_dir}")


def _setup_repo_mode_shim_dir(
    shim_dir: str,
    manifest: Dict[str, str],
    cfg: Dict[str, Any],
    stub_files: Dict[str, str],
    stubs_dir: str,
    use_stub_cc: bool,
) -> Dict[str, str]:
    """Populates a 100% sealed $SHIM_DIR from @rules_linux_trace_tools (zero host PATH, zero libelf/libdw/openssl)."""
    os.makedirs(shim_dir, exist_ok=True)
    os.makedirs(stubs_dir, exist_ok=True)
    bash_abs = manifest["bash"]
    tb_abs = manifest["toybox"]
    py_abs = os.path.abspath(sys.executable)

    for nm in ("bash", "sh"):
        os.symlink(bash_abs, os.path.join(shim_dir, nm))
    os.symlink(py_abs, os.path.join(shim_dir, "python3"))

    for app in _TOYBOX_ALL_APPLETS:
        dst = os.path.join(shim_dir, app)
        if not os.path.lexists(dst):
            os.symlink(tb_abs, dst)

    # Toybox aliases whose argv[0] isn't a direct Toybox applet name
    # Real GNU Awk 5.4.0 for both awk and gawk (handles GNU regex extensions like arch/x86 orc_hash.h)
    _write_exec_script(os.path.join(shim_dir, "egrep"), bash_abs, f'exec {shlex.quote(tb_abs)} grep -E "$@"')
    _write_exec_script(os.path.join(shim_dir, "fgrep"), bash_abs, f'exec {shlex.quote(tb_abs)} grep -F "$@"')
    _write_exec_script(os.path.join(shim_dir, "["), bash_abs, f'exec {shlex.quote(tb_abs)} test "$@"')
    gzip_py = (
        "import gzip, sys\n"
        "args = sys.argv[1:]\n"
        "decomp = ('-d' in args) or sys.argv[0].endswith(('gunzip', 'zcat'))\n"
        "to_stdout = ('-c' in args) or sys.argv[0].endswith('zcat')\n"
        "files = [a for a in args if not a.startswith('-')]\n"
        "fn = gzip.decompress if decomp else (lambda b: gzip.compress(b, compresslevel=1, mtime=0))\n"
        "if not files or to_stdout:\n"
        "  data = b''.join(open(p, 'rb').read() for p in files) if files else sys.stdin.buffer.read()\n"
        "  sys.stdout.buffer.write(fn(data))\n"
        "else:\n"
        "  for p in files:\n"
        "    out = p[:-3] if (decomp and p.endswith('.gz')) else (p + '.gz')\n"
        "    open(out, 'wb').write(fn(open(p, 'rb').read()))"
    )
    for gnm in ("gzip", "pigz", "gunzip", "zcat"):
        _write_exec_script(os.path.join(shim_dir, gnm), py_abs, gzip_py)

    # Pure-Python stdlib shims for sha256sum/sha1sum/bzip2/xz/lzma if any Kbuild script invokes them
    for algo in ("sha256", "sha1"):
        _write_exec_script(
            os.path.join(shim_dir, f"{algo}sum"),
            py_abs,
            f"import hashlib, sys\nfiles = [a for a in sys.argv[1:] if not a.startswith('-')]\n"
            f"if not files:\n  print(hashlib.{algo}(sys.stdin.buffer.read()).hexdigest() + '  -')\n"
            f"else:\n  for p in files:\n    print(hashlib.{algo}(open(p, 'rb').read()).hexdigest() + '  ' + p)",
        )
    # Minimal stub lz4/lz4c for CONFIG_KERNEL_LZ4=y tracing (real @lz4//programs:lz4 runs during bazel build)
    lz4_py = (
        "import struct, sys\n"
        "args = [a for a in sys.argv[1:] if not a.startswith('-') or a == '-']\n"
        "data = sys.stdin.buffer.read() if (not args or args[0] == '-') else open(args[0], 'rb').read()\n"
        "out = data[:4096] + struct.pack('<I', len(data))\n"
        "if len(args) >= 2 and args[1] != '-':\n"
        "  open(args[1], 'wb').write(out)\n"
        "else:\n"
        "  sys.stdout.buffer.write(out)"
    )
    for lnm in ("lz4", "lz4c"):
        _write_exec_script(os.path.join(shim_dir, lnm), py_abs, lz4_py)
    for cname, mod in (("bzip2", "bz2"), ("xz", "lzma"), ("lzma", "lzma")):
        _write_exec_script(
            os.path.join(shim_dir, cname),
            py_abs,
            f"import {mod}, sys\n"
            f"d = '-d' in sys.argv[1:]\n"
            f"files = [a for a in sys.argv[1:] if not a.startswith('-')]\n"
            f"fn = {mod}.decompress if d else {mod}.compress\n"
            f"if not files or '-c' in sys.argv[1:]:\n"
            f"  data = b''.join(open(p, 'rb').read() for p in files) if files else sys.stdin.buffer.read()\n"
            f"  sys.stdout.buffer.write(fn(data))\n"
            f"else:\n"
            f"  for p in files:\n    open(p + '.{cname}', 'wb').write(fn(open(p, 'rb').read()))",
        )

    direct = {
        "awk": manifest["gawk"],
        "gawk": manifest["gawk"],
        "make": manifest["make"],
        "bc": manifest["bc"],
        "m4": manifest["m4"],
        "flex": manifest["flex"],
        "lex": manifest["flex"],
        "bison": manifest["bison"],
        "yacc": manifest["bison"],
    }
    resolved_tools: Dict[str, str] = {"BASH": bash_abs, "AWK": manifest["gawk"]}
    for nm, ap in direct.items():
        dst = os.path.join(shim_dir, nm)
        if os.path.lexists(dst):
            os.unlink(dst)
        os.symlink(ap, dst)
        resolved_tools[nm.upper()] = ap

    p5l = ":".join(os.path.join(manifest["perl_root"], d) for d in _PERL_STDLIB_SUBDIRS)
    _write_exec_script(
        os.path.join(shim_dir, "perl"),
        bash_abs,
        f'export PERL5LIB={shlex.quote(p5l)}\nexec {shlex.quote(manifest["perl"])} "$@"',
    )
    resolved_tools["PERL"] = manifest["perl"]

    _write_exec_script(os.path.join(shim_dir, "kbuild-pkg-config"), bash_abs, _PORTABLE_PKG_CONFIG_BODY)
    _write_exec_script(os.path.join(shim_dir, "pkg-config"), bash_abs, _PORTABLE_PKG_CONFIG_BODY)

    # Portable pahole trace shim: reports v1.31 (matches BCR pahole@1.31 so Kconfig BTF flags are 100% identical!)
    # and injects a valid 24-byte .BTF section via llvm-objcopy when -J is invoked.
    btf_blob = os.path.join(stubs_dir, "min.btf")
    _write_minimal_btf_blob(btf_blob)
    pahole_body = f"""want_j=0; last=""
for a in "$@"; do
  case "$a" in
    --version) echo "v1.31"; exit 0 ;;
    -J) want_j=1 ;;
    -*) ;;
    *) last="$a" ;;
  esac
done
if [ "$want_j" = 1 ] && [ -n "$last" ] && [ -f "$last" ]; then
  {shlex.quote(manifest["llvm_objcopy"])} --add-section .BTF={shlex.quote(btf_blob)} "$last" 2>/dev/null || true
fi
exit 0
"""
    _write_exec_script(os.path.join(shim_dir, "pahole"), bash_abs, pahole_body)

    # Portable kbuild-hostcc / kbuild-hostcxx:
    # Compiles all pure-C/POSIX/ELF hostprogs FOR REAL against our static musl (Linux) / macos_sdk (macOS),
    # and stubs ONLY external-library hostprogs (objtool, resolve_btfids, gendwarfksyms, sign-file, extract-cert)
    # during trace! During `bazel build`, EVERY ONE of them compiles and runs for real in linux_host.
    empty_host_o = manifest["empty_host_o"]
    hostcc_bin = manifest["hostcc"]
    hostcc_body = f"""OUT=""
DEP=""
IS_C=0
prev=""
for a in "$@"; do
  case "$prev" in
    -o) OUT="$a"; prev=""; continue ;;
    -MF) DEP="$a"; prev=""; continue ;;
  esac
  case "$a" in
    -c) IS_C=1 ;;
    -o|-MF) prev="$a" ;;
    -Wp,-MMD,*|-Wp,-MD,*) DEP="${{a#*,*,}}" ;;
  esac
done
STUB=0
case "$OUT" in
  */fixdep|fixdep) STUB=0 ;;
  *tools/objtool/*|*tools/bpf/resolve_btfids/*|*scripts/gendwarfksyms/*|scripts/gendwarfksyms/*|scripts/sign-file|*/scripts/sign-file|certs/extract-cert|*/certs/extract-cert|*tools/build/feature/test-*) STUB=1 ;;
esac
if [ "$STUB" = 1 ]; then
  mkdir -p "$(dirname "$OUT")"
  if [ "$IS_C" = 1 ]; then
    cp {shlex.quote(empty_host_o)} "$OUT"
  else
    case "$OUT" in
      *extract-cert)
        printf '#!%s\\nlast=""\\nfor a in "$@"; do last="$a"; done\\n[ -n "$last" ] && : > "$last"\\nexit 0\\n' {shlex.quote(bash_abs)} > "$OUT"
        ;;
      *)
        printf '#!%s\\nexit 0\\n' {shlex.quote(bash_abs)} > "$OUT"
        ;;
    esac
    chmod +x "$OUT"
  fi
  if [ -n "$DEP" ]; then
    mkdir -p "$(dirname "$DEP")"
    echo "$OUT: $OUT" > "$DEP"
  fi
  exit 0
fi
exec {shlex.quote(hostcc_bin)} "$@"
"""
    _write_exec_script(os.path.join(shim_dir, "kbuild-hostcc"), bash_abs, hostcc_body)
    _write_exec_script(os.path.join(shim_dir, "kbuild-hostcxx"), bash_abs, hostcc_body)
    for hnm, hap in [
        ("kbuild-hostar", manifest["llvm_ar"]),
        ("llvm-ar", manifest["llvm_ar"]),
        ("kbuild-hostld", manifest["ld_lld"]),
        ("ld.lld", manifest["ld_lld"]),
    ]:
        _write_exec_script(os.path.join(shim_dir, hnm), bash_abs, f'exec {shlex.quote(hap)} "$@"')

    # Target compiler & binutils (Clang from @llvm minimal, or GCC from user's gcc_dir)
    if cfg["compiler"] == "clang":
        t_cc = manifest["clang"]
        t_ld = manifest["ld_lld"]
        t_ar = manifest["llvm_ar"]
        t_nm = manifest["llvm_nm"]
        t_objcopy = manifest["llvm_objcopy"]
        t_objdump = manifest["llvm_objdump"]
        t_readelf = manifest["llvm_readelf"]
        t_strip = manifest["llvm_strip"]
        triple = _ARCH_TO_TRIPLE.get(cfg["arch"], "x86_64-linux-gnu")
        t_pref = [f"--target={triple}", f"-resource-dir={manifest['resource_dir']}", "-fintegrated-as"]
    else:
        gcc_bin_dir = cfg["gcc_bin_dir"]
        t_cc = _find_gcc_tool(gcc_bin_dir, ["-linux-gcc", "-linux-gnu-gcc"])
        t_ld = _find_gcc_tool(gcc_bin_dir, ["-linux-ld.bfd", "-linux-ld"])
        t_ar = _find_gcc_tool(gcc_bin_dir, ["-linux-ar"])
        t_nm = _find_gcc_tool(gcc_bin_dir, ["-linux-nm"])
        t_objcopy = _find_gcc_tool(gcc_bin_dir, ["-linux-objcopy"])
        t_objdump = _find_gcc_tool(gcc_bin_dir, ["-linux-objdump"])
        t_readelf = _find_gcc_tool(gcc_bin_dir, ["-linux-readelf"])
        t_strip = _find_gcc_tool(gcc_bin_dir, ["-linux-strip"])
        t_pref = [f"-B{gcc_bin_dir}"]

    cfg["_stub_cc_active"] = bool(use_stub_cc)
    _write_stub_cc_and_ld(
        shim_dir, bash_abs, stubs_dir, cfg, t_cc, t_ld, t_objcopy, t_pref, stub_files, None, use_stub_cc
    )

    for nm, ap in [
        ("kbuild-ar", t_ar),
        ("kbuild-nm", t_nm),
        ("kbuild-objcopy", t_objcopy),
        ("kbuild-objdump", t_objdump),
        ("kbuild-readelf", t_readelf),
        ("kbuild-strip", t_strip),
    ]:
        _write_exec_script(os.path.join(shim_dir, nm), bash_abs, f'exec {shlex.quote(ap)} "$@"')

    resolved_tools.update({
        "CC": t_cc, "LD": t_ld, "AR": t_ar, "NM": t_nm,
        "OBJCOPY": t_objcopy, "OBJDUMP": t_objdump, "READELF": t_readelf,
        "STRIP": t_strip, "HOSTCC": hostcc_bin,
    })
    return resolved_tools


def _compile_kconfig_conf(srctree: str, manifest: Dict[str, str], work_dir: str) -> str:
    """Compiles scripts/kconfig/conf from the target kernel's own sources (~0.5s)."""
    t0 = time.monotonic()
    kc_dir = os.path.join(work_dir, "kconfig_build")
    os.makedirs(kc_dir, exist_ok=True)
    env = {
        "HOME": work_dir,
        "TMPDIR": work_dir,
        "LC_ALL": "C",
        "LANG": "C",
        "M4": manifest["m4"],
        "BISON_PKGDATADIR": manifest["bison_pkgdatadir"],
    }
    lexer_c = os.path.join(kc_dir, "lexer.lex.c")
    parser_c = os.path.join(kc_dir, "parser.tab.c")
    parser_h = os.path.join(kc_dir, "parser.tab.h")
    subprocess.run(
        [manifest["flex"], f"-o{lexer_c}", "-L", os.path.join(srctree, "scripts/kconfig/lexer.l")],
        env=env,
        check=True,
    )
    subprocess.run(
        [manifest["bison"], "-o", parser_c, f"--defines={parser_h}", "-t", "-l", os.path.join(srctree, "scripts/kconfig/parser.y")],
        env=env,
        check=True,
    )
    conf_bin = os.path.join(kc_dir, "conf")
    kc_srcs = [
        os.path.join(srctree, "scripts/kconfig", f)
        for f in ("conf.c", "confdata.c", "expr.c", "menu.c", "preprocess.c", "symbol.c", "util.c")
    ] + [lexer_c, parser_c]
    subprocess.run(
        [
            manifest["hostcc"],
            "-O2",
            f"-I{os.path.join(srctree, 'scripts/include')}",
            f"-I{os.path.join(srctree, 'scripts/kconfig')}",
            f"-I{kc_dir}",
        ] + kc_srcs + ["-o", conf_bin],
        env=env,
        check=True,
    )
    print(f"[rules_linux trace] compiled scripts/kconfig/conf in {time.monotonic() - t0:.2f}s", flush=True)
    return conf_bin


def _run_kconfig_and_make(
    cname: str,
    cfg: Dict[str, Any],
    srctree: str,
    kconfig_conf: str,
    frag_paths: List[str],
    base_config_file_path: str,
    shim_dir: str,
    objtree: str,
    work: str,
    tool_paths: Dict[str, str],
    bison_pkgdatadir: str,
    has_rustc: bool,
    apfs_canon_to_renamed: Optional[Dict[str, str]],
) -> Dict[str, Any]:
    t0 = time.monotonic()
    trace_path = os.path.join(work, "trace.jsonl")
    os.makedirs(os.path.join(objtree, "include/config"), exist_ok=True)
    os.makedirs(os.path.join(objtree, "include/generated"), exist_ok=True)

    env = {
        "PATH": shim_dir,
        "SHELL": os.path.join(shim_dir, "bash"),
        "CONFIG_SHELL": os.path.join(shim_dir, "bash"),
        "HOME": work,
        "TMPDIR": work,
        "LC_ALL": "C",
        "LANG": "C",
        "TZ": "UTC",
        "SOURCE_DATE_EPOCH": "0",
        "ZERO_AR_DATE": "1",
        "KBUILD_BUILD_TIMESTAMP": "Thu Jan  1 00:00:00 UTC 1970",
        "KBUILD_BUILD_USER": "bazel",
        "KBUILD_BUILD_HOST": "bazel",
        "KBUILD_BUILD_VERSION": "1",
        "LOCALVERSION": "",
        "ARCH": cfg["arch"],
        "SRCARCH": cfg["srcarch"],
        "KERNELVERSION": cfg["kernel_version"],
        "srctree": srctree,
        "CC": "kbuild-cc",
        "LD": "kbuild-ld",
        "AS": "kbuild-cc",
        "AR": "kbuild-ar",
        "NM": "kbuild-nm",
        "OBJCOPY": "kbuild-objcopy",
        "OBJDUMP": "kbuild-objdump",
        "READELF": "kbuild-readelf",
        "STRIP": "kbuild-strip",
        "HOSTCC": "kbuild-hostcc",
        "HOSTCXX": "kbuild-hostcxx",
        "HOSTAR": "kbuild-hostar",
        "HOSTLD": "kbuild-hostld",
        "HOSTPKG_CONFIG": "kbuild-pkg-config",
        "M4": os.path.join(shim_dir, "m4"),
        "BISON_PKGDATADIR": bison_pkgdatadir,
        "RUSTC": "kbuild-rustc" if has_rustc else "false",
        "BINDGEN": "kbuild-bindgen" if has_rustc else "false",
        "RUST_LIB_SRC": tool_paths.get("RUST_LIB_SRC", ""),
        "PAHOLE": "pahole",
        "KCONFIG_CONFIG": ".config",
        "KCONFIG_AUTOCONFIG": "include/config/auto.conf",
        "KCONFIG_AUTOHEADER": "include/generated/autoconf.h",
        "KCONFIG_RUSTCCFG": "include/generated/rustc_cfg",
        "KCONFIG_TRISTATE": "include/config/tristate.conf",
    }
    if cfg["compiler"] == "clang":
        env["LLVM"] = "1"
        env["CLANG_FLAGS"] = "-fintegrated-as"
    else:
        env["CLANG_FLAGS"] = ""

    # Step 1: Run native scripts/kconfig/conf
    t_kc = time.monotonic()
    base_cfg = cfg["base_config"]
    if base_cfg in ("allnoconfig", "tinyconfig", "allyesconfig", "allmodconfig", "alldefconfig"):
        conf_flag = "--allnoconfig" if base_cfg == "tinyconfig" else ("--" + base_cfg)
        seed = os.path.join(objtree, ".seed.config")
        with open(seed, "wb") as outf:
            if base_cfg == "tinyconfig":
                with open(os.path.join(srctree, "kernel/configs/tiny.config"), "rb") as tf:
                    outf.write(tf.read())
            for fp in frag_paths:
                with open(fp, "rb") as ff:
                    outf.write(_normalize_kconfig_fragment(ff.read()))
                    outf.write(b"\n")
        env_kc = dict(env, KCONFIG_ALLCONFIG=seed)
        subprocess.run([kconfig_conf, conf_flag, os.path.join(srctree, "Kconfig")], cwd=objtree, env=env_kc, check=True)
    elif base_cfg == "defconfig" or base_cfg.endswith("_defconfig"):
        if base_cfg == "defconfig":
            if cfg["srcarch"] == "x86":
                dname = "x86_64_defconfig"
            elif cfg["srcarch"] == "arm":
                dname = "multi_v7_defconfig"
            else:
                dname = "defconfig"
        else:
            dname = base_cfg
        defc = os.path.join(srctree, f"arch/{cfg['srcarch']}/configs/{dname}")
        subprocess.run([kconfig_conf, f"--defconfig={defc}", os.path.join(srctree, "Kconfig")], cwd=objtree, env=env, check=True)
        with open(os.path.join(objtree, ".config"), "ab") as cf:
            for fp in frag_paths:
                with open(fp, "rb") as ff:
                    cf.write(_normalize_kconfig_fragment(ff.read()))
                    cf.write(b"\n")
        subprocess.run([kconfig_conf, "--olddefconfig", os.path.join(srctree, "Kconfig")], cwd=objtree, env=env, check=True)
    else:
        if not base_config_file_path:
            raise RuntimeError(f"Config '{cname}' has base_config='{base_cfg}' without base_config_file")
        shutil.copy2(base_config_file_path, os.path.join(objtree, ".config"))
        with open(os.path.join(objtree, ".config"), "ab") as cf:
            for fp in frag_paths:
                with open(fp, "rb") as ff:
                    cf.write(_normalize_kconfig_fragment(ff.read()))
                    cf.write(b"\n")
        subprocess.run([kconfig_conf, "--olddefconfig", os.path.join(srctree, "Kconfig")], cwd=objtree, env=env, check=True)

    subprocess.run([kconfig_conf, "--syncconfig", os.path.join(srctree, "Kconfig")], cwd=objtree, env=env, input=b"\n" * 64, check=True)
    config_sha = _canonical_autoconf_sha256(os.path.join(objtree, "include/config/auto.conf"))
    kc_secs = time.monotonic() - t_kc

    # Step 2: Run instrumented GNU Make 4.4.1 with GNUMAKE_GRAPH_LOG
    t_mk = time.monotonic()
    make_bin = os.path.join(shim_dir, "make")
    env_mk = dict(env, GNUMAKE_GRAPH_LOG=trace_path)
    if cfg.get("_stub_cc_active"):
        env_mk["KBUILD_MODPOST_WARN"] = "1"
    jobs = str(os.cpu_count() or 4)
    make_cmd = [
        make_bin,
        f"-j{jobs}",
        "-C", srctree,
        f"O={objtree}",
        f"ARCH={cfg['arch']}",
        f"SHELL={os.path.join(shim_dir, 'bash')}",
        f"CONFIG_SHELL={os.path.join(shim_dir, 'bash')}",
        "CC=kbuild-cc",
        "LD=kbuild-ld",
        "AS=kbuild-cc",
        "AR=kbuild-ar",
        "NM=kbuild-nm",
        "OBJCOPY=kbuild-objcopy",
        "OBJDUMP=kbuild-objdump",
        "READELF=kbuild-readelf",
        "STRIP=kbuild-strip",
        "HOSTCC=kbuild-hostcc",
        "HOSTCXX=kbuild-hostcxx",
        "HOSTAR=kbuild-hostar",
        "HOSTLD=kbuild-hostld",
        "HOSTPKG_CONFIG=kbuild-pkg-config",
        "LEX=flex",
        "YACC=bison",
        "AWK=gawk",
        "BC=bc",
        "PAHOLE=pahole",
    ] + (["RUSTC=kbuild-rustc", "BINDGEN=kbuild-bindgen", f"RUST_LIB_SRC={tool_paths.get('RUST_LIB_SRC', '')}"] if has_rustc else []) + [
        "V=0",
    ]
    if cfg["compiler"] == "clang":
        make_cmd.append("LLVM=1")
    make_cmd.extend(cfg["targets"])
    subprocess.run(make_cmd, cwd=objtree, env=env_mk, check=True)
    mk_secs = time.monotonic() - t_mk

    # Step 3: Normalize IR + scan includes
    t_ir = time.monotonic()
    boot_img = "vmlinux"
    for t in cfg["targets"]:
        if t == "bzImage":
            boot_img = "arch/x86/boot/bzImage"
        elif t in ("Image", "Image.gz", "zImage", "vmlinuz.efi"):
            boot_img = f"arch/{cfg['srcarch']}/boot/{t}"

    meta = {
        "name": cname,
        "arch": cfg["arch"],
        "srcarch": cfg["srcarch"],
        "kernel_version": cfg["kernel_version"],
        "compiler": cfg["compiler"],
        "variant": cfg["variant"],
        "base_config": cfg["base_config"],
        "base_config_file": cfg.get("base_config_file_label", ""),
        "fragments": cfg["fragment_labels"],
        "config_sha256": config_sha,
        "stub_cc_active": bool(cfg.get("_stub_cc_active")),
        "boot_image_rel": boot_img,
    }
    root_tgts = [
        boot_img if t in ("bzImage", "Image", "Image.gz", "zImage", "vmlinuz.efi") else t
        for t in cfg["targets"]
        if t not in ("modules", "dtbs")
    ]
    ir = normalize_trace(
        trace_path=trace_path,
        srctree=srctree,
        objtree=objtree,
        shim_dir=shim_dir,
        tool_paths=tool_paths,
        config_meta=meta,
        root_targets=root_tgts,
        apfs_canon_to_renamed=apfs_canon_to_renamed,
    )
    ir_secs = time.monotonic() - t_ir
    n_cc = sum(1 for nd in ir["nodes"].values() if nd["kind"] == "cc_object")
    n_ar = sum(1 for nd in ir["nodes"].values() if nd["kind"] == "archive")
    n_gen = sum(1 for nd in ir["nodes"].values() if nd["kind"] == "gen_action")
    print(
        f"[rules_linux trace] {cname}: kconfig={kc_secs:.2f}s make={mk_secs:.2f}s ir+scan={ir_secs:.2f}s "
        f"total={time.monotonic()-t0:.2f}s | targets: cc={n_cc} ar={n_ar} gen={n_gen} | sha={config_sha[:12]}",
        flush=True,
    )
    return ir


def run_single_config(
    cname: str,
    cfg: Dict[str, Any],
    host_tools: Dict[str, Any],
    rf_root: str,
    ws_root: str,
    use_stub_cc: bool,
) -> Dict[str, Any]:
    srctree = os.path.dirname(os.path.realpath(_resolve_rf(rf_root, cfg["srctree_anchor"])))
    kconfig_conf = _resolve_rf(rf_root, cfg["kconfig_conf"])
    with tempfile.TemporaryDirectory(prefix=f"rl_sync_{cname}_") as work:
        shim_dir = os.path.join(work, "shim")
        objtree = os.path.join(work, "obj")
        stubs_dir = os.path.join(work, "stubs")
        os.makedirs(objtree, exist_ok=True)
        tool_paths = _setup_sealed_shim_dir(shim_dir, rf_root, host_tools, cfg, stubs_dir, use_stub_cc)
        bison_data = os.path.join(os.path.dirname(os.path.dirname(tool_paths["BISON"])), "data")
        frag_paths = [_resolve_rf(rf_root, f) for f in cfg["fragment_runfiles"]]
        bcf_path = _resolve_rf(rf_root, cfg.get("base_config_file_runfile", ""))
        return _run_kconfig_and_make(
            cname, cfg, srctree, kconfig_conf, frag_paths, bcf_path,
            shim_dir, objtree, work, tool_paths, bison_data, bool(host_tools.get("rustc")), None,
        )


def run_repo_mode(spec: Dict[str, Any], out_dir: str, use_stub_cc: bool, split_kconfig: bool) -> int:
    with open(spec["trace_tools_manifest"], "r", encoding="utf-8") as mf:
        manifest = json.load(mf)

    srctree = os.path.realpath(spec["srctree"])
    stub_files = spec["stubs"]
    apfs_map = spec.get("apfs_canon_to_renamed") or None
    configs = spec["configs"]

    with tempfile.TemporaryDirectory(prefix=f"rl_repo_{spec['repo_name']}_") as top_tmp:
        kconfig_conf = _compile_kconfig_conf(srctree, manifest, top_tmp)
        irs: Dict[str, Dict[str, Any]] = {}
        for cname in sorted(configs.keys()):
            cfg = configs[cname]
            work = os.path.join(top_tmp, f"cfg_{cname}")
            shim_dir = os.path.join(work, "shim")
            objtree = os.path.join(work, "obj")
            stubs_dir = os.path.join(work, "stubs")
            os.makedirs(objtree, exist_ok=True)
            tool_paths = _setup_repo_mode_shim_dir(shim_dir, manifest, cfg, stub_files, stubs_dir, use_stub_cc)
            irs[cname] = _run_kconfig_and_make(
                cname=cname,
                cfg=cfg,
                srctree=srctree,
                kconfig_conf=kconfig_conf,
                frag_paths=list(cfg["fragment_paths"]),
                base_config_file_path=cfg.get("base_config_file_path", ""),
                shim_dir=shim_dir,
                objtree=objtree,
                work=work,
                tool_paths=tool_paths,
                bison_pkgdatadir=manifest["bison_pkgdatadir"],
                has_rustc=False,
                apfs_canon_to_renamed=apfs_map,
            )

    t_em = time.monotonic()
    pkg_files = emit_split_packages(
        irs=irs,
        source_repo=spec["source_repo"],
        sync_label=spec["repo_name"],
        split_kconfig=split_kconfig,
        repo_mode=True,
    )
    cc_txt = build_compile_commands_manifest_json(irs)
    os.makedirs(out_dir, exist_ok=True)
    total_kb = 0
    max_b_kb = 0
    n_pkgs = 0
    for rel_p, content in sorted(pkg_files.items()):
        abs_p = os.path.join(out_dir, rel_p)
        os.makedirs(os.path.dirname(abs_p), exist_ok=True)
        with open(abs_p, "w", encoding="utf-8") as f:
            f.write(content)
        kb = len(content) // 1024
        total_kb += kb
        if rel_p.endswith("BUILD.bazel"):
            n_pkgs += 1
            if kb > max_b_kb:
                max_b_kb = kb
    with open(os.path.join(out_dir, "compile_commands_manifest.json"), "w", encoding="utf-8") as f:
        f.write(cc_txt)
    print(
        f"[rules_linux repo] emitted @{spec['repo_name']} ({n_pkgs} Bazel packages, "
        f"max BUILD={max_b_kb} KiB, total={total_kb} KiB) in {time.monotonic()-t_em:.2f}s",
        flush=True,
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="rules_linux static graph exporter")
    ap.add_argument("--config", required=True, help="Path to sync_config.json or repo_spec.json")
    ap.add_argument("--repo-mode", action="store_true", help="Run in reproducible Bzlmod repository_rule mode")
    ap.add_argument("--out-dir", default="", help="Output directory for --repo-mode")
    ap.add_argument("--no-stub", action="store_true", help="Disable fast stub-CC mode (compile real objects during trace)")
    ap.add_argument("--no-split-kconfig", action="store_true", help="Disable fixdep-style per-symbol autoconf.h splitting")
    ap.add_argument("--check", action="store_true", help="Verify generated BUILD.bazel/graph_data.bzl are up to date without writing")
    ap.add_argument("--only", action="append", default=[], help="Export only named config(s)")
    args = ap.parse_args()

    with open(args.config, "r", encoding="utf-8") as f:
        spec = json.load(f)

    use_stub_cc = spec.get("stub_cc", True) and (not args.no_stub)
    split_kconfig = spec.get("split_kconfig", True) and (not args.no_split_kconfig)

    if args.repo_mode:
        if not args.out_dir:
            print("ERROR: --out-dir is required with --repo-mode", file=sys.stderr)
            return 2
        return run_repo_mode(spec, args.out_dir, use_stub_cc, split_kconfig)

    rf_root = os.environ.get("RL_RUNFILES_ROOT", "")
    ws_root = os.environ.get("BUILD_WORKSPACE_DIRECTORY", os.getcwd())
    host_tools = spec["host_tools"]
    configs = spec["configs"]
    selected = args.only if args.only else sorted(configs.keys())

    irs: Dict[str, Dict[str, Any]] = {}
    for cname in selected:
        if cname not in configs:
            print(f"ERROR: unknown config '{cname}'. Available: {sorted(configs.keys())}", file=sys.stderr)
            return 2
        irs[cname] = run_single_config(cname, configs[cname], host_tools, rf_root, ws_root, use_stub_cc)

    t_em = time.monotonic()
    build_txt, gd_txt = emit_unified_package(
        irs=irs,
        source_repo=spec["source_repo"],
        sync_label=spec["sync_label"],
        split_kconfig=split_kconfig,
    )
    out_dir = os.path.join(ws_root, spec["out_package"])
    build_path = os.path.join(out_dir, "BUILD.bazel")
    gd_path = os.path.join(out_dir, "graph_data.bzl")
    cc_path = os.path.join(out_dir, "compile_commands_manifest.json")
    cc_txt = build_compile_commands_manifest_json(irs)

    if args.check:
        ok = True
        for p, want in ((build_path, build_txt), (gd_path, gd_txt), (cc_path, cc_txt)):
            cur = open(p, "r", encoding="utf-8").read() if os.path.exists(p) else ""
            if cur != want:
                print(f"DRIFT DETECTED: {p} is out of date!", file=sys.stderr)
                ok = False
        return 0 if ok else 1

    os.makedirs(out_dir, exist_ok=True)
    with open(build_path, "w", encoding="utf-8") as f:
        f.write(build_txt)
    with open(gd_path, "w", encoding="utf-8") as f:
        f.write(gd_txt)
    with open(cc_path, "w", encoding="utf-8") as f:
        f.write(cc_txt)
    print(
        f"[rules_linux sync] emitted {spec['out_package']}/{{BUILD.bazel ({len(build_txt)//1024} KiB), "
        f"graph_data.bzl ({len(gd_txt)//1024} KiB)}} in {time.monotonic()-t_em:.2f}s",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
