"""Hermetic Kbuild graph exporter driven by source-built instrumented GNU Make 4.4.1.

Executed directly by sync_launcher.c via Bazel's hermetic rules_python interpreter
(zero /bin/sh, zero ambient PATH).
"""

import argparse
import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from emit_bazel import build_compile_commands_manifest_json, emit_unified_package
from normalize_ir import normalize_trace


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
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"#!{bash_bin}\n{body}\n")
    os.chmod(path, 0o755)


def _setup_sealed_shim_dir(
    shim_dir: str,
    rf_root: str,
    host_tools: Dict[str, Any],
    cfg: Dict[str, Any],
    stubs_dir: str,
    use_stub_cc: bool,
) -> Dict[str, str]:
    """Populates a 100% sealed $SHIM_DIR using only declared BCR/source-built binaries."""
    os.makedirs(shim_dir, exist_ok=True)
    bash_abs = _resolve_rf(rf_root, host_tools["bash"])

    # Always link bash & sh -> hermetic GNU Bash 5.3, and python3 -> hermetic rules_python
    for nm in ("bash", "sh"):
        os.symlink(bash_abs, os.path.join(shim_dir, nm))
    os.symlink(os.path.abspath(sys.executable), os.path.join(shim_dir, "python3"))

    # Coreutils multicall
    cu_abs = _resolve_rf(rf_root, host_tools["coreutils"])
    for app in host_tools["coreutils_applets"].split(","):
        if app:
            dst = os.path.join(shim_dir, app)
            if not os.path.lexists(dst):
                os.symlink(cu_abs, dst)

    # Toybox multicall
    tb_abs = _resolve_rf(rf_root, host_tools["toybox"])
    for app in host_tools["toybox_applets"].split(","):
        if app:
            dst = os.path.join(shim_dir, app)
            if not os.path.lexists(dst):
                os.symlink(tb_abs, dst)

    # Individual BCR/source-built tools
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
        "zstd": host_tools["zstd"],
        "cpio": host_tools["cpio"],
        "openssl": host_tools["openssl"],
        "make": host_tools["make"],
        "m4": host_tools["m4"],
        "flex": host_tools["flex"],
        "lex": host_tools["flex"],
        "bison": host_tools["bison"],
        "yacc": host_tools["bison"],
        # pahole wrapped below with deterministic -j1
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

    # Build hermetic kbuild-pkg-config serving BCR libelf / libdw / zlib / libcrypto
    elf_incs = " ".join("-I" + _resolve_rf(rf_root, d) for d in host_tools["libelf_incs"])
    elf_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["libelf_libs"])
    dw_incs = " ".join("-I" + _resolve_rf(rf_root, d) for d in host_tools["libdw_incs"])
    dw_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["libdw_libs"])
    z_incs = " ".join("-I" + _resolve_rf(rf_root, d) for d in host_tools["zlib_incs"])
    z_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["zlib_libs"])
    cr_incs = " ".join("-I" + _resolve_rf(rf_root, d) for d in host_tools["crypto_incs"])
    cr_libs = " ".join(_resolve_rf(rf_root, l) for l in host_tools["crypto_libs"])
    elf_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["libelf_incs"])
    dw_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["libdw_incs"])
    z_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["zlib_incs"])
    cr_sys = " ".join("-isystem" + _resolve_rf(rf_root, d) for d in host_tools["crypto_incs"])

    pkg_body = f"""want_cflags=0; want_libs=0; want_exists=0; want_modver=0; pkgs=""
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
      [ "$want_modver" = 1 ] && {{ echo "0.195"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {elf_incs} {z_incs}"
      [ "$want_libs" = 1 ] && out="$out {elf_libs} {z_libs} -lpthread"
      ;;
    libdw)
      [ "$want_modver" = 1 ] && {{ echo "0.195"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {dw_incs} {elf_incs} {z_incs}"
      [ "$want_libs" = 1 ] && out="$out {dw_libs} {elf_libs} {z_libs} -lpthread"
      ;;
    zlib)
      [ "$want_modver" = 1 ] && {{ echo "1.4"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {z_incs}"
      [ "$want_libs" = 1 ] && out="$out {z_libs}"
      ;;
    libcrypto|openssl)
      [ "$want_modver" = 1 ] && {{ echo "4.1.1"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {cr_incs}"
      [ "$want_libs" = 1 ] && out="$out {cr_libs}"
      ;;
    *) [ "$want_exists" = 1 ] && exit 1 ;;
  esac
done
[ "$want_exists" = 1 ] && exit 0
echo "$out"
"""
    _write_exec_script(os.path.join(shim_dir, "kbuild-pkg-config"), bash_abs, pkg_body)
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
    p5l_dirs = [
        "lib", "dist/PathTools", "dist/PathTools/lib", "dist/Exporter/lib",
        "dist/constant/lib", "dist/Carp/lib", "cpan/Getopt-Long/lib",
        "cpan/File-Path/lib", "cpan/Text-Tabs/lib", "ext/File-Find/lib",
    ]
    p5l = ":".join(os.path.join(perl_root_abs, d) for d in p5l_dirs)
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

    # Relocate exec HOSTCC / HOSTCXX flags to absolute runfiles paths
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

    # Target CC, LD, AR, NM, OBJCOPY, OBJDUMP, READELF, STRIP
    t_cc = _resolve_rf(rf_root, cfg["cc"])
    t_ld = _resolve_rf(rf_root, cfg["ld"])
    t_ar = _resolve_rf(rf_root, cfg["ar"])
    t_nm = _resolve_rf(rf_root, cfg["nm"])
    t_objcopy = _resolve_rf(rf_root, cfg["objcopy"])
    t_objdump = _resolve_rf(rf_root, cfg["objdump"])
    t_readelf = _resolve_rf(rf_root, cfg["readelf"])
    t_strip = _resolve_rf(rf_root, cfg["strip"])
    t_pref = reloc_flags(cfg["cc_prefix_flags"])
    t_pref_q = " ".join(shlex.quote(x) for x in t_pref)

    # Pre-compile authentic tiny ELF stubs when stub-CC is enabled!
    stub_empty_o = os.path.join(stubs_dir, "empty.o")
    stub_mod_o = os.path.join(stubs_dir, "empty_mod.o")
    stub_lto_o = os.path.join(stubs_dir, "empty_lto.o")
    stub_lto_mod_o = os.path.join(stubs_dir, "empty_lto_mod.o")
    stub_vmlinux = os.path.join(stubs_dir, "empty_vmlinux")
    if use_stub_cc:
        os.makedirs(stubs_dir, exist_ok=True)
        empty_c = _resolve_rf(rf_root, host_tools["stub_empty_c"])
        empty_mod_c = _resolve_rf(rf_root, host_tools["stub_empty_mod_c"])
        stub_key_map = {
            "x86": "stub_vmlinux_x86_64_s",
            "arm64": "stub_vmlinux_arm64_s",
            "arm": "stub_vmlinux_arm_s",
            "riscv": "stub_vmlinux_riscv64_s",
        }
        empty_vm_s = _resolve_rf(rf_root, host_tools[stub_key_map.get(cfg["srcarch"], "stub_vmlinux_x86_64_s")])
        stub_env = {"PATH": shim_dir, "HOME": stubs_dir}
        arch_stub_flags = ["-mabi=lp64", "-march=rv64imac"] if cfg["srcarch"] == "riscv" else []
        subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-g", "-O2", "-fno-asynchronous-unwind-tables", "-fomit-frame-pointer", "-c", empty_c, "-o", stub_empty_o], env=stub_env, check=True)
        subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-g", "-O2", "-fno-asynchronous-unwind-tables", "-fomit-frame-pointer", "-c", empty_mod_c, "-o", stub_mod_o], env=stub_env, check=True)
        if cfg.get("is_clang"):
            subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-flto=thin", "-O2", "-c", empty_c, "-o", stub_lto_o], env=stub_env, check=True)
            subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-flto=thin", "-O2", "-c", empty_mod_c, "-o", stub_lto_mod_o], env=stub_env, check=True)
        vm_o = os.path.join(stubs_dir, "empty_vmlinux.o")
        subprocess.run([t_cc] + t_pref + arch_stub_flags + ["-g", "-c", empty_vm_s, "-o", vm_o], env=stub_env, check=True)
        subprocess.run([t_ld, "-o", stub_vmlinux, vm_o, stub_empty_o], env=stub_env, check=True)
        # Embed a valid minimal .BTF section in stub_vmlinux so BTF [M] --btf_base vmlinux works during stub-CC sync!
        subprocess.run([pahole_abs, "-J", "-j1", stub_vmlinux], env=dict(stub_env, LLVM_OBJCOPY=t_objcopy), check=True)

        # Fast stub-CC: runs REAL compiler for probes, .s offsets, .lds, vdso/realmode/boot, hostprogs;
        # stubs normal kernel .o compiles (4x-40x speedup, 100% identical Kbuild DAG!)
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
  ""|/dev/null|*.s|*.lds|*.tmp*|*vdso*|*realmode*|*.nvhe.o|*.pi.o|*arch/arm64/kvm/hyp/nvhe/*|*arch/arm64/kernel/pi/*|*arch/x86/boot/*|*arch/arm64/boot/*|*arch/arm/boot/*|*arch/riscv/boot/*|*.dtb*|*.dtbo*|*.dts*|*rust/*|*scripts/*|*tools/*|*kernel/module/version.o|*.mod.o) PASS=1 ;;
esac
if [ "$PASS" = 1 ] || [ "$IS_C" = 0 ]; then
  exec {shlex.quote(t_cc)} {t_pref_q} "$@"
fi
mkdir -p "$(dirname "$OUT")"
if [ "$IS_LTO" = 1 ] && [ -f {shlex.quote(stub_lto_o)} ]; then
  if [ "$IS_MOD" = 1 ]; then cp {shlex.quote(stub_lto_mod_o)} "$OUT"; else cp {shlex.quote(stub_lto_o)} "$OUT"; fi
elif [ "$IS_MOD" = 1 ]; then
  cp {shlex.quote(stub_mod_o)} "$OUT"
else
  cp {shlex.quote(stub_empty_o)} "$OUT"
fi
if [ -n "$DEP" ]; then
  mkdir -p "$(dirname "$DEP")"
  echo "$OUT: $OUT" > "$DEP"
fi
"""
        _write_exec_script(os.path.join(shim_dir, "kbuild-cc"), bash_abs, cc_body)

        # Stub-LD: stubs final vmlinux / vmlinux.unstripped link (copies authentic stub ELF!)
        ld_body = f"""OUT=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then OUT="$a"; prev=""; continue; fi
  [ "$a" = "-o" ] && prev="-o"
done
case "$OUT" in
  vmlinux|vmlinux.unstripped|.tmp_vmlinux*)
    cp {shlex.quote(stub_vmlinux)} "$OUT"
    exit 0
    ;;
esac
exec {shlex.quote(t_ld)} "$@"
"""
        _write_exec_script(os.path.join(shim_dir, "kbuild-ld"), bash_abs, ld_body)
    else:
        _write_exec_script(
            os.path.join(shim_dir, "kbuild-cc"),
            bash_abs,
            f'exec {shlex.quote(t_cc)} {t_pref_q} "$@"',
        )
        _write_exec_script(os.path.join(shim_dir, "kbuild-ld"), bash_abs, f'exec {shlex.quote(t_ld)} "$@"')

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
        "CC": t_cc,
        "LD": t_ld,
        "AR": t_ar,
        "NM": t_nm,
        "OBJCOPY": t_objcopy,
        "OBJDUMP": t_objdump,
        "READELF": t_readelf,
        "STRIP": t_strip,
        "HOSTCC": exec_cc_abs,
    })
    return resolved_tools


def run_single_config(
    cname: str,
    cfg: Dict[str, Any],
    host_tools: Dict[str, Any],
    rf_root: str,
    ws_root: str,
    use_stub_cc: bool,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    srctree = os.path.dirname(os.path.realpath(_resolve_rf(rf_root, cfg["srctree_anchor"])))
    kconfig_conf = _resolve_rf(rf_root, cfg["kconfig_conf"])

    with tempfile.TemporaryDirectory(prefix=f"rl_sync_{cname}_") as work:
        shim_dir = os.path.join(work, "shim")
        objtree = os.path.join(work, "obj")
        stubs_dir = os.path.join(work, "stubs")
        trace_path = os.path.join(work, "trace.jsonl")
        os.makedirs(objtree, exist_ok=True)
        os.makedirs(os.path.join(objtree, "include/config"), exist_ok=True)
        os.makedirs(os.path.join(objtree, "include/generated"), exist_ok=True)

        tool_paths = _setup_sealed_shim_dir(shim_dir, rf_root, host_tools, cfg, stubs_dir, use_stub_cc)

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
            "BISON_PKGDATADIR": os.path.join(os.path.dirname(os.path.dirname(tool_paths["BISON"])), "data"),
            "RUSTC": "kbuild-rustc" if host_tools.get("rustc") else "false",
            "BINDGEN": "kbuild-bindgen" if host_tools.get("bindgen") else "false",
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
        frag_paths = [_resolve_rf(rf_root, f) for f in cfg["fragment_runfiles"]]
        base_cfg = cfg["base_config"]
        if base_cfg in ("allnoconfig", "tinyconfig"):
            seed = os.path.join(objtree, ".seed.config")
            with open(seed, "wb") as outf:
                if base_cfg == "tinyconfig":
                    with open(os.path.join(srctree, "kernel/configs/tiny.config"), "rb") as tf:
                        outf.write(tf.read())
                for fp in frag_paths:
                    with open(fp, "rb") as ff:
                        outf.write(ff.read())
                        outf.write(b"\n")
            env_kc = dict(env, KCONFIG_ALLCONFIG=seed)
            subprocess.run([kconfig_conf, "--allnoconfig", os.path.join(srctree, "Kconfig")], cwd=objtree, env=env_kc, check=True)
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
                        cf.write(ff.read())
                        cf.write(b"\n")
            subprocess.run([kconfig_conf, "--olddefconfig", os.path.join(srctree, "Kconfig")], cwd=objtree, env=env, check=True)
        subprocess.run([kconfig_conf, "--syncconfig", os.path.join(srctree, "Kconfig")], cwd=objtree, env=env, input=b"\n" * 64, check=True)
        config_sha = _canonical_autoconf_sha256(os.path.join(objtree, "include/config/auto.conf"))
        kc_secs = time.monotonic() - t_kc

        # Step 2: Run instrumented GNU Make 4.4.1 with GNUMAKE_GRAPH_LOG
        t_mk = time.monotonic()
        make_bin = os.path.join(shim_dir, "make")
        env_mk = dict(env, GNUMAKE_GRAPH_LOG=trace_path)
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
        ] + ([f"RUSTC=kbuild-rustc", f"BINDGEN=kbuild-bindgen", f"RUST_LIB_SRC={tool_paths.get('RUST_LIB_SRC', '')}"] if host_tools.get("rustc") else []) + [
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
            "fragments": cfg["fragment_labels"],
            "config_sha256": config_sha,
            "boot_image_rel": boot_img,
        }
        root_tgts = [
            boot_img if t in ("bzImage", "Image", "Image.gz", "zImage", "vmlinuz.efi") else t
            for t in cfg["targets"]
            if t not in ("modules", "dtbs")
        ]
        ir = normalize_trace(
            trace_path = trace_path,
            srctree = srctree,
            objtree = objtree,
            shim_dir = shim_dir,
            tool_paths = tool_paths,
            config_meta = meta,
            root_targets = root_tgts,
        )
        ir_secs = time.monotonic() - t_ir
        n_cc = sum(1 for nd in ir["nodes"].values() if nd["kind"] == "cc_object")
        n_ar = sum(1 for nd in ir["nodes"].values() if nd["kind"] == "archive")
        n_gen = sum(1 for nd in ir["nodes"].values() if nd["kind"] == "gen_action")
        print(
            f"[rules_linux sync] {cname}: kconfig={kc_secs:.2f}s make={mk_secs:.2f}s ir+scan={ir_secs:.2f}s "
            f"total={time.monotonic()-t0:.2f}s | targets: cc={n_cc} ar={n_ar} gen={n_gen} | sha={config_sha[:12]}",
            flush=True,
        )
        return ir


def main() -> int:
    ap = argparse.ArgumentParser(description="rules_linux static graph exporter")
    ap.add_argument("--config", required=True, help="Path to sync_config.json")
    ap.add_argument("--no-stub", action="store_true", help="Disable fast stub-CC mode (compile real objects during trace)")
    ap.add_argument("--no-split-kconfig", action="store_true", help="Disable fixdep-style per-symbol autoconf.h splitting")
    ap.add_argument("--check", action="store_true", help="Verify generated BUILD.bazel/graph_data.bzl are up to date without writing")
    ap.add_argument("--only", action="append", default=[], help="Export only named config(s)")
    args = ap.parse_args()

    rf_root = os.environ.get("RL_RUNFILES_ROOT", "")
    ws_root = os.environ.get("BUILD_WORKSPACE_DIRECTORY", os.getcwd())
    with open(args.config, "r", encoding="utf-8") as f:
        spec = json.load(f)

    use_stub_cc = spec.get("stub_cc", True) and (not args.no_stub)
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
    split_kconfig = spec.get("split_kconfig", True) and (not args.no_split_kconfig)
    build_txt, gd_txt = emit_unified_package(
        irs = irs,
        source_repo = spec["source_repo"],
        sync_label = spec["sync_label"],
        split_kconfig = split_kconfig,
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
