"""Memoized static #include / #include_next / .incbin / DTC /include/ / TRACE_INCLUDE_* scanner."""

import os
import posixpath
import re
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

_RE_INCLUDE = re.compile(r'^\s*#\s*(include|include_next)\s*([<"])([^>"]+)[>"]', re.MULTILINE)
_RE_INCBIN = re.compile(r'\.(?:incbin|include)\s+"([^"]+)"')
_RE_DTC_INCLUDE = re.compile(r'/include/\s*"([^"]+)"')
_RE_MACRO_INCLUDE = re.compile(r'^\s*#\s*include\s+(CONFIG_[A-Z0-9_]+)\b', re.MULTILINE)
_RE_AUTOCONF_STR = re.compile(r'^#define\s+(CONFIG_[A-Z0-9_]+)\s+"([^"]+)"', re.MULTILINE)
_RE_TRACE_PATH = re.compile(r'^\s*#\s*define\s+TRACE_INCLUDE_PATH\s+(.+)$', re.MULTILINE)
_RE_TRACE_FILE = re.compile(r'^\s*#\s*define\s+TRACE_INCLUDE_FILE\s+(.+)$', re.MULTILINE)
_RE_CONFIG_SYM = re.compile(r'(?<![A-Za-z0-9_])CONFIG_([A-Za-z0-9_]+)')


def extract_config_syms_from_text(text: str) -> Set[str]:
    """Exact Linux scripts/basic/fixdep.c CONFIG_* identifier extraction (strips _MODULE)."""
    syms: Set[str] = set()
    for m in _RE_CONFIG_SYM.finditer(text):
        sym = m.group(1)
        if len(sym) > 7 and sym.endswith("_MODULE"):
            sym = sym[:-7]
        if sym:
            syms.add(sym)
    return syms

_DTC_PREFIX_MAP = {
    "dt-bindings": "include/dt-bindings",
    "arc": "arch/arc/boot/dts",
    "arm": "arch/arm/boot/dts",
    "arm64": "arch/arm64/boot/dts",
    "microblaze": "arch/microblaze/boot/dts",
    "mips": "arch/mips/boot/dts",
    "nios2": "arch/nios2/boot/dts",
    "openrisc": "arch/openrisc/boot/dts",
    "powerpc": "arch/powerpc/boot/dts",
    "riscv": "arch/riscv/boot/dts",
    "sh": "arch/sh/boot/dts",
    "xtensa": "arch/xtensa/boot/dts",
}


def _norm(p: str) -> str:
    n = posixpath.normpath(p)
    if n.startswith("./"):
        n = n[2:]
    return n


class IncludeScanner:
    """Scans both srctree and objtree files with memoized directive extraction."""

    def __init__(
        self,
        srctree: str,
        objtree: str,
        gen_targets: Set[str],
        make_order: Dict[str, int],
        apfs_canon_to_renamed: Optional[Dict[str, str]] = None,
    ):
        self.srctree = os.path.abspath(srctree)
        self.objtree = os.path.abspath(objtree)
        self.gen_targets = gen_targets
        self.make_order = make_order
        self.apfs_canon_to_renamed = apfs_canon_to_renamed or {}

        # Index all regular files in srctree once for O(1) existence checks
        self.src_files: Set[str] = set()
        for root, dirs, files in os.walk(self.srctree):
            dirs[:] = [d for d in dirs if d != ".git" and not os.path.islink(os.path.join(root, d))]
            rel_root = os.path.relpath(root, self.srctree)
            if rel_root == ".":
                rel_root = ""
            if rel_root.startswith("scripts/dtc/include-prefixes"):
                dirs[:] = []
                continue
            for fn in files:
                rel = f"{rel_root}/{fn}" if rel_root else fn
                self.src_files.add(rel)

        # Load string-valued CONFIG_* macros from autoconf.h to resolve `#include CONFIG_*` (e.g. ARM uncompress.h)
        self.autoconf_str_macros: Dict[str, str] = {}
        ac_h = os.path.join(self.objtree, "include/generated/autoconf.h")
        if os.path.isfile(ac_h):
            try:
                with open(ac_h, "r", encoding="utf-8", errors="ignore") as f:
                    for m in _RE_AUTOCONF_STR.finditer(f.read()):
                        self.autoconf_str_macros[m.group(1)] = m.group(2)
            except OSError:
                pass

        # Cache: abs_path -> (includes, incbins, trace_hdrs, config_syms)
        self._file_cache: Dict[str, Tuple[List[Tuple[str, str, str]], List[str], List[str], FrozenSet[str]]] = {}
        # Fast (tree, rel) -> (includes, incbins, trace_hdrs, config_syms, cur_dir) cache
        self._tree_cache: Dict[Tuple[str, str], Tuple[List[Tuple[str, str, str]], List[str], List[str], FrozenSet[str], str]] = {}
        # Memoized search-dir & local #include resolution caches (100% exact with consumer_order)
        self._dir_resolve_cache: Dict[Tuple[Tuple[Tuple[str, str], ...], int, str], Tuple[Tuple[str, str, int, int], ...]] = {}
        self._local_resolve_cache: Dict[Tuple[str, str], Tuple[Optional[str], Optional[str], int]] = {}

    def _parse_file(self, abs_path: str) -> Tuple[List[Tuple[str, str, str]], List[str], List[str], FrozenSet[str]]:
        cached = self._file_cache.get(abs_path)
        if cached is not None:
            return cached
        try:
            with open(abs_path, "rb") as f:
                raw = f.read()
            text = raw.decode("utf-8", errors="ignore")
        except OSError:
            res = ([], [], [], frozenset())
            self._file_cache[abs_path] = res
            return res

        includes = [(m.group(1), m.group(2), m.group(3)) for m in _RE_INCLUDE.finditer(text)]
        for m in _RE_DTC_INCLUDE.finditer(text):
            includes.append(("include", '"', m.group(1)))
        if self.autoconf_str_macros:
            for m in _RE_MACRO_INCLUDE.finditer(text):
                val = self.autoconf_str_macros.get(m.group(1))
                if val:
                    includes.append(("include", '"', val))
        incbins = [m.group(1) for m in _RE_INCBIN.finditer(text)]

        trace_hdrs: List[str] = []
        tp_m = _RE_TRACE_PATH.search(text)
        tf_m = _RE_TRACE_FILE.search(text)
        if tp_m or tf_m:
            tpath = tp_m.group(1).strip().strip('"').strip("'") if tp_m else ""
            tfile = tf_m.group(1).strip().strip('"').strip("'") if tf_m else ""
            tpath = tpath.split("/*")[0].split("//")[0].strip().strip('"')
            tfile = tfile.split("/*")[0].split("//")[0].strip().strip('"')
            if tfile:
                if not tfile.endswith(".h"):
                    tfile += ".h"
                if tpath:
                    trace_hdrs.append(f"{tpath}/{tfile}")
                else:
                    trace_hdrs.append(tfile)

        cfg_syms = frozenset() if abs_path.endswith("generated/autoconf.h") else frozenset(extract_config_syms_from_text(text))
        res = (includes, incbins, trace_hdrs, cfg_syms)
        self._file_cache[abs_path] = res
        return res

    def _resolve_dtc_prefix(self, rel: str) -> Optional[str]:
        """Resolves scripts/dtc/include-prefixes/<p>/... or .dtc_inc/<p>/... to real srctree path."""
        for pref in ("scripts/dtc/include-prefixes/", ".dtc_inc/"):
            if rel.startswith(pref):
                rest = rel[len(pref):]
                parts = rest.split("/", 1)
                if len(parts) == 2 and parts[0] in _DTC_PREFIX_MAP:
                    return _norm(_DTC_PREFIX_MAP[parts[0]] + "/" + parts[1])
        return None

    def _exists_src(self, rel: str) -> Optional[str]:
        rel = _norm(rel)
        dtc_mapped = self._resolve_dtc_prefix(rel)
        if dtc_mapped:
            rel = dtc_mapped
        if rel in self.src_files:
            return rel
        renamed = self.apfs_canon_to_renamed.get(rel)
        if renamed and renamed in self.src_files:
            return renamed
        return None

    def _allowed_gen(self, rel: str, consumer_order: int) -> bool:
        rel = _norm(rel)
        if rel not in self.gen_targets:
            return False
        g_ord = self.make_order.get(rel, 10**9)
        return g_ord < consumer_order

    def extract_search_dirs_and_force_includes(
        self, flags: List[str]
    ) -> Tuple[List[Tuple[str, str]], List[str]]:
        """Extracts ordered (tree, rel_dir) include search dirs and -include/-imacros paths."""
        dirs: List[Tuple[str, str]] = []
        force_incs: List[str] = []

        def classify_dir(raw: str) -> Optional[Tuple[str, str]]:
            raw = raw.strip()
            if not raw:
                return None
            if raw in (".dtc_inc", "./.dtc_inc"):
                return ("src", "scripts/dtc/include-prefixes")
            if raw.startswith("{{SRCTREE}}/"):
                return ("src", _norm(raw[len("{{SRCTREE}}/"):]))
            if raw == "{{SRCTREE}}":
                return ("src", ".")
            if raw.startswith("{{OBJTREE}}/"):
                return ("obj", _norm(raw[len("{{OBJTREE}}/"):]))
            if raw in ("{{OBJTREE}}", "."):
                return ("obj", ".")
            if not raw.startswith("/"):
                return ("obj", _norm(raw))
            return None

        i = 0
        while i < len(flags):
            fl = flags[i]
            if fl in ("-I", "-isystem", "-iquote", "-i") and i + 1 < len(flags):
                c = classify_dir(flags[i + 1])
                if c:
                    dirs.append(c)
                i += 2
                continue
            if (fl.startswith("-I") or fl.startswith("-i")) and not fl.startswith(("-isystem", "-iquote", "-include", "-imacros", "-idirafter")) and len(fl) > 2:
                c = classify_dir(fl[2:])
                if c:
                    dirs.append(c)
                i += 1
                continue
            if fl.startswith("-isystem") and len(fl) > 8:
                c = classify_dir(fl[8:])
                if c:
                    dirs.append(c)
                i += 1
                continue
            if fl in ("-include", "-imacros") and i + 1 < len(flags):
                force_incs.append(flags[i + 1])
                i += 2
                continue
            i += 1
        return dirs, force_incs

    def scan_compile_unit(
        self,
        src_tree: str,
        src_rel: str,
        flags: List[str],
        consumer_target: str,
    ) -> Tuple[Set[str], Set[str], Set[str], Set[str]]:
        """Returns (src_hdrs, gen_hdrs, src_incbins, gen_incbins) for a single compile unit."""
        consumer_order = self.make_order.get(consumer_target, 10**9)
        search_dirs, force_incs = self.extract_search_dirs_and_force_includes(flags)

        src_hdrs: Set[str] = set()
        gen_hdrs: Set[str] = set()
        src_incbins: Set[str] = set()
        gen_incbins: Set[str] = set()

        visited: Set[Tuple[str, str]] = set()
        queue: List[Tuple[str, str, int]] = []

        def enqueue(tree: str, rel: str, idx: int = 0) -> None:
            rel = _norm(rel)
            key = (tree, rel)
            if key in visited:
                return
            visited.add(key)
            queue.append((tree, rel, idx))

        enqueue(src_tree, src_rel, 0)

        for fi in force_incs:
            if fi.startswith("{{SRCTREE}}/"):
                r = self._exists_src(fi[len("{{SRCTREE}}/"):])
                if r:
                    src_hdrs.add(r)
                    enqueue("src", r, 0)
            elif fi.startswith("{{OBJTREE}}/"):
                r = _norm(fi[len("{{OBJTREE}}/"):])
                if self._allowed_gen(r, consumer_order):
                    gen_hdrs.add(r)
                    enqueue("obj", r, 0)
            elif not fi.startswith("/"):
                r = _norm(fi)
                if self._allowed_gen(r, consumer_order):
                    gen_hdrs.add(r)
                    enqueue("obj", r, 0)
                else:
                    sr = self._exists_src(r)
                    if sr:
                        src_hdrs.add(sr)
                        enqueue("src", sr, 0)

        sd_tuple = tuple(search_dirs)
        tree_cache = self._tree_cache
        local_cache = self._local_resolve_cache
        dir_cache = self._dir_resolve_cache
        srctree_p = self.srctree
        objtree_p = self.objtree
        gen_targets = self.gen_targets
        make_order = self.make_order

        while queue:
            cur_tree, cur_rel, cur_idx = queue.pop()
            tkey = (cur_tree, cur_rel)
            tc = tree_cache.get(tkey)
            if tc is None:
                abs_p = os.path.join(srctree_p if cur_tree == "src" else objtree_p, cur_rel)
                inc_l, ib_l, th_l, cs_f = self._parse_file(abs_p)
                cd = posixpath.dirname(cur_rel) or "."
                tc = (inc_l, ib_l, th_l, cs_f, cd)
                tree_cache[tkey] = tc
            includes, incbins, trace_hdrs, _, cur_dir = tc

            if incbins:
                for ib in incbins:
                    cand_rels = [_norm(ib)]
                    if cur_dir != ".":
                        cand_rels.append(_norm(f"{cur_dir}/{ib}"))
                    matched = False
                    for cr in cand_rels:
                        if self._allowed_gen(cr, consumer_order):
                            gen_incbins.add(cr)
                            if cr.endswith((".S", ".s", ".h", ".c")):
                                enqueue("obj", cr, 0)
                            matched = True
                            break
                        sr = self._exists_src(cr)
                        if sr:
                            src_incbins.add(sr)
                            if sr.endswith((".S", ".s", ".h", ".c")):
                                enqueue("src", sr, 0)
                            matched = True
                            break
                    if not matched:
                        for stree, sdir in search_dirs:
                            cr = _norm(f"{sdir}/{ib}" if sdir != "." else ib)
                            if stree == "obj" and self._allowed_gen(cr, consumer_order):
                                gen_incbins.add(cr)
                                enqueue("obj", cr, 0)
                                break
                            if stree == "src":
                                sr = self._exists_src(cr)
                                if sr:
                                    src_incbins.add(sr)
                                    enqueue("src", sr, 0)
                                    break

            if trace_hdrs:
                for th in trace_hdrs:
                    cand_list = []
                    if cur_dir != ".":
                        cand_list.append(("src", _norm(f"{cur_dir}/{th}")))
                    for stree, sdir in search_dirs:
                        cand_list.append((stree, _norm(f"{sdir}/{th}" if sdir != "." else th)))
                    for stree, cr in cand_list:
                        if stree == "obj" and self._allowed_gen(cr, consumer_order):
                            gen_hdrs.add(cr)
                            enqueue("obj", cr, 0)
                        elif stree == "src":
                            sr = self._exists_src(cr)
                            if sr:
                                src_hdrs.add(sr)
                                enqueue("src", sr, 0)

            for kind, delim, inc_name in includes:
                if kind == "include" and delim == '"':
                    lkey = (cur_dir, inc_name)
                    lres = local_cache.get(lkey)
                    if lres is None:
                        local_rel = _norm(f"{cur_dir}/{inc_name}" if cur_dir != "." else inc_name)
                        sr_l = self._exists_src(local_rel)
                        g_rel = local_rel if local_rel in gen_targets else None
                        g_ord = make_order.get(local_rel, 10**9) if g_rel is not None else 10**9
                        lres = (sr_l, g_rel, g_ord)
                        local_cache[lkey] = lres
                    sr_local, g_rel, g_ord = lres
                    if cur_tree == "obj" and g_rel is not None and g_ord < consumer_order:
                        gen_hdrs.add(g_rel)
                        if ("obj", g_rel) not in visited:
                            visited.add(("obj", g_rel))
                            queue.append(("obj", g_rel, 0))
                        continue
                    if sr_local is not None:
                        src_hdrs.add(sr_local)
                        if ("src", sr_local) not in visited:
                            visited.add(("src", sr_local))
                            queue.append(("src", sr_local, 0))
                        continue
                    if cur_tree == "src" and g_rel is not None and g_ord < consumer_order:
                        gen_hdrs.add(g_rel)
                        if ("obj", g_rel) not in visited:
                            visited.add(("obj", g_rel))
                            queue.append(("obj", g_rel, 0))
                        continue

                start_i = (cur_idx + 1) if kind == "include_next" else 0
                dkey = (sd_tuple, start_i, inc_name)
                cands = dir_cache.get(dkey)
                if cands is None:
                    built: List[Tuple[str, str, int, int]] = []
                    for idx in range(start_i, len(sd_tuple)):
                        stree, sdir = sd_tuple[idx]
                        cand = _norm(f"{sdir}/{inc_name}" if sdir != "." else inc_name)
                        if stree == "obj":
                            if cand in gen_targets:
                                built.append(("obj", cand, idx, make_order.get(cand, 10**9)))
                            sr_fb = self._exists_src(cand)
                            if sr_fb is not None:
                                built.append(("src", sr_fb, idx, -1))
                                break
                        else:
                            sr = self._exists_src(cand)
                            if sr is not None:
                                built.append(("src", sr, idx, -1))
                                break
                    cands = tuple(built)
                    dir_cache[dkey] = cands

                for stree, rel_hit, idx_hit, req_ord in cands:
                    if req_ord < consumer_order:
                        if stree == "obj":
                            gen_hdrs.add(rel_hit)
                        else:
                            src_hdrs.add(rel_hit)
                        vkey = (stree, rel_hit)
                        if vkey not in visited:
                            visited.add(vkey)
                            queue.append((stree, rel_hit, idx_hit))
                        break

        if src_tree == "src":
            src_hdrs.discard(_norm(src_rel))
        else:
            gen_hdrs.discard(_norm(src_rel))

        return src_hdrs, gen_hdrs, src_incbins, gen_incbins

    def _get_tree_cfg_syms(self, tree: str, rel: str) -> FrozenSet[str]:
        tkey = (tree, rel)
        tc = self._tree_cache.get(tkey)
        if tc is not None:
            return tc[3]
        abs_p = os.path.join(self.srctree if tree == "src" else self.objtree, rel)
        inc_l, ib_l, th_l, cs_f = self._parse_file(abs_p)
        cd = posixpath.dirname(rel) or "."
        self._tree_cache[tkey] = (inc_l, ib_l, th_l, cs_f, cd)
        return cs_f

    def collect_config_syms(
        self,
        src_tree: str,
        src_rel: str,
        flags: List[str],
        src_hdrs: List[str],
        gen_hdrs: List[str],
        src_incbins: List[str],
        gen_incbins: List[str],
    ) -> Set[str]:
        """Returns union of all fixdep CONFIG_* symbols referenced by src, headers, incbins, and flags."""
        syms: Set[str] = set()
        for fl in flags:
            if "CONFIG_" in fl:
                syms.update(extract_config_syms_from_text(fl))
        get_cs = self._get_tree_cfg_syms
        syms.update(get_cs(src_tree, src_rel))
        for h in src_hdrs:
            syms.update(get_cs("src", h))
        for h in gen_hdrs:
            if not h.endswith("generated/autoconf.h"):
                syms.update(get_cs("obj", h))
        for ib in src_incbins:
            if ib.endswith((".S", ".s", ".h", ".c")):
                syms.update(get_cs("src", ib))
        for ib in gen_incbins:
            if ib.endswith((".S", ".s", ".h", ".c")) and not ib.endswith("generated/autoconf.h"):
                syms.update(get_cs("obj", ib))
        return syms


_RE_RUST_MOD = re.compile(r'(?:#\s*\[\s*path\s*=\s*"([^"]+)"\s*\]\s*)?(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z0-9_]+)\s*;')
_RE_RUST_INC_LIT = re.compile(r'\binclude(?:_str|_bytes)?!\s*\(\s*"([^"]+)"\s*\)')
_RE_RUST_INC_OBJ = re.compile(r'\binclude(?:_str|_bytes)?!\s*\(\s*concat!\s*\(\s*env!\s*\(\s*"OBJTREE"\s*\)\s*,\s*"([^"]+)"\s*\)\s*\)')


def scan_rust_crate_files(
    scanner: "IncludeScanner",
    src_tree: str,
    src_rel: str,
    consumer_target: str,
) -> Tuple[Set[str], Set[str]]:
    """Recursively scans Rust `mod foo;`, `#[path = "..."]`, and `include!`/`include_str!`/`OBJTREE` files."""
    consumer_order = scanner.make_order.get(consumer_target, 10**9)
    src_deps: Set[str] = set()
    gen_deps: Set[str] = set()
    visited: Set[Tuple[str, str]] = set()
    stack: List[Tuple[str, str]] = [(src_tree, _norm(src_rel))]

    while stack:
        tree, rel = stack.pop()
        if (tree, rel) in visited:
            continue
        visited.add((tree, rel))
        abs_p = os.path.join(scanner.srctree if tree == "src" else scanner.objtree, rel)
        try:
            with open(abs_p, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except OSError:
            continue

        cur_dir = posixpath.dirname(rel) or "."
        base = posixpath.basename(rel)
        mod_stem = base[:-3] if base.endswith(".rs") else base

        # 1. `include!(concat!(env!("OBJTREE"), "/rust/..."))`
        for m in _RE_RUST_INC_OBJ.finditer(text):
            g_rel = _norm(m.group(1).lstrip("/"))
            if scanner._allowed_gen(g_rel, consumer_order):
                gen_deps.add(g_rel)
                if g_rel.endswith(".rs"):
                    stack.append(("obj", g_rel))

        # 2. `include!("...")`, `include_str!("...")`, `include_bytes!("...")`
        for m in _RE_RUST_INC_LIT.finditer(text):
            inc = m.group(1)
            cand = _norm(f"{cur_dir}/{inc}" if cur_dir != "." else inc)
            if scanner._allowed_gen(cand, consumer_order):
                gen_deps.add(cand)
                if cand.endswith(".rs"):
                    stack.append(("obj", cand))
            else:
                sr = scanner._exists_src(cand)
                if sr:
                    src_deps.add(sr)
                    if sr.endswith(".rs"):
                        stack.append(("src", sr))

        # 3. `mod foo;` and `#[path = "..."] mod foo;`
        for m in _RE_RUST_MOD.finditer(text):
            explicit_path, mod_name = m.group(1), m.group(2)
            cands = []
            if explicit_path:
                cands.append(_norm(f"{cur_dir}/{explicit_path}" if cur_dir != "." else explicit_path))
            else:
                if base in ("lib.rs", "mod.rs", "main.rs"):
                    cands.append(_norm(f"{cur_dir}/{mod_name}.rs" if cur_dir != "." else f"{mod_name}.rs"))
                    cands.append(_norm(f"{cur_dir}/{mod_name}/mod.rs" if cur_dir != "." else f"{mod_name}/mod.rs"))
                else:
                    cands.append(_norm(f"{cur_dir}/{mod_stem}/{mod_name}.rs" if cur_dir != "." else f"{mod_stem}/{mod_name}.rs"))
                    cands.append(_norm(f"{cur_dir}/{mod_stem}/{mod_name}/mod.rs" if cur_dir != "." else f"{mod_stem}/{mod_name}/mod.rs"))
                    cands.append(_norm(f"{cur_dir}/{mod_name}.rs" if cur_dir != "." else f"{mod_name}.rs"))
            for c in cands:
                if scanner._allowed_gen(c, consumer_order):
                    gen_deps.add(c)
                    stack.append(("obj", c))
                    break
                sr = scanner._exists_src(c)
                if sr:
                    src_deps.add(sr)
                    stack.append(("src", sr))
                    break

    if src_tree == "src":
        src_deps.discard(_norm(src_rel))
    else:
        gen_deps.discard(_norm(src_rel))
    return src_deps, gen_deps
