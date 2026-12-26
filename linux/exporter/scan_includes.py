"""Memoized static #include / #include_next / .incbin / TRACE_INCLUDE_* / objtree WRAP scanner."""

import os
import posixpath
import re
from typing import Dict, List, Optional, Set, Tuple

_RE_INCLUDE = re.compile(r'^\s*#\s*(include|include_next)\s*([<"])([^>"]+)[>"]', re.MULTILINE)
_RE_INCBIN = re.compile(r'\.(?:incbin|include)\s+"([^"]+)"')
_RE_TRACE_PATH = re.compile(r'^\s*#\s*define\s+TRACE_INCLUDE_PATH\s+(.+)$', re.MULTILINE)
_RE_TRACE_FILE = re.compile(r'^\s*#\s*define\s+TRACE_INCLUDE_FILE\s+(.+)$', re.MULTILINE)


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

        # Cache: abs_path -> (includes: list[(kind, delim, name)], incbins: list[str], trace_hdrs: list[str])
        self._file_cache: Dict[str, Tuple[List[Tuple[str, str, str]], List[str], List[str]]] = {}

    def _parse_file(self, abs_path: str) -> Tuple[List[Tuple[str, str, str]], List[str], List[str]]:
        cached = self._file_cache.get(abs_path)
        if cached is not None:
            return cached
        try:
            with open(abs_path, "rb") as f:
                raw = f.read()
            text = raw.decode("utf-8", errors="ignore")
        except OSError:
            res = ([], [], [])
            self._file_cache[abs_path] = res
            return res

        includes = [(m.group(1), m.group(2), m.group(3)) for m in _RE_INCLUDE.finditer(text)]
        incbins = [m.group(1) for m in _RE_INCBIN.finditer(text)]

        trace_hdrs: List[str] = []
        tp_m = _RE_TRACE_PATH.search(text)
        tf_m = _RE_TRACE_FILE.search(text)
        if tp_m or tf_m:
            tpath = tp_m.group(1).strip().strip('"').strip("'") if tp_m else ""
            tfile = tf_m.group(1).strip().strip('"').strip("'") if tf_m else ""
            # Strip trailing comments
            tpath = tpath.split("/*")[0].split("//")[0].strip().strip('"')
            tfile = tfile.split("/*")[0].split("//")[0].strip().strip('"')
            if tfile:
                if not tfile.endswith(".h"):
                    tfile += ".h"
                if tpath:
                    trace_hdrs.append(f"{tpath}/{tfile}")
                else:
                    trace_hdrs.append(tfile)

        res = (includes, incbins, trace_hdrs)
        self._file_cache[abs_path] = res
        return res

    def _exists_src(self, rel: str) -> Optional[str]:
        rel = _norm(rel)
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
            if fl in ("-I", "-isystem", "-iquote") and i + 1 < len(flags):
                c = classify_dir(flags[i + 1])
                if c:
                    dirs.append(c)
                i += 2
                continue
            if fl.startswith("-I") and len(fl) > 2:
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
        queue: List[Tuple[str, str, int]] = []  # (tree, rel, search_idx_start)

        def enqueue(tree: str, rel: str, idx: int = 0) -> None:
            rel = _norm(rel)
            key = (tree, rel)
            if key in visited:
                return
            visited.add(key)
            queue.append((tree, rel, idx))

        # Seed with main source file
        enqueue(src_tree, src_rel, 0)

        # Seed with -include / -imacros files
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

        # BFS over includes
        while queue:
            cur_tree, cur_rel, cur_idx = queue.pop()
            abs_p = os.path.join(self.srctree if cur_tree == "src" else self.objtree, cur_rel)
            includes, incbins, trace_hdrs = self._parse_file(abs_p)
            cur_dir = posixpath.dirname(cur_rel) or "."

            # Process .incbin / .include directives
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
                    # Try search dirs for assembler .include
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

            # Process TRACE_INCLUDE_* headers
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

            # Process #include and #include_next
            for kind, delim, inc_name in includes:
                if kind == "include" and delim == '"':
                    # Check relative to including file's directory first (both obj & src)
                    local_rel = _norm(f"{cur_dir}/{inc_name}" if cur_dir != "." else inc_name)
                    if cur_tree == "obj" and self._allowed_gen(local_rel, consumer_order):
                        gen_hdrs.add(local_rel)
                        enqueue("obj", local_rel, 0)
                        continue
                    sr_local = self._exists_src(local_rel)
                    if sr_local:
                        src_hdrs.add(sr_local)
                        enqueue("src", sr_local, 0)
                        continue
                    if cur_tree == "src" and self._allowed_gen(local_rel, consumer_order):
                        gen_hdrs.add(local_rel)
                        enqueue("obj", local_rel, 0)
                        continue

                start_i = (cur_idx + 1) if kind == "include_next" else 0
                for idx in range(start_i, len(search_dirs)):
                    stree, sdir = search_dirs[idx]
                    cand = _norm(f"{sdir}/{inc_name}" if sdir != "." else inc_name)
                    if stree == "obj":
                        if self._allowed_gen(cand, consumer_order):
                            gen_hdrs.add(cand)
                            enqueue("obj", cand, idx)
                            break
                        # Some Kbuild -I./foo dirs also exist in srctree when building O=
                        sr_fb = self._exists_src(cand)
                        if sr_fb:
                            src_hdrs.add(sr_fb)
                            enqueue("src", sr_fb, idx)
                            break
                    else:
                        sr = self._exists_src(cand)
                        if sr:
                            src_hdrs.add(sr)
                            enqueue("src", sr, idx)
                            break

        # Never include the unit's own primary source file in hdrs
        if src_tree == "src":
            src_hdrs.discard(_norm(src_rel))
        else:
            gen_hdrs.discard(_norm(src_rel))

        return src_hdrs, gen_hdrs, src_incbins, gen_incbins
