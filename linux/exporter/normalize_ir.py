"""Normalizes GNU Make GNUMAKE_GRAPH_LOG JSONL traces into a clean, toolchain-tokenized Bazel IR."""

import os
import posixpath
import re
import shlex
from typing import Any, Dict, List, Optional, Set, Tuple

from scan_includes import IncludeScanner, scan_rust_crate_files

_RE_FIXDEP_TAIL = re.compile(r';\s*(?:\./)?scripts/basic/fixdep\b.*$', re.DOTALL)
_RE_SAVEDCMD = re.compile(r";\s*printf\s+'%s\\n'\s+'savedcmd_.*$", re.DOTALL)
_RE_CMD_ECHO = re.compile(r"^\s*(?:set -e;\s*)?(?:echo\s+'[^']*';\s*)?")

# Host tools that require linux_host exec_group (libelf / libdw / ELF host headers / kmod)
_LINUX_HOST_PREFIXES = (
    "tools/objtool/",
    "tools/bpf/resolve_btfids/",
    "scripts/gendwarfksyms/",
    "scripts/mod/",
    "scripts/sorttable",
    "arch/x86/tools/relocs",
    "arch/x86/entry/vdso/vdso2c",
    "arch/arm64/kvm/hyp/nvhe/gen-hyprel",
    "arch/arm64/kvm/hyp/nvhe/hyp-reloc.S",
    "arch/arm64/kernel/pi/",
    "scripts/sign-file",
    "certs/extract-cert",
    "vmlinux.o",
)

_ELF_LINK_PREFIXES = (
    "tools/objtool/",
    "tools/bpf/resolve_btfids/",
    "scripts/gendwarfksyms/",
)


def _norm(p: str) -> str:
    n = posixpath.normpath(p)
    if n.startswith("./"):
        n = n[2:]
    return n


def _strip_make_prefix(cmd: str) -> str:
    s = cmd.lstrip()
    while s and s[0] in ("@", "+", "-"):
        s = s[1:].lstrip()
    return s


def _is_pure_recursive_make(rec: Dict[str, Any]) -> bool:
    """True iff this Make job is a directory-recursion wrapper invoking $(MAKE), not a leaf rule."""
    if not rec.get("any_recurse"):
        return False
    target = rec.get("target", "")
    # Leaf Kbuild rules that use `+` solely for jobserver FD forwarding (NOT sub-make recursion!)
    if target.endswith(".ko") or target in ("vmlinux", "vmlinux.unstripped", "arch/x86/boot/bzImage", "arch/arm64/boot/Image", "arch/arm64/boot/Image.gz", "arch/arm/boot/zImage", "arch/riscv/boot/Image"):
        return False
    for ln in rec.get("lines", []):
        c = _strip_make_prefix(ln.get("cmd", ""))
        if not c or c == ":":
            continue
        # If the command starts directly with make / kbuild-make / $(MAKE) -f scripts/Makefile.build
        if re.search(r'(?:^|[;&|]\s*)(?:\S*/)?make\s+-f\s+\S*scripts/Makefile\.(?:build|clean|modpost|modfinal|vmlinux)', c):
            return True
    return bool(rec.get("phony"))


def _tokenize_str(s: str, replacements: List[Tuple[str, str]]) -> str:
    out = s
    for old, new in replacements:
        if old and old in out:
            out = out.replace(old, new)
    return out


def _neutralize_script_shebangs(cmd: str, srctree: str) -> str:
    """Rewrites direct invocations of srctree scripts to explicit {{BASH}} / {{PYTHON3}} / {{PERL}}
    so Linux execve() never touches /bin/sh or /usr/bin/env under PATH=/none BAZEL_SH=/none."""
    # Match {{SRCTREE}}/<path> at start of command or after shell separator
    def repl(m: re.Match) -> str:
        prefix = m.group(1)
        rel = m.group(2)
        # Skip if already preceded by bash/sh/python/perl/gawk/awk/-f/source/.
        before = cmd[:m.end(1)]
        if re.search(r'(?:bash|sh|python3?|perl|g?awk|\{\{BASH\}\}|\{\{AWK\}\}|\{\{PYTHON3\}\}|\{\{PERL\}\}|-f|\.|source)\s+$', before):
            return m.group(0)
        abs_p = os.path.join(srctree, rel)
        if not os.path.isfile(abs_p):
            return m.group(0)
        try:
            with open(abs_p, "rb") as f:
                first = f.readline(128).decode("utf-8", errors="ignore").strip()
        except OSError:
            return m.group(0)
        if not first.startswith("#!"):
            return m.group(0)
        if "python" in first:
            return f"{prefix}{{{{PYTHON3}}}} {{{{SRCTREE}}}}/{rel}"
        if "perl" in first:
            return f"{prefix}{{{{PERL}}}} {{{{SRCTREE}}}}/{rel}"
        if "awk" in first:
            return f"{prefix}{{{{AWK}}}} -f {{{{SRCTREE}}}}/{rel}"
        if "sh" in first:
            return f"{prefix}{{{{BASH}}}} {{{{SRCTREE}}}}/{rel}"
        return m.group(0)

    cmd = cmd.replace("/bin/false", "false").replace("/bin/true", "true")
    return re.sub(r'(^|[;&|(\s]\s*)\{\{SRCTREE\}\}/([^\s\'"&|;()]+)', repl, cmd)


_RE_DELETE_ON_INT = re.compile(r"^(?:\s*trap\s+'[^']*'\s+[A-Z]+;\s*)+")

def _clean_kbuild_recipe_line(raw_cmd: str) -> str:
    cmd = _strip_make_prefix(raw_cmd)
    if not cmd or cmd in (":", "true"):
        return ""
    # Drop pure Kbuild .cmd bookkeeping lines (cmd_gen_objtooldep, cmd_gen_order, etc.)
    if re.search(r'>>\s*\S*\.cmd\s*$', cmd) or cmd.startswith("{ echo ; echo ") or cmd.startswith("echo ") and " > " not in cmd and "|" not in cmd:
        return ""
    # Strip leading `set -e;`
    cmd = re.sub(r"^\s*set -e;\s*", "", cmd)
    # Strip leading Kbuild quiet/V=1 echo / colon announcements:
    #   `: "  CC ...";`  or  `echo '# CC ...'; echo '  ...';`  or  `echo '  CC ...';`
    for _ in range(4):
        prev = cmd
        cmd = re.sub(r'^\s*:\s*(?:\'[^\']*\'|"[^"]*");\s*', "", cmd)
        # Handle `echo '...'` including escaped `'\''` single quotes inside!
        cmd = re.sub(r"^\s*echo\s+'(?:[^']|'\\'')*';\s*", "", cmd)
        if cmd == prev:
            break
    # Strip Kbuild delete-on-interrupt trap wrappers (HUP/INT/QUIT/TERM/PIPE)
    cmd = _RE_DELETE_ON_INT.sub("", cmd)
    # Drop Kbuild's trailing fixdep and savedcmd_*.cmd writers
    cmd = _RE_FIXDEP_TAIL.sub("", cmd)
    cmd = _RE_SAVEDCMD.sub("", cmd)
    cmd = re.sub(r"^\s*printf\s+'%s\\n'\s+'(?:saved)?cmd_[^']*'\s*>\s*\S+;\s*", "", cmd)
    cmd = re.sub(r';\s*rm -f\s+\S*\.o\.d\s*$', "", cmd)
    cmd = cmd.strip().rstrip(";").strip()
    if cmd in ("", ":", "true"):
        return ""
    return cmd


def _try_parse_cc_compile(
    target: str,
    cleaned_lines: List[str],
    srctree: str,
) -> Optional[Dict[str, Any]]:
    """Attempts to classify a target as a pure per-object C/Asm compile (+ optional split objtool)."""
    if not target.endswith(".o"):
        return None
    # Skip hostprogs / tools / vdso / realmode / boot compressed special builds
    if target.startswith((
        "tools/",
        "scripts/",
        "arch/x86/entry/vdso/",
        "arch/x86/realmode/rm/",
        "arch/arm64/kernel/vdso/",
        "arch/arm64/kernel/vdso32/",
        "arch/arm/vdso/",
        "arch/riscv/kernel/vdso/",
    )):
        return None
    symver_raw_cmd: Optional[str] = None
    if len(cleaned_lines) == 2 and cleaned_lines[1].startswith("if {{NM}} ") and " __export_symbol_" in cleaned_lines[1] and ".cmd" in cleaned_lines[1]:
        symver_raw_cmd = re.sub(r"-Wp,-MMD,\S+\s*", "", cleaned_lines[1])
    elif len(cleaned_lines) != 1:
        return None

    line = cleaned_lines[0]
    # Split optional trailing objtool invocation: `<cc cmd>; ./tools/objtool/objtool <args> <target>`
    objtool_args: Optional[List[str]] = None
    cc_part = line
    ot_m = re.search(r';\s*(?:\./)?tools/objtool/objtool\s+(.+)$', line)
    if ot_m:
        cc_part = line[:ot_m.start()].strip()
        ot_raw = ot_m.group(1).strip()
        # Reject complex shell syntax after objtool
        if any(ch in ot_raw for ch in ("|", "&&", "||", "`", "$(")):
            return None
        try:
            ot_toks = shlex.split(ot_raw)
        except ValueError:
            return None
        # Strip trailing target filename from objtool_args (kernel_objtool appends out_rel!)
        if ot_toks and _norm(ot_toks[-1]) == _norm(target):
            ot_toks = ot_toks[:-1]
        objtool_args = ot_toks

    # Reject compound shell commands inside cc_part
    if any(ch in cc_part for ch in (";", "|", "&&", "||", ">", "<", "`", "$(")):
        return None

    try:
        toks = shlex.split(cc_part)
    except ValueError:
        return None

    if not toks or toks[0] != "{{CC}}":
        return None

    # Parse -c <src>, -o <out>, strip -Wp,-MMD,... / -MD / -MF / -MT
    src_tok: Optional[str] = None
    out_tok: Optional[str] = None
    copts: List[str] = []
    i = 1
    while i < len(toks):
        t = toks[i]
        if t == "-c":
            i += 1
            continue
        if t == "-o" and i + 1 < len(toks):
            out_tok = toks[i + 1]
            i += 2
            continue
        if t.startswith("-Wp,-MMD,") or t.startswith("-Wp,-MD,"):
            i += 1
            continue
        if t in ("-MD", "-MMD"):
            i += 1
            continue
        if t in ("-MF", "-MT", "-MQ") and i + 1 < len(toks):
            i += 2
            continue
        if t.startswith("-fmacro-prefix-map=") or t.startswith("-fdebug-prefix-map="):
            i += 1
            continue
        # Detect positional source file (.c or .S)
        if not t.startswith("-") and t.endswith((".c", ".S", ".s")) and src_tok is None:
            src_tok = t
            i += 1
            continue
        copts.append(t)
        i += 1

    if not src_tok or not out_tok or _norm(out_tok) != _norm(target):
        return None

    if src_tok.startswith("{{SRCTREE}}/"):
        src_tree = "src"
        src_rel = _norm(src_tok[len("{{SRCTREE}}/"):])
    elif src_tok.startswith("{{OBJTREE}}/"):
        src_tree = "obj"
        src_rel = _norm(src_tok[len("{{OBJTREE}}/"):])
    elif not src_tok.startswith("/"):
        cand_src = _norm(src_tok)
        if os.path.isfile(os.path.join(srctree, cand_src)) and not cand_src.startswith("include/generated/"):
            src_tree = "src"
            src_rel = cand_src
        else:
            src_tree = "obj"
            src_rel = cand_src
    else:
        return None

    return {
        "kind": "cc_object",
        "target": _norm(target),
        "src_tree": src_tree,
        "src_rel": src_rel,
        "copts": copts,
        "objtool_args": objtool_args,
        "symver_raw_cmd": symver_raw_cmd,
    }



_RE_PROC_MACRO_NAME = re.compile(r'\b(lib(?:macros|pin_init_internal))\.(?:so|dylib)\b')


def _tokenize_proc_macro_ext(s: str) -> str:
    """Rewrites OS-specific Rust proc-macro extensions (.so / .dylib) to {{PROC_MACRO_EXT}}."""
    return _RE_PROC_MACRO_NAME.sub(r'\1.{{PROC_MACRO_EXT}}', s)


def _try_parse_rust_crate(
    target: str,
    cleaned_lines: List[str],
    srctree: str,
) -> Optional[Dict[str, Any]]:
    """Classifies pure single-{{RUSTC}} .rs -> .o (+ optional .rmeta + optional split objtool) builds."""
    if not target.endswith(".o") or target.startswith(("tools/", "scripts/")):
        return None
    symver_raw_cmd: Optional[str] = None
    if len(cleaned_lines) == 2 and ("gendwarfksyms" in cleaned_lines[1] or " __export_symbol_" in cleaned_lines[1]) and ".cmd" in cleaned_lines[1]:
        symver_raw_cmd = re.sub(r"-Wp,-MMD,\S+\s*", "", cleaned_lines[1])
    elif len(cleaned_lines) != 1:
        return None

    line = cleaned_lines[0]
    if "{{RUSTC}}" not in line:
        return None
    # Skip complex objcopy redirect-intrinsics rules (e.g. rust/core.o); keep those as gen_action!
    if "{{OBJCOPY}}" in line:
        return None

    objtool_args: Optional[List[str]] = None
    rc_part = line
    ot_m = re.search(r';\s*(?:\./)?tools/objtool/objtool\s+(.+)$', line)
    if ot_m:
        rc_part = line[:ot_m.start()].strip()
        ot_raw = ot_m.group(1).strip()
        if any(ch in ot_raw for ch in ("|", "&&", "||", "`", "$(")):
            return None
        try:
            ot_toks = shlex.split(ot_raw)
        except ValueError:
            return None
        if ot_toks and _norm(ot_toks[-1]) == _norm(target):
            ot_toks = ot_toks[:-1]
        objtool_args = ot_toks

    if any(ch in rc_part for ch in (";", "|", "&&", "||", ">", "<", "`", "$(")):
        return None
    try:
        toks = shlex.split(rc_part)
    except ValueError:
        return None

    # Strip leading env assignments like OBJTREE=...
    idx = 0
    while idx < len(toks) and "=" in toks[idx] and not toks[idx].startswith("-"):
        idx += 1
    if idx >= len(toks) or toks[idx] != "{{RUSTC}}":
        return None

    src_tok: Optional[str] = None
    rmeta_rel: str = ""
    rflags: List[str] = []
    i = idx + 1
    while i < len(toks):
        t = toks[i]
        if t.startswith("--emit=dep-info=") or t.startswith("--emit=obj="):
            i += 1
            continue
        if t.startswith("--emit=metadata="):
            rmeta_rel = _norm(t[len("--emit=metadata="):])
            i += 1
            continue
        if not t.startswith("-") and not t.startswith("@") and t.endswith(".rs") and src_tok is None:
            src_tok = t
            i += 1
            continue
        rflags.append(t)
        i += 1

    if not src_tok:
        return None
    if src_tok.startswith("{{SRCTREE}}/"):
        src_tree = "src"
        src_rel = _norm(src_tok[len("{{SRCTREE}}/"):])
    elif src_tok.startswith("{{RUST_LIB_SRC}}/"):
        return None  # core.o uses RUST_LIB_SRC + objcopy; handled as gen_action
    elif src_tok.startswith("{{OBJTREE}}/"):
        src_tree = "obj"
        src_rel = _norm(src_tok[len("{{OBJTREE}}/"):])
    elif not src_tok.startswith("/"):
        cand = _norm(src_tok)
        src_tree = "src" if os.path.isfile(os.path.join(srctree, cand)) else "obj"
        src_rel = cand
    else:
        return None

    return {
        "kind": "rust_crate",
        "target": _norm(target),
        "src_tree": src_tree,
        "src_rel": src_rel,
        "rmeta_rel": rmeta_rel,
        "rustc_flags": rflags,
        "objtool_args": objtool_args,
        "symver_raw_cmd": symver_raw_cmd,
    }


def _try_parse_archive(target: str, cleaned_lines: List[str]) -> Optional[Dict[str, Any]]:
    """Classifies standard Kbuild thin archive rules (`rm -f <out>; ar cDPrST <out> ...`)."""
    if not target.endswith(".a") or target.startswith(("tools/", "scripts/")):
        return None
    joined = "; ".join(cleaned_lines)
    # Pattern 1: rm -f <out>; {{AR}} cDPrST <out> <members...>
    m = re.match(r'^(?:rm -f\s+\S+;\s*)?\{\{AR\}\}\s+([a-zA-Z]+)\s+(\S+)(?:\s+(.*))?$', joined)
    if m:
        ar_flags = m.group(1)
        out_tok = _norm(m.group(2))
        rest = (m.group(3) or "").strip()
        if out_tok == _norm(target) and not any(ch in rest for ch in ("|", ";", "$", "`")):
            members = [_norm(x) for x in shlex.split(rest)] if rest else []
            return {
                "kind": "archive",
                "target": _norm(target),
                "ar_flags": ar_flags,
                "members": members,
            }
    # Pattern 2: printf '%s ' ... | xargs {{AR}} cDPrST <out>  (used for vmlinux.a)
    m2 = re.match(r"^(?:rm -f\s+\S+;\s*)?printf\s+['\"][^'\"]+['\"]\s+(.*?)\s*\|\s*xargs\s+\{\{AR\}\}\s+([a-zA-Z]+)\s+(\S+)$", joined)
    if m2:
        items_raw = m2.group(1).strip()
        ar_flags = m2.group(2)
        out_tok = _norm(m2.group(3))
        if out_tok == _norm(target) and not any(ch in items_raw for ch in ("|", ";", "$", "`")):
            fmt_m = re.search(r"printf\s+['\"]([^'\"]+)['\"]", joined)
            fmt = fmt_m.group(1).strip() if fmt_m else "%s"
            members = [_norm(fmt.replace("%s", x)) for x in shlex.split(items_raw)]
            return {
                "kind": "archive",
                "target": _norm(target),
                "ar_flags": ar_flags,
                "members": members,
            }
    return None


def normalize_trace(
    trace_path: str,
    srctree: str,
    objtree: str,
    shim_dir: str,
    tool_paths: Dict[str, str],
    config_meta: Dict[str, Any],
    root_targets: List[str],
    apfs_canon_to_renamed: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Transforms GNU Make JSONL trace into a complete, reachable, cycle-free Bazel IR dict."""
    import json

    srctree_abs = os.path.abspath(srctree)
    srctree = os.path.realpath(srctree)
    objtree_abs = os.path.abspath(objtree)
    objtree = os.path.realpath(objtree)
    shim_dir = os.path.abspath(shim_dir)

    # Ordered longest-first replacement table for clean tokenization
    repls: List[Tuple[str, str]] = []
    for tok_name, abs_p in tool_paths.items():
        if abs_p:
            repls.append((os.path.abspath(abs_p), "{{" + tok_name + "}}"))
            repls.append((abs_p, "{{" + tok_name + "}}"))
    # Shim names inside shim_dir
    shim_map = {
        "kbuild-cc": "{{CC}}",
        "kbuild-ld": "{{LD}}",
        "kbuild-ar": "{{AR}}",
        "kbuild-nm": "{{NM}}",
        "kbuild-objcopy": "{{OBJCOPY}}",
        "kbuild-objdump": "{{OBJDUMP}}",
        "kbuild-readelf": "{{READELF}}",
        "kbuild-strip": "{{STRIP}}",
        "kbuild-hostcc": "{{HOSTCC}}",
        "kbuild-hostcxx": "{{HOSTCXX}}",
        "kbuild-hostar": "{{HOSTAR}}",
        "kbuild-hostld": "{{HOSTLD}}",
        "kbuild-pkg-config": "{{HOSTPKG_CONFIG}}",
        "make": "{{MAKE}}",
        "bash": "{{BASH}}",
        "gawk": "{{AWK}}",
        "bc": "{{BC}}",
        "flex": "{{FLEX}}",
        "bison": "{{BISON}}",
        "m4": "{{M4}}",
        "pahole": "{{PAHOLE}}",
        "depmod": "{{DEPMOD}}",
        "openssl": "{{OPENSSL}}",
        "kbuild-rustc": "{{RUSTC}}",
        "kbuild-bindgen": "{{BINDGEN}}",
    }
    for sname, tok in shim_map.items():
        repls.append((f"{shim_dir}/{sname}", tok))
    for sp in {srctree, srctree_abs}:
        repls.append((sp, "{{SRCTREE}}"))
    for op in {objtree, objtree_abs}:
        repls.append((op, "{{OBJTREE}}"))
    shim_real = os.path.realpath(shim_dir)
    if shim_real != shim_dir:
        for sname, tok in shim_map.items():
            repls.append((f"{shim_real}/{sname}", tok))
    repls.sort(key=lambda kv: len(kv[0]), reverse=True)

    # Also rewrite bare shim names when at command start (kbuild-cc -> {{CC}}, etc.)
    bare_shim_re = re.compile(
        r'(?<![A-Za-z0-9_/-])(' + "|".join(re.escape(k) for k in shim_map if k.startswith("kbuild-")) + r')(?![A-Za-z0-9_/-])'
    )

    def tok_full(s: str) -> str:
        t = _tokenize_str(s, repls)
        t = bare_shim_re.sub(lambda m: shim_map[m.group(1)], t)
        t = _tokenize_proc_macro_ext(t)
        return t

    raw_records: List[Dict[str, Any]] = []
    with open(trace_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            raw_records.append(json.loads(line))

    # Build ordered map of target -> normalized node (last real recipe wins if retried)
    nodes: Dict[str, Dict[str, Any]] = {}
    make_order: Dict[str, int] = {}
    alias_to_owner: Dict[str, str] = {}  # secondary grouped output -> primary target

    # Parse include/config/auto.conf to detect BTF & CONFIG_MODVERSIONS modes
    autoconf_kv: Dict[str, str] = {}
    ac_path = os.path.join(objtree, "include/config/auto.conf")
    if os.path.isfile(ac_path):
        with open(ac_path, "r", encoding="utf-8", errors="ignore") as f:
            for ln in f:
                s = ln.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    autoconf_kv[k.strip()] = v.strip().strip('"')
    has_btf = autoconf_kv.get("CONFIG_DEBUG_INFO_BTF") == "y"
    has_btf_mods = autoconf_kv.get("CONFIG_DEBUG_INFO_BTF_MODULES") == "y"
    has_modversions = autoconf_kv.get("CONFIG_MODVERSIONS") == "y"
    has_gendwarfksyms = autoconf_kv.get("CONFIG_GENDWARFKSYMS") == "y"
    modversions_mode = "gendwarfksyms" if (has_modversions and has_gendwarfksyms) else ("genksyms" if has_modversions else "")

    # Pre-seed kconfig outputs (produced by kernel_kconfig rule, NOT gen_action!)
    kconfig_outputs = {
        ".config",
        "include/config/auto.conf",
        "include/config/auto.conf.cmd",
        "include/generated/autoconf.h",
        "include/generated/rustc_cfg",
    }
    for ko in kconfig_outputs:
        make_order[ko] = -1

    order_idx = 0
    for rec in raw_records:
        if _is_pure_recursive_make(rec):
            continue
        cwd = os.path.abspath(rec.get("cwd", objtree))
        raw_tgt = rec.get("target", "")
        if not raw_tgt or rec.get("phony"):
            continue
        # Resolve target relative to objtree
        if os.path.isabs(raw_tgt):
            if raw_tgt.startswith(objtree + "/"):
                tgt = _norm(raw_tgt[len(objtree) + 1:])
            else:
                continue
        else:
            abs_t = os.path.normpath(os.path.join(cwd, raw_tgt))
            if abs_t.startswith(objtree + "/"):
                tgt = _norm(abs_t[len(objtree) + 1:])
            else:
                tgt = _norm(raw_tgt)

        tgt = _tokenize_proc_macro_ext(tgt)
        if tgt in kconfig_outputs or tgt.startswith(".tmp_") or tgt.endswith(".cmd"):
            continue

        cleaned_lines: List[str] = []
        for ln in rec.get("lines", []):
            raw_full = tok_full(ln.get("cmd", ""))
            # Join shell backslash-newline continuations, then split logical Make lines
            raw_full = raw_full.replace("\\\n", " ")
            for sub in raw_full.splitlines():
                c = _clean_kbuild_recipe_line(sub)
                if c:
                    c = _neutralize_script_shebangs(c, srctree)
                    cleaned_lines.append(c)

        if not cleaned_lines:
            continue

        # Normalize Make prerequisites
        raw_deps: List[str] = []
        for d in rec.get("deps", []):
            if d.get("phony"):
                continue
            dn = d.get("name", "")
            if not dn or dn in ("FORCE",):
                continue
            if os.path.isabs(dn):
                if dn.startswith(srctree + "/"):
                    raw_deps.append("src:" + _norm(dn[len(srctree) + 1:]))
                elif dn.startswith(objtree + "/"):
                    raw_deps.append("obj:" + _norm(dn[len(objtree) + 1:]))
            else:
                abs_d = os.path.normpath(os.path.join(cwd, dn))
                if abs_d.startswith(objtree + "/"):
                    rel_d = _norm(abs_d[len(objtree) + 1:])
                    if os.path.exists(abs_d) or rel_d in nodes or rel_d in kconfig_outputs:
                        raw_deps.append("obj:" + rel_d)
                    elif os.path.exists(os.path.join(srctree, rel_d)):
                        raw_deps.append("src:" + rel_d)
                elif abs_d.startswith(srctree + "/"):
                    raw_deps.append("src:" + _norm(abs_d[len(srctree) + 1:]))

        order_idx += 1
        make_order[tgt] = order_idx

        # If cwd is a subdirectory under objtree (e.g. tools/objtool), wrap gen_action commands with cd!
        cwd_rel = "."
        if cwd.startswith(objtree + "/"):
            cwd_rel = _norm(cwd[len(objtree) + 1:])

        # Classify node
        cc_node = _try_parse_cc_compile(tgt, cleaned_lines, srctree) if cwd_rel == "." else None
        if cc_node is not None:
            cc_node["raw_deps"] = raw_deps
            cc_node["order"] = order_idx
            nodes[tgt] = cc_node
            continue

        rc_node = _try_parse_rust_crate(tgt, cleaned_lines, srctree) if cwd_rel == "." else None
        if rc_node is not None:
            rc_node["raw_deps"] = raw_deps
            rc_node["order"] = order_idx
            nodes[tgt] = rc_node
            if rc_node.get("rmeta_rel"):
                alias_to_owner[rc_node["rmeta_rel"]] = tgt
                make_order[rc_node["rmeta_rel"]] = order_idx
            continue

        ar_node = _try_parse_archive(tgt, cleaned_lines) if cwd_rel == "." else None
        if ar_node is not None:
            ar_node["raw_deps"] = raw_deps
            ar_node["order"] = order_idx
            nodes[tgt] = ar_node
            continue

        # Merge child arch/*/Makefile.postlink `vmlinux` recipe into parent `link-vmlinux.sh` node
        # instead of overwriting and losing link-vmlinux.sh!
        if (
            tgt in ("vmlinux", "vmlinux.unstripped")
            and tgt in nodes
            and any("link-vmlinux.sh" in c for c in nodes[tgt].get("cmds", []))
            and not any("link-vmlinux.sh" in c for c in cleaned_lines)
        ):
            parent = nodes[tgt]
            new_cmds: List[str] = []
            for pc in parent["cmds"]:
                pc_stripped = re.sub(r';\s*(?:\{\{MAKE\}\}|true)\s+-f\s+\S*Makefile\.postlink\s+\S+\s*$', "", pc).strip()
                if pc_stripped:
                    new_cmds.append(pc_stripped)
            new_cmds.extend(cleaned_lines)
            parent["cmds"] = new_cmds
            for rd in raw_deps:
                if rd not in parent["raw_deps"]:
                    parent["raw_deps"].append(rd)
            if any("relocs" in c for c in cleaned_lines) and os.path.exists(os.path.join(objtree, "arch/x86/boot/compressed/vmlinux.relocs")):
                if "arch/x86/boot/compressed/vmlinux.relocs" not in parent["out_rels"]:
                    parent["out_rels"].append("arch/x86/boot/compressed/vmlinux.relocs")
                    make_order["arch/x86/boot/compressed/vmlinux.relocs"] = parent["order"]
                    alias_to_owner["arch/x86/boot/compressed/vmlinux.relocs"] = tgt
            make_order[tgt] = parent["order"]
            continue

        # Generic Kbuild action (codegen, hostprog, modpost, .ko, vmlinux, bzImage, dtbs)
        out_rels = [tgt]
        for am in rec.get("also_make", []):
            am_norm = _norm(am)
            if am_norm != tgt and am_norm not in out_rels and not am_norm.startswith(".tmp_"):
                out_rels.append(am_norm)

        # Detect implicit grouped outputs not listed in Make's also_make:
        if tgt in ("vmlinux", "vmlinux.unstripped") and any("link-vmlinux.sh" in c for c in cleaned_lines):
            if os.path.exists(os.path.join(objtree, "System.map")) and "System.map" not in out_rels:
                out_rels.append("System.map")
            if os.path.exists(os.path.join(objtree, "vmlinux.map")) and "vmlinux.map" not in out_rels:
                out_rels.append("vmlinux.map")
            if (
                any("Makefile.postlink" in c or "tools/relocs" in c for c in cleaned_lines)
                and os.path.exists(os.path.join(objtree, "arch/x86/boot/compressed/vmlinux.relocs"))
                and "arch/x86/boot/compressed/vmlinux.relocs" not in out_rels
            ):
                out_rels.append("arch/x86/boot/compressed/vmlinux.relocs")
        if tgt.startswith("rust/") and tgt.endswith(".o"):
            rmeta_cand = "rust/lib" + os.path.basename(tgt)[:-2] + ".rmeta"
            if os.path.exists(os.path.join(objtree, rmeta_cand)) and rmeta_cand not in out_rels:
                out_rels.append(rmeta_cand)
        if tgt == "vmlinux.o":
            if os.path.exists(os.path.join(objtree, "vmlinux.o.map")) and "vmlinux.o.map" not in out_rels:
                out_rels.append("vmlinux.o.map")
        if tgt == "security/selinux/flask.h":
            avp = "security/selinux/av_permissions.h"
            if os.path.exists(os.path.join(objtree, avp)) and avp not in out_rels:
                out_rels.append(avp)
        if tgt == "scripts/basic/randstruct.seed":
            rsh = "include/generated/randstruct_hash.h"
            if os.path.exists(os.path.join(objtree, rsh)) and rsh not in out_rels:
                out_rels.append(rsh)
        if tgt.endswith(".asn1.c"):
            ah = tgt[:-2] + ".h"
            if os.path.exists(os.path.join(objtree, ah)) and ah not in out_rels:
                out_rels.append(ah)
        elif tgt.endswith(".asn1.h"):
            ac = tgt[:-2] + ".c"
            if os.path.exists(os.path.join(objtree, ac)) and ac not in out_rels:
                out_rels.append(ac)
        if tgt.endswith(".tab.c"):
            tab_h = tgt[:-2] + ".h"
            if os.path.exists(os.path.join(objtree, tab_h)) and tab_h not in out_rels:
                out_rels.append(tab_h)
        elif tgt.endswith(".tab.h"):
            tab_c = tgt[:-2] + ".c"
            if os.path.exists(os.path.join(objtree, tab_c)) and tab_c not in out_rels:
                out_rels.append(tab_c)
        if tgt == "Module.symvers":
            if os.path.exists(os.path.join(objtree, ".vmlinux.export.c")):
                out_rels.append(".vmlinux.export.c")
            # Capture every <mod>.mod.c produced by modpost!
            for rroot, _, rfiles in os.walk(objtree):
                for fn in sorted(rfiles):
                    if fn.endswith(".mod.c"):
                        rel_mc = _norm(os.path.relpath(os.path.join(rroot, fn), objtree))
                        if rel_mc not in out_rels:
                            out_rels.append(rel_mc)

        for extra_o in out_rels[1:]:
            make_order[extra_o] = order_idx
            alias_to_owner[extra_o] = tgt

        # Build tokenized exported env ONLY for actions invoking scripts or sub-make
        # (cuts generated BUILD.bazel size ~8x without affecting any recipe!)
        joined_cmds = " ".join(cleaned_lines)
        needs_env = (
            not tgt.endswith(".mod")
            and (
                tgt in ("vmlinux", "vmlinux.unstripped", "include/config/kernel.release", "include/generated/compile.h", "include/generated/utsrelease.h", "include/generated/utsversion.h", "init/utsversion-tmp.h")
                or ".sh" in joined_cmds
                or "{{MAKE}}" in joined_cmds
                or "{{PERL}}" in joined_cmds
                or "{{PYTHON3}}" in joined_cmds
                or "mkcompile_h" in joined_cmds
                or "setlocalversion" in joined_cmds
                or bool(re.search(r'\$[A-Za-z_{]', joined_cmds))
            )
        )
        env_out: Dict[str, str] = {}
        if needs_env:
            rec_env = rec.get("env", {})
            for ek, ev in rec_env.items():
                if ek == "KBUILD_MODPOST_WARN":
                    continue
                if ek.startswith(("ARCH", "SRCARCH", "KBUILD_", "LINUXINCLUDE", "NOSTDINC", "CC", "CPP", "LD", "AR", "NM", "OBJCOPY", "OBJDUMP", "READELF", "STRIP", "HOST", "LLVM", "CLANG_", "srctree", "objtree", "abs_srctree", "abs_objtree", "building_out_of_srctree", "VPATH", "UTS_", "KERNEL", "VERSION", "PATCHLEVEL", "SUBLEVEL", "EXTRAVERSION", "PAHOLE", "RESOLVE_BTFIDS", "AWK", "BC", "KGZIP", "KPGZIP", "XZ", "LZ4", "ZSTD", "KBZIP2", "OBJTOOL", "CFLAGS_", "AFLAGS_", "LDFLAGS_", "KCFLAGS", "KAFLAGS", "MODLIB", "SRC")):
                    env_out[ek] = tok_full(ev)

        cmds_final = list(cleaned_lines)

        # Rewrite Make-time `$(call size_append, ...)` hardcoded 4-byte octal sizes (which reflect stub-CC sizes
        # during trace!) into runtime 32-bit little-endian byte-count computation for lz4/bzip2/lzma/lzo/xz/zstd!
        _SIZE_APPEND_PIPE_RE = re.compile(
            r'^\{\s*cat\s+([^|]+?)\s*\|\s*(.+?);\s*printf\s+(?:\\{1,2}[0-7]{3}){4}\s*;\s*\}\s*>\s*(\S+)\s*$'
        )
        _SIZE_APPEND_ONLY_RE = re.compile(
            r'^printf\s+(?:\\{1,2}[0-7]{3}){4}\s*>\s*(\S+)\s*$'
        )
        def _mk_size_calc(files_expr: str) -> str:
            return (
                '_sz=0; for _f in ' + files_expr + '; do _sz=$((_sz + $(wc -c < "$_f"))); done; '
                + 'printf "$(printf ' + "'" + r'\%03o\%03o\%03o\%03o' + "'"
                + ' $((_sz & 255)) $(((_sz >> 8) & 255)) $(((_sz >> 16) & 255)) $(((_sz >> 24) & 255)))"'
            )
        rewritten_cmds: List[str] = []
        for _c in cmds_final:
            _m = _SIZE_APPEND_PIPE_RE.match(_c.strip())
            if _m:
                _files_expr, _comp_expr, _out_expr = _m.group(1).strip(), _m.group(2).strip(), _m.group(3).strip()
                rewritten_cmds.append(
                    "{ cat " + _files_expr + " | " + _comp_expr + "; " + _mk_size_calc(_files_expr) + "; } > " + _out_expr
                )
                continue
            _m2 = _SIZE_APPEND_ONLY_RE.match(_c.strip())
            if _m2:
                _dep_files = [
                    (d[4:] if d.startswith("obj:") else ("{{SRCTREE}}/" + d[4:]))
                    for d in raw_deps
                    if d.startswith(("obj:", "src:")) and not d.endswith("FORCE")
                ]
                if _dep_files:
                    rewritten_cmds.append(
                        "{ " + _mk_size_calc(" ".join(_dep_files)) + "; } > " + _m2.group(1).strip()
                    )
                    continue
            rewritten_cmds.append(_c)
        cmds_final = rewritten_cmds

        # Special-case link-vmlinux.sh: prevent internal sub-make for init/version-timestamp.o (already a Bazel dep!)
        if tgt in ("vmlinux", "vmlinux.unstripped") and any("link-vmlinux.sh" in c for c in cmds_final):
            env_out["MAKE"] = "true"
            # Ensure Makefile.postlink still uses real {{MAKE}} if invoked after link-vmlinux.sh
            cmds_final = [re.sub(r'\btrue\s+-f\s+(\S*Makefile\.postlink)', r'{{MAKE}} -f \1', c) for c in cmds_final]

        # Special-case modpost: synthesize minimal deterministic .*.o.cmd stubs if missing so sumversion.c succeeds
        # Uses pure Bash builtins (zero fork/execs, zero ARG_MAX) to scale to 6,500+ allmodconfig modules in <0.2s.
        if tgt == "Module.symvers":
            if config_meta.get("stub_cc_active"):
                cmds_final = [re.sub(r'(scripts/mod/modpost\b[^;]*?)\s+-w(?=\s|$)', r'\1', c) for c in cmds_final]
            prep_cmd = (
                "if [ -f modules.order ]; then "
                "  while IFS= read -r _mo; do "
                "    _mf=\"${_mo%.o}.mod\"; [ -f \"$_mf\" ] || continue; "
                "    while IFS= read -r _line; do "
                "      for _of in $_line; do "
                "        _d=\"${_of%/*}\"; [ \"$_d\" = \"$_of\" ] && _d=.; _b=\"${_of##*/}\"; "
                "        [ -f \"$_d/.$_b.cmd\" ] || printf 'savedcmd_%s := true\\n' \"$_of\" > \"$_d/.$_b.cmd\"; "
                "      done; "
                "    done < \"$_mf\"; "
                "  done < modules.order; "
                "fi; "
                "if [ -f .vmlinux.objs ]; then "
                "  while IFS= read -r _of; do "
                "    [ -n \"$_of\" ] || continue; "
                "    _d=\"${_of%/*}\"; [ \"$_d\" = \"$_of\" ] && _d=.; _b=\"${_of##*/}\"; "
                "    [ -f \"$_d/.$_b.cmd\" ] || { [ -d \"$_d\" ] || mkdir -p \"$_d\"; printf 'savedcmd_%s := true\\n' \"$_of\" > \"$_d/.$_b.cmd\"; }; "
                "  done < .vmlinux.objs; "
                "fi"
            )
            cmds_final = [prep_cmd] + cmds_final

        # Remap srctree scripts/dtc/include-prefixes symlinks into action-local .dtc_inc
        if any("scripts/dtc/include-prefixes" in c for c in cmds_final):
            cmds_final = [c.replace("{{SRCTREE}}/scripts/dtc/include-prefixes", ".dtc_inc") for c in cmds_final]
            dtc_prep = (
                'mkdir -p .dtc_inc && _RL_SRC="$(cd {{SRCTREE}} && pwd)" && '
                'ln -sfn "$_RL_SRC/include/dt-bindings" .dtc_inc/dt-bindings && '
                'ln -sfn "$_RL_SRC/arch/arm/boot/dts" .dtc_inc/arm && '
                'ln -sfn "$_RL_SRC/arch/arm64/boot/dts" .dtc_inc/arm64 && '
                'ln -sfn "$_RL_SRC/arch/riscv/boot/dts" .dtc_inc/riscv'
            )
            cmds_final = [dtc_prep] + cmds_final

        if cwd_rel != ".":
            cmds_final = [f"(cd {shlex.quote(cwd_rel)} && " + " && ".join(cmds_final) + ")"]

        if "PAHOLE_FLAGS" in env_out:
            env_out["PAHOLE_FLAGS"] = re.sub(r'(?:^|\s)-j\d*(?=\s|$)', ' -j1', env_out["PAHOLE_FLAGS"]).strip()
        linux_host = (
            any(tgt.startswith(p) for p in _LINUX_HOST_PREFIXES)
            or tgt in ("Module.symvers",)
            or "tools/objtool/objtool" in joined_cmds
            or (has_btf and tgt in ("vmlinux", "vmlinux.unstripped"))
            or (has_btf_mods and tgt.endswith(".ko"))
        )
        link_elf = any(tgt.startswith(p) for p in _ELF_LINK_PREFIXES)

        nodes[tgt] = {
            "kind": "gen_action",
            "target": tgt,
            "out_rels": out_rels,
            "cmds": cmds_final,
            "env": env_out,
            "raw_deps": raw_deps,
            "linux_host": linux_host,
            "link_host_elf_libs": link_elf,
            "order": order_idx,
            "cwd_rel": cwd_rel,
        }

    # Decouple .vmlinux.export.c from Module.symvers when CONFIG_TRIM_UNUSED_KSYMS != y so building
    # vmlinux/bzImage never waits for loadable .ko modules (matches upstream scripts/Makefile.modpost!).
    if (
        "Module.symvers" in nodes
        and ".vmlinux.export.c" in nodes["Module.symvers"].get("out_rels", [])
        and autoconf_kv.get("CONFIG_TRIM_UNUSED_KSYMS") != "y"
    ):
        mp_nd = nodes["Module.symvers"]
        mp_cmd = next((c for c in mp_nd["cmds"] if "scripts/mod/modpost" in c), "")
        if mp_cmd and "vmlinux.o" in mp_cmd:
            vm_mp_cmd = re.sub(r'\s+-T\s+\S+', "", mp_cmd)
            vm_mp_cmd = re.sub(r'-o\s+Module\.symvers\b', "-o vmlinux.symvers", vm_mp_cmd)
            vm_prep = (
                "if [ -f .vmlinux.objs ]; then "
                "  while IFS= read -r _of; do "
                "    [ -n \"$_of\" ] || continue; "
                "    _d=\"${_of%/*}\"; [ \"$_d\" = \"$_of\" ] && _d=.; _b=\"${_of##*/}\"; "
                "    [ -f \"$_d/.$_b.cmd\" ] || { [ -d \"$_d\" ] || mkdir -p \"$_d\"; printf 'savedcmd_%s := true\\n' \"$_of\" > \"$_d/.$_b.cmd\"; }; "
                "  done < .vmlinux.objs; "
                "fi"
            )
            mp_nd["out_rels"] = [o for o in mp_nd["out_rels"] if o != ".vmlinux.export.c"]
            alias_to_owner.pop(".vmlinux.export.c", None)
            vm_exp_order = mp_nd["order"]
            make_order[".vmlinux.export.c"] = vm_exp_order
            make_order["vmlinux.symvers"] = vm_exp_order
            alias_to_owner["vmlinux.symvers"] = ".vmlinux.export.c"
            nodes[".vmlinux.export.c"] = {
                "kind": "gen_action",
                "target": ".vmlinux.export.c",
                "out_rels": [".vmlinux.export.c", "vmlinux.symvers"],
                "cmds": [vm_prep, vm_mp_cmd],
                "env": dict(mp_nd["env"]),
                "raw_deps": [d for d in mp_nd["raw_deps"] if not d.endswith((".mod", "modules.order"))],
                "linux_host": True,
                "link_host_elf_libs": False,
                "order": vm_exp_order,
                "cwd_rel": ".",
            }

    # Emit a clean, self-contained linux_host action for tools/objtool/objtool whenever enabled
    if os.path.exists(os.path.join(objtree, "tools/objtool/objtool")):
        srcarch = config_meta.get("srcarch", "x86")
        ot_cmd = (
            'ABS_OBJ="$PWD"; ABS_SRC="$(cd {{SRCTREE}} && pwd)"; '
            'mkdir -p "$ABS_OBJ/tools/objtool"; '
            '{{MAKE}} -j4 -C "$ABS_SRC/tools/objtool" O="$ABS_OBJ/tools/objtool" '
            f'srctree="$ABS_SRC" SRCARCH={srcarch} '
            'SHELL="$RL_SHIM_DIR/bash" CONFIG_SHELL="$RL_SHIM_DIR/bash" '
            'HOSTCC=kbuild-hostcc HOSTCXX=kbuild-hostcxx HOSTLD=kbuild-hostld HOSTAR=kbuild-hostar '
            'CC=kbuild-hostcc LD=kbuild-hostld AR=kbuild-hostar '
            'HOSTPKG_CONFIG=kbuild-pkg-config PKG_CONFIG=kbuild-pkg-config AWK=gawk '
            '"$ABS_OBJ/tools/objtool/objtool"'
        )
        make_order["tools/objtool/objtool"] = 0
        nodes["tools/objtool/objtool"] = {
            "kind": "gen_action",
            "target": "tools/objtool/objtool",
            "out_rels": ["tools/objtool/objtool"],
            "cmds": [ot_cmd],
            "env": {},
            "raw_deps": [],
            "linux_host": True,
            "link_host_elf_libs": True,
            "order": 0,
            "cwd_rel": ".",
        }

    # Emit a clean, self-contained linux_host action for tools/bpf/resolve_btfids/resolve_btfids when BTF is enabled
    if os.path.exists(os.path.join(objtree, "tools/bpf/resolve_btfids/resolve_btfids")):
        srcarch = config_meta.get("srcarch", "x86")
        rb_cmd = (
            'ABS_OBJ="$PWD"; ABS_SRC="$(cd {{SRCTREE}} && pwd)"; '
            'mkdir -p "$ABS_OBJ/tools/bpf/resolve_btfids/libbpf"; '
            'python3 "$ABS_SRC/scripts/bpf_doc.py" --header --file "$ABS_SRC/tools/include/uapi/linux/bpf.h" > "$ABS_OBJ/tools/bpf/resolve_btfids/libbpf/bpf_helper_defs.h"; '
            '{{MAKE}} -j4 -C "$ABS_SRC/tools/bpf/resolve_btfids" '
            'OUTPUT="$ABS_OBJ/tools/bpf/resolve_btfids/" '
            f'srctree="$ABS_SRC" SRCARCH={srcarch} '
            'SHELL="$RL_SHIM_DIR/bash" CONFIG_SHELL="$RL_SHIM_DIR/bash" '
            'HOSTCC=kbuild-hostcc HOSTCXX=kbuild-hostcxx HOSTLD=kbuild-hostld HOSTAR=kbuild-hostar '
            'CC=kbuild-hostcc LD=kbuild-hostld AR=kbuild-hostar '
            'HOSTPKG_CONFIG=kbuild-pkg-config PKG_CONFIG=kbuild-pkg-config AWK=gawk all'
        )
        make_order["tools/bpf/resolve_btfids/resolve_btfids"] = 0
        nodes["tools/bpf/resolve_btfids/resolve_btfids"] = {
            "kind": "gen_action",
            "target": "tools/bpf/resolve_btfids/resolve_btfids",
            "out_rels": ["tools/bpf/resolve_btfids/resolve_btfids"],
            "cmds": [rb_cmd],
            "env": {},
            "raw_deps": [],
            "linux_host": True,
            "link_host_elf_libs": True,
            "order": 0,
            "cwd_rel": ".",
        }

    # Build complete set of known generated targets (including grouped secondary outputs & kconfig)
    all_gen_targets: Set[str] = set(nodes.keys()) | set(alias_to_owner.keys()) | set(kconfig_outputs)

    # Scan includes & script file references
    scanner = IncludeScanner(
        srctree = srctree,
        objtree = objtree,
        gen_targets = all_gen_targets,
        make_order = make_order,
        apfs_canon_to_renamed = apfs_canon_to_renamed,
    )

    apfs_renamed_to_canon = {v: k for k, v in (apfs_canon_to_renamed or {}).items()}

    # Populate exact dependencies for every node
    for tgt, node in nodes.items():
        kind = node["kind"]
        if kind == "cc_object":
            src_hdrs, gen_hdrs, src_ib, gen_ib = scanner.scan_compile_unit(
                node["src_tree"], node["src_rel"], node["copts"], tgt
            )
            # Also honor explicit Make prerequisites (e.g., generated .h / .c / .bin)
            for rd in node["raw_deps"]:
                if rd.startswith("obj:"):
                    r = rd[4:]
                    if r != node["src_rel"] and r in all_gen_targets and make_order.get(r, 10**9) < node["order"]:
                        if r.endswith((".bin", ".gz", ".xz", ".zst", ".lz4", ".bz2", ".relocs", ".o")):
                            gen_ib.add(r)
                        else:
                            gen_hdrs.add(r)
                elif rd.startswith("src:"):
                    r = rd[4:]
                    if r != node["src_rel"]:
                        sr = scanner._exists_src(r)
                        if sr:
                            src_hdrs.add(sr)
            # Capture file-bearing compiler flags referencing generated or source files
            # (e.g., -frandomize-layout-seed-file=./scripts/basic/randstruct.seed) as non-prunable incbin_deps!
            for fl in node["copts"]:
                if "=" in fl and fl.startswith("-f"):
                    val = fl.split("=", 1)[1].strip()
                    if val.startswith("{{SRCTREE}}/"):
                        sr = scanner._exists_src(val[len("{{SRCTREE}}/"):])
                        if sr:
                            src_ib.add(sr)
                    elif val and not val.startswith(("/", "{{")):
                        nv = _norm(val)
                        if nv in all_gen_targets and make_order.get(nv, 10**9) < node["order"]:
                            gen_ib.add(nv)
                        else:
                            sr = scanner._exists_src(nv)
                            if sr:
                                src_ib.add(sr)

            # If src is a generated .S/.c (e.g., piggy.S), inherit binary prerequisites of its generator!
            if node["src_tree"] == "obj":
                src_owner = alias_to_owner.get(node["src_rel"], node["src_rel"])
                if src_owner in nodes:
                    for rd in nodes[src_owner].get("raw_deps", []):
                        if rd.startswith("obj:"):
                            r = rd[4:]
                            if r in all_gen_targets and r != node["src_rel"] and make_order.get(r, 10**9) < node["order"]:
                                gen_ib.add(r)

            if node.get("symver_raw_cmd") and node["src_rel"].endswith((".S", ".s")):
                try:
                    sv_toks = shlex.split(node["symver_raw_cmd"])
                except ValueError:
                    sv_toks = node["symver_raw_cmd"].split()
                for c_hdr in ("include/linux/kernel.h", "include/linux/string.h", f"arch/{config_meta.get('srcarch', 'x86')}/include/asm/asm-prototypes.h", "include/asm-generic/asm-prototypes.h"):
                    sr_h = scanner._exists_src(c_hdr)
                    if sr_h:
                        sh2, gh2, _, _ = scanner.scan_compile_unit("src", sr_h, sv_toks, tgt)
                        src_hdrs.update(sh2 | {sr_h})
                        gen_hdrs.update(gh2)
            node["src_hdrs"] = sorted(src_hdrs)
            node["gen_deps"] = sorted(gen_hdrs)
            node["src_incbins"] = sorted(src_ib)
            node["gen_incbins"] = sorted(gen_ib)
            node["config_syms"] = sorted(
                scanner.collect_config_syms(
                    node["src_tree"], node["src_rel"], node["copts"],
                    node["src_hdrs"], node["gen_deps"], node["src_incbins"], node["gen_incbins"],
                )
            )
            apfs_r = {}
            for cand in [node["src_rel"]] + node["src_hdrs"] + node["src_incbins"]:
                if cand in apfs_renamed_to_canon:
                    apfs_r[cand] = apfs_renamed_to_canon[cand]
            node["apfs_restores"] = apfs_r

        elif kind == "rust_crate":
            rs_src, rs_gen = scan_rust_crate_files(scanner, node["src_tree"], node["src_rel"], tgt)
            crate_deps: Set[str] = set()
            for rd in node["raw_deps"]:
                if rd.startswith("obj:"):
                    r = _tokenize_proc_macro_ext(rd[4:])
                    if r != node["src_rel"] and r in all_gen_targets and make_order.get(r, 10**9) < node["order"]:
                        if r.endswith((".rmeta", ".so", ".dylib", ".{{PROC_MACRO_EXT}}", ".json", "rustc_cfg")):
                            crate_deps.add(r)
                        else:
                            rs_gen.add(r)
                elif rd.startswith("src:"):
                    r = rd[4:]
                    if r != node["src_rel"]:
                        sr = scanner._exists_src(r)
                        if sr:
                            rs_src.add(sr)
            # Ensure include/generated/rustc_cfg & rust/target.json & rust/*.rmeta referenced via -L / --extern are deps
            fblob = " ".join(node["rustc_flags"])
            if "rustc_cfg" in fblob:
                crate_deps.add("include/generated/rustc_cfg")
            if "rust/target.json" in fblob and "rust/target.json" in all_gen_targets:
                crate_deps.add("rust/target.json")
            for g in all_gen_targets:
                if g.startswith("rust/") and (g.endswith(".rmeta") or g.endswith(".{{PROC_MACRO_EXT}}")) and make_order.get(g, 10**9) < node["order"]:
                    crate_deps.add(g)
            node["src_deps"] = sorted(rs_src)
            node["gen_deps"] = sorted(rs_gen - crate_deps)
            node["crate_deps"] = sorted(crate_deps)

        elif kind == "archive":
            # Keep only members that exist as generated targets
            node["members"] = [m for m in node["members"] if m in all_gen_targets]

        elif kind == "gen_action":
            src_deps: Set[str] = set()
            gen_deps: Set[str] = set()
            own_outs = set(node["out_rels"])

            for rd in node["raw_deps"]:
                if rd.startswith("src:"):
                    sr = scanner._exists_src(rd[4:])
                    if sr:
                        src_deps.add(sr)
                elif rd.startswith("obj:"):
                    r = rd[4:]
                    if r not in own_outs and r in all_gen_targets and make_order.get(r, 10**9) < node["order"]:
                        gen_deps.add(r)

            # Scan command tokens and env values for referenced srctree & objtree paths
            blob = " ".join(node["cmds"]) + " " + " ".join(node["env"].values())
            for m in re.finditer(r'\{\{SRCTREE\}\}/([^\s\'"&|;()=,:]+)', blob):
                sr = scanner._exists_src(m.group(1))
                if sr:
                    src_deps.add(sr)
            # Scan bare words for objtree generated targets (e.g., ./tools/bpf/resolve_btfids/resolve_btfids, arch/x86/tools/relocs)
            for tok in re.findall(r'[A-Za-z0-9_./+-]+', blob):
                nt = _norm(tok)
                if nt in own_outs:
                    continue
                if nt in all_gen_targets and make_order.get(nt, 10**9) < node["order"]:
                    gen_deps.add(nt)
                elif "/" in nt:
                    sr = scanner._exists_src(nt)
                    if sr:
                        src_deps.add(sr)

            # If recipe invokes scripts/xen-hypercalls.sh, scan its header args with LINUXINCLUDE!
            if any("xen-hypercalls.sh" in c for c in node["cmds"]):
                try:
                    linc_toks = shlex.split(node["env"].get("LINUXINCLUDE", ""))
                except ValueError:
                    linc_toks = node["env"].get("LINUXINCLUDE", "").split()
                for c in node["cmds"]:
                    if "xen-hypercalls.sh" in c:
                        try:
                            xtoks = shlex.split(c)
                        except ValueError:
                            xtoks = c.split()
                        for xt in xtoks:
                            if xt.endswith(".h") and xt.startswith("{{SRCTREE}}/"):
                                sr = scanner._exists_src(xt[len("{{SRCTREE}}/"):])
                                if sr:
                                    sh, gh, sib, gib = scanner.scan_compile_unit("src", sr, linc_toks, tgt)
                                    src_deps.update(sh | sib | {sr})
                                    gen_deps.update(gh | gib)

            # If recipe compiles a C/S file (e.g., hostprogs, bounds.s, asm-offsets.s, vmlinux.lds, vdso, realmode), scan its includes!
            for c in node["cmds"]:
                if "{{CC}}" in c or "{{HOSTCC}}" in c or "{{RUSTC}}" in c or "{{BINDGEN}}" in c or "scripts/dtc/dtc" in c:
                    try:
                        ctoks = shlex.split(c)
                    except ValueError:
                        ctoks = c.split()
                    for ct in ctoks:
                        if ct.endswith(".rs") and ct.startswith("{{SRCTREE}}/"):
                            sr = scanner._exists_src(ct[len("{{SRCTREE}}/"):])
                            if sr:
                                rs_s, rs_g = scan_rust_crate_files(scanner, "src", sr, tgt)
                                src_deps.update(rs_s | {sr})
                                gen_deps.update(rs_g)
                        elif ct.endswith((".c", ".S", ".s", ".lds.S", ".dts", ".dtsi")):
                            if ct.startswith("{{SRCTREE}}/"):
                                sr = scanner._exists_src(ct[len("{{SRCTREE}}/"):])
                                if sr:
                                    sh, gh, sib, gib = scanner.scan_compile_unit("src", sr, ctoks, tgt)
                                    src_deps.update(sh | sib | {sr})
                                    gen_deps.update(gh | gib)
                            elif not ct.startswith("-") and not ct.startswith("/"):
                                nt = _norm(ct)
                                if nt in all_gen_targets and make_order.get(nt, 10**9) < node["order"]:
                                    sh, gh, sib, gib = scanner.scan_compile_unit("obj", nt, ctoks, tgt)
                                    src_deps.update(sh | sib)
                                    gen_deps.update(gh | gib | {nt})

            # Special-case link-vmlinux.sh: needs init/version-timestamp.o (built via sub-make inside
            # link-vmlinux.sh, so its trace order is > vmlinux!) + kallsyms/sorttable/relocs/lds
            srcarch = config_meta.get("srcarch", "x86")
            if tgt in ("vmlinux", "vmlinux.unstripped"):
                if "init/version-timestamp.o" in all_gen_targets:
                    make_order["init/version-timestamp.o"] = min(make_order.get("init/version-timestamp.o", 0), node["order"] - 1)
                for extra_g in (
                    "init/version-timestamp.o",
                    "scripts/kallsyms",
                    "scripts/sorttable",
                    "arch/x86/tools/relocs",
                    "vmlinux.o",
                    "vmlinux.a",
                    ".vmlinux.objs",
                    f"arch/{srcarch}/kernel/vmlinux.lds",
                    ".vmlinux.export.o",
                    f"arch/{srcarch}/include/generated/uapi/asm/bitsperlong.h",
                    f"arch/{srcarch}/include/generated/asm/bitsperlong.h",
                    "tools/bpf/resolve_btfids/resolve_btfids",
                ):
                    if extra_g in all_gen_targets and extra_g not in own_outs and make_order.get(extra_g, 10**9) < node["order"]:
                        gen_deps.add(extra_g)
                # Include headers needed when link-vmlinux.sh compiles .tmp_vmlinux*.kallsyms.S
                for extra_s in (
                    "scripts/link-vmlinux.sh",
                    "scripts/mksysmap",
                    "scripts/file-size.sh",
                    "scripts/Makefile.vmlinux_o",
                    "scripts/Makefile.vmlinux",
                    "scripts/Makefile.build",
                    "scripts/Makefile.host",
                    "scripts/Kbuild.include",
                    "scripts/Makefile.lib",
                    f"arch/{srcarch}/Makefile.postlink",
                    "include/linux/compiler-version.h",
                    "include/linux/kconfig.h",
                    "include/linux/compiler_types.h",
                    "include/asm-generic/bitsperlong.h",
                    "include/uapi/asm-generic/bitsperlong.h",
                    f"arch/{srcarch}/include/uapi/asm/bitsperlong.h",
                    f"arch/{srcarch}/include/asm/bitsperlong.h",
                ):
                    sr = scanner._exists_src(extra_s)
                    if sr:
                        src_deps.add(sr)
                # Also scan kallsyms.S includes via compiler_types.h
                sh, gh, _, _ = scanner.scan_compile_unit(
                    "src", "include/linux/compiler_types.h",
                    [
                        "-I{{SRCTREE}}/include",
                        "-I{{SRCTREE}}/include/uapi",
                        f"-I{{{{SRCTREE}}}}/arch/{srcarch}/include",
                        f"-I{{{{SRCTREE}}}}/arch/{srcarch}/include/uapi",
                        "-I./include/generated",
                        f"-I./arch/{srcarch}/include/generated",
                        f"-I./arch/{srcarch}/include/generated/uapi",
                    ],
                    tgt,
                )
                src_deps.update(sh)
                gen_deps.update(gh)

            # Special-case scripts/dtc/*, scripts/genksyms/*, scripts/gendwarfksyms/*, tools/bpf/resolve_btfids/*, certs/* hostprog sources
            if tgt.startswith("scripts/dtc/"):
                for sf in scanner.src_files:
                    if sf.startswith("scripts/dtc/") and sf.endswith((".h", ".c", ".l", ".y")):
                        src_deps.add(sf)
            if tgt.startswith("scripts/genksyms/"):
                for sf in scanner.src_files:
                    if sf.startswith("scripts/genksyms/") and sf.endswith((".h", ".c", ".l", ".y")):
                        src_deps.add(sf)
            if tgt.startswith("scripts/gendwarfksyms/"):
                for sf in scanner.src_files:
                    if sf.startswith(("scripts/gendwarfksyms/", "scripts/include/")):
                        src_deps.add(sf)
            if tgt.startswith("tools/bpf/resolve_btfids/"):
                for sf in scanner.src_files:
                    if sf.startswith((
                        "tools/bpf/resolve_btfids/",
                        "tools/lib/",
                        "tools/include/",
                        "tools/scripts/",
                        "tools/build/",
                        "tools/arch/",
                        "scripts/include/",
                        "scripts/bpf_doc.py",
                        "include/uapi/linux/bpf",
                        "include/uapi/linux/btf",
                        "include/linux/btf",
                    )):
                        src_deps.add(sf)
            if tgt in ("scripts/sign-file", "certs/extract-cert"):
                for sf in scanner.src_files:
                    if sf.startswith(("scripts/ssl-common.h", "scripts/sign-file.c", "certs/extract-cert.c")):
                        src_deps.add(sf)
            if has_btf_mods and tgt.endswith(".ko"):
                for extra_g in ("vmlinux", "tools/bpf/resolve_btfids/resolve_btfids"):
                    if extra_g in all_gen_targets and extra_g not in own_outs and make_order.get(extra_g, 10**9) < node["order"]:
                        gen_deps.add(extra_g)

            # Special-case tools/objtool: needs all files under tools/objtool, tools/lib/subcmd, tools/arch/x86, tools/include
            if tgt.startswith("tools/objtool/"):
                for sf in scanner.src_files:
                    if sf.startswith(("tools/objtool/", "tools/lib/", "tools/arch/", "tools/include/", "tools/scripts/", "tools/build/", "scripts/include/", "arch/x86/lib/inat.c", "arch/x86/lib/insn.c", "arch/x86/include/asm/inat", "arch/x86/include/asm/insn", "arch/x86/include/asm/orc_types.h", "arch/x86/lib/x86-opcode-map.txt", "arch/x86/tools/gen-insn-attr-x86.awk", "include/linux/objtool_types.h", "include/linux/static_call_types.h", "include/linux/compiler", "include/linux/kconfig.h")):
                        src_deps.add(sf)

            # Special-case scripts/mod/modpost: needs all scripts/mod/* + scripts/include/*
            if tgt.startswith("scripts/mod/"):
                for sf in scanner.src_files:
                    if sf.startswith(("scripts/mod/", "scripts/include/", "include/linux/mod_devicetable.h", "include/linux/license.h", "include/linux/export.h", "include/uapi/linux/elf.h")):
                        src_deps.add(sf)

            # Special-case speakup/makemapdata: reads TOPDIR/SPKDIR headers via env vars
            if tgt == "drivers/accessibility/speakup/mapdata.h":
                for spk_s in (
                    "include/linux/input.h",
                    "include/uapi/linux/input-event-codes.h",
                    "drivers/accessibility/speakup/spk_priv_keyinfo.h",
                ):
                    sr = scanner._exists_src(spk_s)
                    if sr:
                        src_deps.add(sr)

            # Special-case CONFIG_IKHEADERS (kernel/gen_kheaders.sh): archives generated headers under include/ & arch/$SRCARCH/include/
            # (source headers are attached via //<source_repo>//:headers in emit_bazel.py to keep BUILD.bazel compact!)
            if tgt == "kernel/kheaders_data.tar.xz":
                kh_pfxs = ("include/", f"arch/{srcarch}/include/")
                for g in all_gen_targets:
                    if g.startswith(kh_pfxs) and g.endswith(".h") and g not in ("include/generated/utsversion.h", "include/generated/autoconf.h"):
                        if make_order.get(g, 10**9) < node["order"]:
                            gen_deps.add(g)

            if tgt == ".vmlinux.export.c":
                for extra_g in ("vmlinux.o", ".vmlinux.objs", "scripts/mod/modpost"):
                    if extra_g in all_gen_targets and extra_g not in own_outs:
                        gen_deps.add(extra_g)

            # Special-case modpost invocation (Module.symvers): ensure every *.mod & *.o in modules.order is a dep
            if tgt == "Module.symvers":
                for extra_g in ("vmlinux.o", "modules.order", "scripts/mod/modpost"):
                    if extra_g in all_gen_targets and extra_g not in own_outs:
                        gen_deps.add(extra_g)
                for g in all_gen_targets:
                    if g.endswith(".mod") and make_order.get(g, 10**9) < node["order"]:
                        gen_deps.add(g)
                        mo = g[:-4] + ".o"
                        if mo in all_gen_targets:
                            gen_deps.add(mo)

            # Always ensure kconfig outputs are available when autoconf.h/auto.conf referenced
            if "include/generated/autoconf.h" in blob or "autoconf.h" in blob:
                gen_deps.add("include/generated/autoconf.h")
            if "include/config/auto.conf" in blob or tgt in ("include/config/kernel.release", "include/generated/compile.h", "include/generated/utsrelease.h", "vmlinux", "vmlinux.unstripped") or "{{SRCTREE}}/scripts/" in blob:
                gen_deps.add("include/config/auto.conf")
                gen_deps.add("include/generated/autoconf.h")

            # Remove self outputs and keep only strict predecessors
            gen_deps -= own_outs
            gen_deps = {g for g in gen_deps if g in all_gen_targets and make_order.get(g, 10**9) < node["order"]}

            node["src_deps"] = sorted(src_deps)
            node["gen_deps"] = sorted(gen_deps)

    # Identify all in-tree loadable .ko modules, compiled DTBs, and required SDK roots
    in_tree_kos = sorted(t for t in nodes if t.endswith(".ko"))
    in_tree_dtbs = sorted(t for t in nodes if t.endswith((".dtb", ".dtbo")))
    seed_roots = list(root_targets) + in_tree_kos + in_tree_dtbs + [
        "vmlinux",
        "System.map",
        "Module.symvers",
        "include/config/kernel.release",
        "modules.order",
        "modules.builtin",
        "modules.builtin.modinfo",
        "scripts/module.lds",
        "scripts/mod/modpost",
    ]
    for opt in (
        "modules.builtin.ranges",
        "tools/objtool/objtool",
        "tools/bpf/resolve_btfids/resolve_btfids",
        "scripts/genksyms/genksyms",
        "scripts/gendwarfksyms/gendwarfksyms",
        "scripts/sign-file",
        ".module-common.o",
        "scripts/module-common.o",
    ):
        if opt in all_gen_targets:
            seed_roots.append(opt)

    # Backward reachability DFS
    reachable: Set[str] = set()
    stack = [alias_to_owner.get(r, r) for r in seed_roots if alias_to_owner.get(r, r) in nodes]
    while stack:
        cur = stack.pop()
        if cur in reachable or cur not in nodes:
            continue
        reachable.add(cur)
        nd = nodes[cur]
        deps_g: List[str] = []
        if nd["kind"] == "cc_object":
            if nd["src_tree"] == "obj":
                deps_g.append(nd["src_rel"])
            deps_g.extend(nd["gen_deps"])
            deps_g.extend(nd["gen_incbins"])
            if nd.get("objtool_args") is not None and "tools/objtool/objtool" in nodes:
                deps_g.append("tools/objtool/objtool")
        elif nd["kind"] == "rust_crate":
            if nd["src_tree"] == "obj":
                deps_g.append(nd["src_rel"])
            deps_g.extend(nd["gen_deps"])
            deps_g.extend(nd["crate_deps"])
            if nd.get("objtool_args") is not None and "tools/objtool/objtool" in nodes:
                deps_g.append("tools/objtool/objtool")
        elif nd["kind"] == "archive":
            deps_g.extend(nd["members"])
        elif nd["kind"] == "gen_action":
            deps_g.extend(nd["gen_deps"])
        for g in deps_g:
            owner = alias_to_owner.get(g, g)
            if owner in nodes and owner not in reachable:
                stack.append(owner)

    # Extract authentic external module compile/link/objtool flags for kernel_sdk!
    mod_c_flags: List[str] = []
    mod_a_flags: List[str] = []
    mod_ld_flags: List[str] = []
    mod_objtool_flags: List[str] = []
    for t in sorted(reachable):
        nd = nodes[t]
        if nd["kind"] == "cc_object" and "-DMODULE" in nd["copts"]:
            cleaned_f = [
                f for f in nd["copts"]
                if not f.startswith(("-DKBUILD_MODFILE=", "-DKBUILD_BASENAME=", "-DKBUILD_MODNAME=", "-D__KBUILD_MODNAME="))
            ]
            if nd["src_rel"].endswith(".c") and not mod_c_flags:
                mod_c_flags = cleaned_f
                if nd.get("objtool_args"):
                    mod_objtool_flags = list(nd["objtool_args"])
            elif nd["src_rel"].endswith((".S", ".s")) and not mod_a_flags:
                mod_a_flags = cleaned_f
    if not mod_a_flags and mod_c_flags:
        mod_a_flags = [f for f in mod_c_flags if not f.startswith("-std=")] + ["-D__ASSEMBLY__"]

    for t in in_tree_kos:
        nd = nodes[t]
        for c in nd.get("cmds", []):
            if "{{LD}}" in c and "-T" in c:
                try:
                    lt = shlex.split(c)
                except ValueError:
                    continue
                i = 1
                while i < len(lt):
                    f = lt[i]
                    if f in ("-r",):
                        i += 1
                    elif f in ("-o", "-T") and i + 1 < len(lt):
                        i += 2
                    elif f in ("-m", "-z") and i + 1 < len(lt):
                        mod_ld_flags.extend([f, lt[i + 1]])
                        i += 2
                    elif f.startswith("-"):
                        mod_ld_flags.append(f)
                        i += 1
                    else:
                        i += 1
                break
        if mod_ld_flags:
            break

    # Collect minimal generated headers for kernel_sdk
    sdk_gen_headers = sorted(
        t for t in reachable
        if t.startswith(("include/generated/", "include/config/", "arch/")) and t.endswith(".h")
    )

    # Extract exact modpost_flags (-M, -m, -b, -x, etc.) from Module.symvers command line
    modpost_flags: List[str] = ["-M"]
    if "Module.symvers" in nodes:
        for c in nodes["Module.symvers"].get("cmds", []):
            if "scripts/mod/modpost" in c:
                try:
                    mtoks = shlex.split(c)
                except ValueError:
                    mtoks = c.split()
                extracted: List[str] = []
                skip_n = False
                for tok in mtoks:
                    if skip_n:
                        skip_n = False
                        continue
                    if tok in ("-o", "-T", "-i", "-d", "-u"):
                        skip_n = True
                        continue
                    if tok in ("-M", "-m", "-b", "-x", "-a", "-E", "-w", "-N", "-W"):
                        if tok not in extracted:
                            extracted.append(tok)
                if extracted:
                    modpost_flags = extracted
                break

    # Extract deterministic external module pahole flags when CONFIG_DEBUG_INFO_BTF_MODULES=y
    module_btf_flags: List[str] = []
    if has_btf_mods:
        pf = ""
        for vm_t in ("vmlinux.unstripped", "vmlinux"):
            if vm_t in nodes and "PAHOLE_FLAGS" in nodes[vm_t].get("env", {}):
                pf = nodes[vm_t]["env"]["PAHOLE_FLAGS"]
                break
        if pf:
            module_btf_flags = shlex.split(pf)
        else:
            module_btf_flags = ["-j1", "--btf_features=encode_force,var,float,enum64,decl_tag,type_tag,optimized_func,consistent_func,decl_tag_kfuncs"]
        if not any("distilled_base" in x for x in module_btf_flags):
            module_btf_flags.append("--btf_features=distilled_base")

    # Collect reachable cc_object targets that need kernel_symver when CONFIG_MODVERSIONS=y
    symver_targets: List[str] = []
    if modversions_mode:
        mp_order = make_order.get("Module.symvers", 10**9)
        for t in sorted(reachable):
            nd = nodes[t]
            if nd["kind"] == "cc_object" and nd.get("symver_raw_cmd") and make_order.get(t, 10**9) < mp_order:
                nd["symver_mode"] = modversions_mode
                symver_targets.append(t)

    pruned_nodes = {t: nodes[t] for t in sorted(reachable)}
    pruned_aliases = {k: v for k, v in alias_to_owner.items() if v in pruned_nodes}

    return {
        "meta": config_meta,
        "nodes": pruned_nodes,
        "aliases": pruned_aliases,
        "in_tree_kos": in_tree_kos,
        "in_tree_dtbs": in_tree_dtbs,
        "symver_targets": symver_targets,
        "sdk": {
            "module_c_flags": mod_c_flags,
            "module_a_flags": mod_a_flags,
            "module_ld_flags": mod_ld_flags,
            "module_objtool_flags": mod_objtool_flags,
            "modpost_flags": modpost_flags,
            "modversions_mode": modversions_mode,
            "has_genksyms": "scripts/genksyms/genksyms" in pruned_nodes,
            "has_gendwarfksyms": "scripts/gendwarfksyms/gendwarfksyms" in pruned_nodes,
            "has_resolve_btfids": "tools/bpf/resolve_btfids/resolve_btfids" in pruned_nodes,
            "has_sign_file": "scripts/sign-file" in pruned_nodes,
            "module_btf_enabled": has_btf_mods,
            "module_btf_flags": module_btf_flags,
            "generated_headers": sdk_gen_headers,
            "has_objtool": "tools/objtool/objtool" in pruned_nodes,
            "module_common_o_rel": ".module-common.o" if ".module-common.o" in pruned_nodes else ("scripts/module-common.o" if "scripts/module-common.o" in pruned_nodes else ""),
            "rust_target_json": "rust/target.json" if "rust/target.json" in pruned_nodes else "",
            "rust_rmetas": sorted(k for k in (set(pruned_nodes.keys()) | set(pruned_aliases.keys())) if k.startswith("rust/lib") and k.endswith(".rmeta")),
            "rust_proc_macros": sorted(k for k in pruned_nodes if k.startswith("rust/lib") and k.endswith(".{{PROC_MACRO_EXT}}")),
            "rust_generated_rs": sorted(k for k in pruned_nodes if k.startswith("rust/") and k.endswith(".rs")),
            "rust_module_flags": next((list(pruned_nodes[t]["rustc_flags"]) for t in sorted(pruned_nodes) if pruned_nodes[t]["kind"] == "rust_crate" and ("--cfg=MODULE" in pruned_nodes[t]["rustc_flags"] or "MODULE" in " ".join(pruned_nodes[t]["rustc_flags"]))), []),
        },
    }
