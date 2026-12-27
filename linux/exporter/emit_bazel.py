"""Lossless multi-config / multi-compiler unified Bazel static graph emitter."""

import hashlib
import json
import posixpath
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

_KCONFIG_OUTPUT_GROUPS = {
    ".config": "config",
    "include/config/auto.conf": "auto_conf",
    "include/config/auto.conf.cmd": "auto_conf_cmd",
    "include/generated/autoconf.h": "autoconf_h",
    "include/generated/rustc_cfg": "rustc_cfg",
}


def sanitize_target_name(rel: str) -> str:
    """Deterministic, collision-free Bazel target name for an objtree relative path."""
    s = rel.replace("/", "__")
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", s)
    # Never collide with raw filenames or public contract names
    return "t__" + s


def _is_global_include_flag(fl: str) -> bool:
    """True for global kernel -I dirs (include, arch/*/include); False for per-subsystem -Idrivers/... etc."""
    if not fl.startswith("-I") or len(fl) <= 2:
        return True
    p = fl[2:]
    if p in ("include", "./include", "{{SRCTREE}}/include", "{{OBJTREE}}/include"):
        return True
    return (
        p.startswith(("{{SRCTREE}}/include/", "{{SRCTREE}}/arch/", "./include/", "./arch/", "include/", "arch/"))
        and "/include" in p
    )


def _split_kbuild_per_file_defines(copts: List[str]) -> Tuple[Tuple[str, ...], List[str]]:
    """Factors per-TU -DKBUILD_*/__KBUILD_MODNAME and order-safe local -I flags for compact FLAG_GROUPS."""
    # Verify no global -I (or two-token -I) follows a local -I so moving local -I to extra preserves exact search order.
    seen_local_i = False
    order_safe_i = True
    for fl in copts:
        if fl == "-I":
            if seen_local_i:
                order_safe_i = False
                break
        elif fl.startswith("-I") and len(fl) > 2:
            if not _is_global_include_flag(fl):
                seen_local_i = True
            elif seen_local_i:
                order_safe_i = False
                break

    base = []
    extra = []
    for f in copts:
        if f.startswith(("-DKBUILD_MODFILE=", "-DKBUILD_BASENAME=", "-DKBUILD_MODNAME=", "-D__KBUILD_MODNAME=")):
            extra.append(f)
        elif order_safe_i and f.startswith("-I") and len(f) > 2 and not _is_global_include_flag(f):
            extra.append(f)
        else:
            base.append(f)
    return tuple(base), extra


def _config_setting_key(meta: Dict[str, Any]) -> Tuple[str, str]:
    """Returns (compiler_name, variant) pair for a config IR."""
    return (meta.get("compiler", "clang"), meta.get("variant", "base"))


def _emit_select_expr(per_cfg_expr: Dict[str, str], cfg_metas: Dict[str, Dict[str, Any]], single_cfg: bool) -> str:
    """Emits a clean Starlark expression (plain expr if identical across configs, else select())."""
    unique_vals = set(per_cfg_expr.values())
    if single_cfg or len(unique_vals) == 1:
        return next(iter(per_cfg_expr.values()))

    lines = ["select({"]
    for cname, expr in sorted(per_cfg_expr.items()):
        cs_label = cfg_metas[cname]["config_setting"]
        lines.append(f'        "{cs_label}": {expr},')
    lines.append("    })")
    return "\n".join(lines)


def _format_list(items: List[str], indent: str = "    ", compact: bool = False) -> str:
    if not items:
        return "[]"
    if compact:
        if len(items) <= 6:
            return "[" + ", ".join(f'"{x}"' for x in items) + "]"
        lines: List[str] = ["["]
        cur = indent + "    "
        for x in items:
            tok = f'"{x}", '
            if len(cur) + len(tok) > 160 and cur.strip():
                lines.append(cur.rstrip())
                cur = indent + "    " + tok
            else:
                cur += tok
        if cur.strip():
            lines.append(cur.rstrip())
        lines.append(indent + "]")
        return "\n".join(lines)
    inner = "".join(f'{indent}    "{x}",\n' for x in items)
    return f"[\n{inner}{indent}]"


def _format_dict(d: Dict[str, str], indent: str = "    ") -> str:
    if not d:
        return "{}"
    inner = "".join(
        f'{indent}    "{k}": "{v.replace(chr(92), chr(92)*2).replace(chr(34), chr(92)+chr(34))}",\n'
        for k, v in sorted(d.items())
    )
    return f"{{\n{inner}{indent}}}"


def emit_unified_package(
    irs: Dict[str, Dict[str, Any]],
    source_repo: str,
    sync_label: str,
    split_kconfig: bool = True,
    max_config_groups: int = 4096,
    repo_mode: bool = False,
    compact_threshold: int = 2000,
) -> Tuple[str, str]:
    """Merges 1..N config IRs into deterministic (BUILD.bazel, graph_data.bzl) contents."""
    cfg_names = sorted(irs.keys())
    single_cfg = len(cfg_names) == 1
    first_ir = irs[cfg_names[0]]
    first_meta = first_ir["meta"]

    # Determine config_settings needed for multi-config select()
    _CPU_CV = {
        "x86": "@platforms//cpu:x86_64",
        "arm64": "@platforms//cpu:aarch64",
        "arm": "@platforms//cpu:armv7",
        "riscv": "@platforms//cpu:riscv64",
    }
    multi_arch = len({irs[c]["meta"].get("srcarch", "x86") for c in cfg_names}) > 1
    cfg_metas: Dict[str, Dict[str, Any]] = {}
    config_setting_defs: List[str] = []
    for cname in cfg_names:
        m = irs[cname]["meta"]
        comp = m.get("compiler", "clang")
        var = m.get("variant", "base")
        cs_name = f"_cfg_{re.sub(r'[^a-zA-Z0-9_]', '_', cname)}"
        cfg_metas[cname] = dict(m, config_setting=f":{cs_name}")
        if not single_cfg:
            comp_cv = "@rules_linux//config:compiler_clang" if comp == "clang" else "@rules_linux//config:compiler_gcc"
            cvs = [comp_cv]
            if multi_arch:
                cvs.append(_CPU_CV.get(m.get("srcarch", "x86"), "@platforms//cpu:x86_64"))
            cvs_s = ", ".join(f'"{x}"' for x in cvs)
            config_setting_defs.append(
                f'config_setting(\n'
                f'    name = "{cs_name}",\n'
                f'    constraint_values = [{cvs_s}],\n'
                f'    flag_values = {{"@rules_linux//config:variant": "{var}"}},\n'
                f')\n'
            )

    # Collect union of all target names & secondary grouped aliases across all configs
    all_targets: Set[str] = set()
    all_aliases: Dict[str, str] = {}
    for cname in cfg_names:
        ir = irs[cname]
        all_targets.update(ir["nodes"].keys())
        for sec, owner in ir["aliases"].items():
            all_aliases[sec] = owner

    # Precompute target label lookup for any objtree path
    def obj_dep_label(rel: str) -> str:
        if rel in _KCONFIG_OUTPUT_GROUPS:
            return f":_kconfig_{_KCONFIG_OUTPUT_GROUPS[rel]}"
        if rel in all_aliases:
            return f":{sanitize_target_name(rel)}"
        return f":{sanitize_target_name(rel)}"

    src_repo_pfx = source_repo if source_repo.startswith("@") else f"@{source_repo}"

    def src_label(rel: str) -> str:
        return f"{src_repo_pfx}//:{rel}"

    # -----------------------------------------------------------------------
    # Lossless Factoring 1: FLAG_GROUPS (base copts without per-TU KBUILD_MOD*)
    # -----------------------------------------------------------------------
    flag_group_to_id: Dict[Tuple[str, ...], str] = {}
    flag_groups: Dict[str, List[str]] = {}

    def intern_flag_group(base: Tuple[str, ...]) -> str:
        gid = flag_group_to_id.get(base)
        if gid is None:
            gid = f"fg_{len(flag_groups):04d}"
            flag_group_to_id[base] = gid
            flag_groups[gid] = list(base)
        return gid

    # -----------------------------------------------------------------------
    # Lossless Factoring 2: HDR_GROUPS (shared header filegroups by frequency clustering)
    # -----------------------------------------------------------------------
    # First count header frequency across all cc_object nodes to build high-reuse bundles
    hdr_freq: Counter = Counter()
    all_cc_hdr_sets: List[Set[str]] = []
    for cname in cfg_names:
        for t, nd in irs[cname]["nodes"].items():
            if nd["kind"] == "cc_object":
                hs = set(nd["src_hdrs"])
                all_cc_hdr_sets.append(hs)
                for h in hs:
                    hdr_freq[h] += 1

    n_cc = len(all_cc_hdr_sets)
    max_cc_per_cfg = max(
        (sum(1 for nd in irs[c]["nodes"].values() if nd["kind"] == "cc_object") for c in cfg_names),
        default=0,
    )
    compact_mode = max_cc_per_cfg > compact_threshold

    hdr_groups: Dict[str, List[str]] = {}
    hdr_to_group: Dict[str, str] = {}
    exact_hdr_groups = not compact_mode
    if exact_hdr_groups:
        # Exact TU-equivalence classes for small/medium kernels (100% lossless recon == hset)
        tu_occ: Dict[str, List[int]] = {}
        for idx, hs in enumerate(all_cc_hdr_sets):
            for h in hs:
                tu_occ.setdefault(h, []).append(idx)
        sig_to_hdrs: Dict[Tuple[int, ...], List[str]] = {}
        for h, idxs in sorted(tu_occ.items()):
            sig_to_hdrs.setdefault(tuple(idxs), []).append(h)
        for sig, hlist in sorted(sig_to_hdrs.items(), key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0])):
            if len(hlist) >= 2 and len(sig) >= 2:
                gid = f"hg_{len(hdr_groups):04d}"
                hdr_groups[gid] = sorted(hlist)
                for h in hlist:
                    hdr_to_group[h] = gid
    else:
        # Adaptive frequency-sorted directory shards (<= 64 headers/shard) for large kernels (defconfig/allyes/allmod):
        # cuts BUILD.bazel & Skyframe edges ~40x while kbuild_cc_runner's unused_inputs_list prunes unused headers!
        dir_to_hdrs: Dict[str, List[str]] = {}
        for h, cnt in hdr_freq.items():
            if cnt >= 2:
                d = posixpath.dirname(h) or "."
                dir_to_hdrs.setdefault(d, []).append(h)
        for d in sorted(dir_to_hdrs.keys()):
            hlist = sorted(dir_to_hdrs[d], key=lambda x: (-hdr_freq[x], x))
            for i in range(0, len(hlist), 256):
                chunk = hlist[i : i + 256]
                if len(chunk) >= 2:
                    gid = f"hg_{len(hdr_groups):04d}"
                    hdr_groups[gid] = sorted(chunk)
                    for h in chunk:
                        hdr_to_group[h] = gid

    def factor_hdrs(hset_list: List[str]) -> Tuple[List[str], List[str]]:
        """Returns (group_labels, direct_src_labels) covering hset_list."""
        hset = set(hset_list)
        used_groups: Set[str] = set()
        direct: List[str] = []
        for h in sorted(hset):
            g = hdr_to_group.get(h)
            if g is not None:
                used_groups.add(g)
            else:
                direct.append(h)
        recon = set(direct)
        for g in used_groups:
            recon.update(hdr_groups[g])
        if exact_hdr_groups:
            assert recon == hset, f"Lossless HDR_GROUP reconstruction failed: diff={recon ^ hset}"
        else:
            assert hset.issubset(recon), f"HDR_GROUP missing headers: {hset - recon}"
        return [f":_{g}" for g in sorted(used_groups, key=lambda g: (hdr_groups[g][0], g))], [src_label(h) for h in direct]

    # -----------------------------------------------------------------------
    # Lossless Factoring 3: CONFIG_GROUPS (fixdep-style per-symbol autoconf.h split)
    # -----------------------------------------------------------------------
    config_groups: Dict[str, List[str]] = {}
    sym_to_cgroup: Dict[str, str] = {}
    config_bundles: Dict[str, List[str]] = {}
    cg_to_bundle: Dict[str, str] = {}
    exact_config_groups = True
    eff_max_config_groups = min(max_config_groups, 256) if (compact_mode and len(cfg_names) == 1) else max_config_groups
    if split_kconfig:
        sym_occ: Dict[str, List[int]] = {}
        tu_idx = 0
        for cname in cfg_names:
            for t in sorted(irs[cname]["nodes"].keys()):
                nd = irs[cname]["nodes"][t]
                if nd["kind"] == "cc_object" and "include/generated/autoconf.h" in nd.get("gen_deps", []):
                    for sym in nd.get("config_syms", []):
                        sym_occ.setdefault(sym, []).append(tu_idx)
                    tu_idx += 1
        sig_to_syms: Dict[Tuple[int, ...], List[str]] = {}
        for sym, idxs in sorted(sym_occ.items()):
            sig_to_syms.setdefault(tuple(idxs), []).append(sym)
        ordered_cclasses = sorted(
            sig_to_syms.items(),
            key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0]),
        )
        if len(ordered_cclasses) <= eff_max_config_groups:
            for _sig, slist in ordered_cclasses:
                gid = f"cg_{len(config_groups):04d}"
                config_groups[gid] = sorted(slist)
                for sym in slist:
                    sym_to_cgroup[sym] = gid
        else:
            exact_config_groups = False
            tail_target = 128 if compact_mode else 256
            exact_limit = max(1, eff_max_config_groups - tail_target)
            tail_buckets = max(1, eff_max_config_groups - exact_limit)
            for _sig, slist in ordered_cclasses[:exact_limit]:
                gid = f"cg_{len(config_groups):04d}"
                config_groups[gid] = sorted(slist)
                for sym in slist:
                    sym_to_cgroup[sym] = gid
            bucket_lists: Dict[int, List[str]] = {}
            for _sig, slist in ordered_cclasses[exact_limit:]:
                for sym in slist:
                    b = int(hashlib.sha256(sym.encode("utf-8")).hexdigest()[:8], 16) % tail_buckets
                    bucket_lists.setdefault(b, []).append(sym)
            for b in sorted(bucket_lists.keys()):
                gid = f"cg_{len(config_groups):04d}"
                slist = sorted(bucket_lists[b])
                config_groups[gid] = slist
                for sym in slist:
                    sym_to_cgroup[sym] = gid

        # For large kernels, group the fine-grained _cg_xxxx targets into ~16 _cb_xx filegroups so
        # BUILD.bazel stays tiny while kbuild_cc_runner still receives & fixdep-prunes individual .h files!
        if compact_mode and len(cfg_names) == 1 and len(config_groups) > 16:
            cg_keys = sorted(config_groups.keys())
            bsize = max(2, (len(cg_keys) + 15) // 16)
            for i in range(0, len(cg_keys), bsize):
                chunk = cg_keys[i : i + bsize]
                bid = f"cb_{len(config_bundles):02d}"
                config_bundles[bid] = [f":_{g}" for g in chunk]
                for g in chunk:
                    cg_to_bundle[g] = bid

    use_split_kconfig = bool(split_kconfig and config_groups)
    use_config_bundles = bool(use_split_kconfig and config_bundles)

    def factor_configs(syms_list: List[str]) -> List[str]:
        """Returns sorted CONFIG_GROUPS (or CONFIG_BUNDLES) labels covering syms_list."""
        symset = set(syms_list)
        used_cgs = sorted({sym_to_cgroup[s] for s in symset if s in sym_to_cgroup})
        recon: Set[str] = set()
        for g in used_cgs:
            recon.update(config_groups[g])
        if exact_config_groups:
            assert recon == symset, f"Lossless CONFIG_GROUP reconstruction failed: diff={recon ^ symset}"
        else:
            assert symset.issubset(recon), f"CONFIG_GROUP missing symbols: {symset - recon}"
        if use_config_bundles:
            used_cbs = sorted({cg_to_bundle[g] for g in used_cgs})
            if len(used_cbs) == len(config_bundles):
                return [":__preamble", ":_cb_all"]
            return [":__preamble"] + [f":_{b}" for b in used_cbs]
        return [":__preamble"] + [f":_{g}" for g in used_cgs]

    # -----------------------------------------------------------------------
    # Lossless Factoring 4: GEN_DEP_GROUPS (exact equivalence classes of cc_object gen_deps)
    # -----------------------------------------------------------------------
    gd_occ: Dict[str, List[int]] = {}
    gd_tu_idx = 0
    for cname in cfg_names:
        for t in sorted(irs[cname]["nodes"].keys()):
            nd = irs[cname]["nodes"][t]
            if nd["kind"] == "cc_object":
                gds = [g for g in nd.get("gen_deps", []) if not (use_split_kconfig and g == "include/generated/autoconf.h")]
                for g in set(gds):
                    gd_occ.setdefault(g, []).append(gd_tu_idx)
                gd_tu_idx += 1
    gen_dep_groups: Dict[str, List[str]] = {}
    gdep_to_group: Dict[str, str] = {}
    exact_gen_dep_groups = not compact_mode
    if exact_gen_dep_groups:
        sig_to_gdeps: Dict[Tuple[int, ...], List[str]] = {}
        for g, idxs in sorted(gd_occ.items()):
            sig_to_gdeps.setdefault(tuple(idxs), []).append(g)
        for sig, glist in sorted(sig_to_gdeps.items(), key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0])):
            if len(glist) >= 2 and len(sig) >= 2:
                gid = f"gg_{len(gen_dep_groups):04d}"
                gen_dep_groups[gid] = sorted(glist)
                for g in glist:
                    gdep_to_group[g] = gid
    else:
        # Cycle-proof compact GEN_DEP_GROUPS:
        # 1) Pure prepare headers (under include/generated/ or arch/*/include/generated/, with zero cc_object ancestors
        #    and referenced by >= 2 TUs) merge into one tiny shared :_gg_0000 filegroup (mathematically cycle-free!).
        # 2) All remaining generated headers use exact TU-equivalence classes (also 100% cycle-free!).
        def _has_cc_ancestor(g_rel: str) -> bool:
            for cname in cfg_names:
                ir = irs[cname]
                owner = ir["aliases"].get(g_rel, g_rel)
                seen_a: Set[str] = set()
                stk = [owner]
                while stk:
                    cur = stk.pop()
                    if cur in seen_a:
                        continue
                    seen_a.add(cur)
                    nd_a = ir["nodes"].get(cur)
                    if not nd_a:
                        continue
                    if nd_a["kind"] == "cc_object":
                        return True
                    for d_g in nd_a.get("gen_deps", []) + nd_a.get("members", []):
                        stk.append(ir["aliases"].get(d_g, d_g))
            return False

        prepare_hdrs: List[str] = []
        rest_occ: Dict[str, List[int]] = {}
        for g, idxs in sorted(gd_occ.items()):
            is_prep_dir = g.startswith("include/generated/") or "/include/generated/" in g
            if is_prep_dir and len(idxs) >= 2 and g != "include/generated/utsversion.h" and not _has_cc_ancestor(g):
                prepare_hdrs.append(g)
            else:
                rest_occ[g] = idxs
        if len(prepare_hdrs) >= 2:
            gid = f"gg_{len(gen_dep_groups):04d}"
            gen_dep_groups[gid] = sorted(prepare_hdrs)
            for g in prepare_hdrs:
                gdep_to_group[g] = gid
        sig_to_gdeps: Dict[Tuple[int, ...], List[str]] = {}
        for g, idxs in sorted(rest_occ.items()):
            sig_to_gdeps.setdefault(tuple(idxs), []).append(g)
        for sig, glist in sorted(sig_to_gdeps.items(), key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0])):
            if len(glist) >= 2 and len(sig) >= 2:
                gid = f"gg_{len(gen_dep_groups):04d}"
                gen_dep_groups[gid] = sorted(glist)
                for g in glist:
                    gdep_to_group[g] = gid

    def factor_gen_deps(gdeps_list: List[str]) -> List[str]:
        """Returns factored labels covering cc_object gen_deps."""
        gset = set(gdeps_list)
        used_ggs: Set[str] = set()
        direct: List[str] = []
        for g in sorted(gset):
            gg = gdep_to_group.get(g)
            if gg is not None:
                used_ggs.add(gg)
            else:
                direct.append(g)
        recon = set(direct)
        for gg in used_ggs:
            recon.update(gen_dep_groups[gg])
        if exact_gen_dep_groups:
            assert recon == gset, f"Lossless GEN_DEP_GROUP reconstruction failed: diff={recon ^ gset}"
        else:
            assert gset.issubset(recon), f"GEN_DEP_GROUP missing deps: {gset - recon}"
        return [f":_{gg}" for gg in sorted(used_ggs)] + [obj_dep_label(g) for g in direct]

    # -----------------------------------------------------------------------
    # Build graph_data.bzl & BUILD.bazel
    # -----------------------------------------------------------------------
    # First pre-intern all flag groups and shared gen_action env dicts (ENV_GROUPS)
    env_group_counts: Counter = Counter()
    for cname in cfg_names:
        for t in sorted(irs[cname]["nodes"].keys()):
            nd = irs[cname]["nodes"][t]
            if nd["kind"] == "cc_object":
                base, _ = _split_kbuild_per_file_defines(nd["copts"])
                intern_flag_group(base)
            elif nd["kind"] == "gen_action" and nd.get("env"):
                env_group_counts[tuple(sorted(nd["env"].items()))] += 1

    env_group_to_id: Dict[Tuple[Tuple[str, str], ...], str] = {}
    env_groups: Dict[str, Dict[str, str]] = {}
    for ekey, cnt in sorted(env_group_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if cnt >= 2:
            gid = f"eg_{len(env_groups):04d}"
            env_group_to_id[ekey] = gid
            env_groups[gid] = dict(ekey)

    _gen_note = (
        f"rules_linux linux_kernels module extension (@{sync_label})"
        if repo_mode
        else f"run `bazel run {sync_label}`"
    )
    gd_lines: List[str] = [
        '"""Auto-generated static kernel graph data (DO NOT EDIT — ' + _gen_note + ')."""',
        "",
        "FLAG_GROUPS = {",
    ]
    for gid in sorted(flag_groups.keys()):
        gd_lines.append(f'    "{gid}": [')
        for fl in flag_groups[gid]:
            esc = fl.replace("\\", "\\\\").replace('"', '\\"')
            gd_lines.append(f'        "{esc}",')
        gd_lines.append("    ],")
    gd_lines.append("}")
    gd_lines.append("")

    gd_lines.append("HDR_GROUPS = {")
    for gid in sorted(hdr_groups.keys()):
        if compact_mode:
            hs_s = ", ".join(f'"{src_label(h)}"' for h in hdr_groups[gid])
            gd_lines.append(f'    "{gid}": [{hs_s}],')
        else:
            gd_lines.append(f'    "{gid}": [')
            for h in hdr_groups[gid]:
                gd_lines.append(f'        "{src_label(h)}",')
            gd_lines.append("    ],")
    gd_lines.append("}")
    gd_lines.append("")

    if gen_dep_groups:
        gd_lines.append("GEN_DEP_GROUPS = {")
        for gid in sorted(gen_dep_groups.keys()):
            gs_s = ", ".join(f'"{obj_dep_label(g)}"' for g in gen_dep_groups[gid])
            gd_lines.append(f'    "{gid}": [{gs_s}],')
        gd_lines.append("}")
        gd_lines.append("")

    if use_split_kconfig:
        gd_lines.append("CONFIG_GROUPS = {")
        for gid in sorted(config_groups.keys()):
            syms_s = ", ".join(f'"{x}"' for x in config_groups[gid])
            gd_lines.append(f'    "{gid}": [{syms_s}],')
        gd_lines.append("}")
        gd_lines.append("")

    if use_config_bundles:
        gd_lines.append("CONFIG_BUNDLES = {")
        for bid in sorted(config_bundles.keys()):
            bs_s = ", ".join(f'"{x}"' for x in config_bundles[bid])
            gd_lines.append(f'    "{bid}": [{bs_s}],')
        gd_lines.append("}")
        gd_lines.append("")

    if env_groups:
        gd_lines.append("ENV_GROUPS = {")
        for gid in sorted(env_groups.keys()):
            gd_lines.append(f'    "{gid}": {_format_dict(env_groups[gid], "    ")},')
        gd_lines.append("}")
        gd_lines.append("")

    # Build BUILD.bazel
    b_lines: List[str] = [
        f'# Auto-generated static Linux kernel build graph (DO NOT EDIT — {_gen_note}).',
        'load("@rules_linux//linux/private:archive.bzl", "kernel_archive")',
        'load("@rules_linux//linux/private:cc_object.bzl", "kernel_cc_object")',
        'load("@rules_linux//linux/private:gen_action.bzl", "kernel_gen_action")',
        'load("@rules_linux//linux/private:kconfig.bzl", "kernel_kconfig")',
        'load("@rules_linux//linux/private:kconfig_split.bzl", "kernel_kconfig_split")',
        'load("@rules_linux//linux/private:objtool.bzl", "kernel_objtool")',
        'load("@rules_linux//linux/private:packaging.bzl", "linux_uapi_headers")',
        'load("@rules_linux//linux/private:rust_crate.bzl", "kernel_rust_crate")',
        'load("@rules_linux//linux/private:sdk.bzl", "kernel_sdk")',
        'load("@rules_linux//linux/private:symver.bzl", "kernel_symver")',
        'load(":graph_data.bzl", ' + ", ".join(f'"{x}"' for x in sorted(
            ["FLAG_GROUPS", "HDR_GROUPS"]
            + (["GEN_DEP_GROUPS"] if gen_dep_groups else [])
            + (["CONFIG_GROUPS"] if use_split_kconfig else [])
            + (["CONFIG_BUNDLES"] if use_config_bundles else [])
            + (["ENV_GROUPS"] if env_groups else [])
        )) + ')',
        "",
        'package(default_visibility = ["//visibility:public"])',
        "",
    ]

    for cs_def in config_setting_defs:
        b_lines.append(cs_def)

    # Emit shared HDR_GROUP / GEN_DEP_GROUP filegroups
    b_lines.append("[filegroup(name = '_' + k, srcs = v) for k, v in HDR_GROUPS.items()]")
    if gen_dep_groups:
        b_lines.append("[filegroup(name = '_' + k, srcs = v) for k, v in GEN_DEP_GROUPS.items()]")
    b_lines.append("")

    # Emit kernel_kconfig target (with select() over fragments & expected SHA256 per config!)
    sha_map = {c: f'"{irs[c]["meta"]["config_sha256"]}"' for c in cfg_names}
    frag_map = {c: _format_list(irs[c]["meta"]["fragments"], "    ") for c in cfg_names}
    base_cfg_map = {c: f'"{irs[c]["meta"]["base_config"]}"' for c in cfg_names}
    has_bcf = any(irs[c]["meta"].get("base_config_file") for c in cfg_names)
    bcf_map = {c: (f'"{irs[c]["meta"]["base_config_file"]}"' if irs[c]["meta"].get("base_config_file") else "None") for c in cfg_names}
    hint_str = f"re-evaluate @{sync_label} (auto-invalidated on fragment edits)" if repo_mode else f"bazel run {sync_label}"

    b_lines.append("kernel_kconfig(")
    b_lines.append('    name = "_kconfig",')
    b_lines.append(f'    arch = "{first_meta["arch"]}",')
    b_lines.append(f'    base_config = {_emit_select_expr(base_cfg_map, cfg_metas, single_cfg)},')
    if has_bcf:
        b_lines.append(f'    base_config_file = {_emit_select_expr(bcf_map, cfg_metas, single_cfg)},')
    b_lines.append(f'    expected_config_sha256 = {_emit_select_expr(sha_map, cfg_metas, single_cfg)},')
    b_lines.append(f'    fragments = {_emit_select_expr(frag_map, cfg_metas, single_cfg)},')
    b_lines.append(f'    kconfig_conf = "{src_repo_pfx}//:kconfig_conf",')
    b_lines.append(f'    kconfig_files = ["{src_repo_pfx}//:kconfig_files"],')
    b_lines.append(f'    kernel_version = "{first_meta["kernel_version"]}",')
    b_lines.append(f'    srcarch = "{first_meta["srcarch"]}",')
    b_lines.append(f'    sync_hint = "{hint_str}",')
    b_lines.append(")")
    for rel, og in sorted(_KCONFIG_OUTPUT_GROUPS.items()):
        b_lines.append(f'filegroup(name = "_kconfig_{og}", srcs = [":_kconfig"], output_group = "{og}")')
    if use_split_kconfig:
        b_lines.append("kernel_kconfig_split(")
        b_lines.append('    name = "_kconfig_split",')
        b_lines.append('    autoconf_h = ":_kconfig_autoconf_h",')
        b_lines.append('    groups = CONFIG_GROUPS,')
        b_lines.append(")")
        b_lines.append('filegroup(name = "__preamble", srcs = [":_kconfig_split"], output_group = "_preamble")')
        b_lines.append("[filegroup(name = '_' + k, srcs = [':_kconfig_split'], output_group = k) for k in CONFIG_GROUPS.keys()]")
        if use_config_bundles:
            b_lines.append("[filegroup(name = '_' + k, srcs = v) for k, v in CONFIG_BUNDLES.items()]")
            b_lines.append("filegroup(name = '_cb_all', srcs = ['_' + k for k in CONFIG_BUNDLES.keys()])")
    b_lines.append("")

    # Emit grouped secondary output filegroups (System.map, .vmlinux.export.c, *.mod.c, etc.)
    for sec, owner in sorted(all_aliases.items()):
        b_lines.append(
            f'filegroup(name = "{sanitize_target_name(sec)}", srcs = [":{sanitize_target_name(owner)}"], output_group = "{sec}")'
        )
    if all_aliases:
        b_lines.append("")

    # Collect compact zero-rebuild compile_commands manifest (first config base)
    cc_manifest_units: List[Dict[str, Any]] = []
    for _t in sorted(first_ir["nodes"].keys()):
        _nd = first_ir["nodes"][_t]
        if _nd["kind"] == "cc_object":
            _base, _extra = _split_kbuild_per_file_defines(_nd["copts"])
            cc_manifest_units.append({
                "src_tree": _nd["src_tree"],
                "src_rel": _nd["src_rel"],
                "out_rel": _t,
                "fg": intern_flag_group(_base),
                "extra": _extra,
            })

    # Emit every reachable target node
    for tgt in sorted(all_targets):
        present_cfgs = [c for c in cfg_names if tgt in irs[c]["nodes"]]
        sample = irs[present_cfgs[0]]["nodes"][tgt]
        kind = sample["kind"]
        tname = sanitize_target_name(tgt)

        if kind == "cc_object":
            # Check if ANY config runs objtool on this target
            has_objtool_any = any(irs[c]["nodes"][tgt].get("objtool_args") is not None for c in present_cfgs)
            cc_tname = (tname + "__raw") if has_objtool_any else tname
            cc_out_rel = (tgt[:-2] + ".raw.o") if has_objtool_any else tgt

            src_exprs: Dict[str, str] = {}
            copts_exprs: Dict[str, str] = {}
            hdrs_exprs: Dict[str, str] = {}
            gen_exprs: Dict[str, str] = {}
            symver_gen_exprs: Dict[str, str] = {}
            cfg_exprs: Dict[str, str] = {}
            ib_exprs: Dict[str, str] = {}
            apfs_exprs: Dict[str, str] = {}

            for c in cfg_names:
                nd = irs[c]["nodes"].get(tgt)
                if nd is None:
                    # Target disabled in this config variant; keep valid dummy from sample
                    nd = sample
                s_lbl = src_label(nd["src_rel"]) if nd["src_tree"] == "src" else obj_dep_label(nd["src_rel"])
                src_exprs[c] = f'"{s_lbl}"'
                base, extra = _split_kbuild_per_file_defines(nd["copts"])
                gid = intern_flag_group(base)
                if extra:
                    ex_s = ", ".join('"' + x.replace("\\", "\\\\").replace('"', '\\"') + '"' for x in extra)
                    copts_exprs[c] = f'FLAG_GROUPS["{gid}"] + [{ex_s}]'
                else:
                    copts_exprs[c] = f'FLAG_GROUPS["{gid}"]'
                g_lbls, d_lbls = factor_hdrs(nd["src_hdrs"])
                hdrs_exprs[c] = _format_list(g_lbls + d_lbls, "    ", compact=compact_mode)
                if use_split_kconfig and "include/generated/autoconf.h" in nd["gen_deps"]:
                    cc_gdeps = [g for g in nd["gen_deps"] if g != "include/generated/autoconf.h"]
                    factored_cc_gdeps = factor_gen_deps(cc_gdeps)
                    gen_exprs[c] = _format_list(factored_cc_gdeps, "    ", compact=compact_mode)
                    symver_gen_exprs[c] = _format_list(
                        [obj_dep_label("include/generated/autoconf.h")] + factored_cc_gdeps,
                        "    ",
                        compact=compact_mode,
                    )
                    cfg_exprs[c] = _format_list(factor_configs(nd.get("config_syms", [])), "    ", compact=compact_mode)
                else:
                    factored_all_gdeps = factor_gen_deps(nd["gen_deps"])
                    gen_exprs[c] = _format_list(factored_all_gdeps, "    ", compact=compact_mode)
                    symver_gen_exprs[c] = gen_exprs[c]
                    cfg_exprs[c] = "[]"
                ib_lbls = [src_label(x) for x in nd["src_incbins"]] + [obj_dep_label(x) for x in nd["gen_incbins"]]
                ib_exprs[c] = _format_list(ib_lbls, "    ", compact=compact_mode)
                apfs_exprs[c] = _format_dict(nd.get("apfs_restores", {}), "    ")

            b_lines.append("kernel_cc_object(")
            b_lines.append(f'    name = "{cc_tname}",')
            b_lines.append(f'    copts = {_emit_select_expr(copts_exprs, cfg_metas, single_cfg)},')
            cfg_s = _emit_select_expr(cfg_exprs, cfg_metas, single_cfg)
            if cfg_s != "[]":
                b_lines.append(f'    config_deps = {cfg_s},')
            gen_s = _emit_select_expr(gen_exprs, cfg_metas, single_cfg)
            symver_gen_s = _emit_select_expr(symver_gen_exprs, cfg_metas, single_cfg)
            if gen_s != "[]":
                b_lines.append(f'    gen_deps = {gen_s},')
            hdr_s = _emit_select_expr(hdrs_exprs, cfg_metas, single_cfg)
            if hdr_s != "[]":
                b_lines.append(f'    hdrs = {hdr_s},')
            ib_s = _emit_select_expr(ib_exprs, cfg_metas, single_cfg)
            if ib_s != "[]":
                b_lines.append(f'    incbin_deps = {ib_s},')
            apfs_s = _emit_select_expr(apfs_exprs, cfg_metas, single_cfg)
            if apfs_s != "{}":
                b_lines.append(f'    apfs_restores = {apfs_s},')
            b_lines.append(f'    out_rel = "{cc_out_rel}",')
            b_lines.append(f'    src = {_emit_select_expr(src_exprs, cfg_metas, single_cfg)},')
            b_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
            if sample["src_tree"] == "src":
                b_lines.append(f'    src_rel = "{sample["src_rel"]}",')
            b_lines.append(")")

            if has_objtool_any:
                ot_exprs: Dict[str, str] = {}
                for c in cfg_names:
                    nd = irs[c]["nodes"].get(tgt, sample)
                    ot_args = nd.get("objtool_args") or sample.get("objtool_args") or []
                    ot_exprs[c] = _format_list(ot_args, "    ", compact=compact_mode)
                b_lines.append("kernel_objtool(")
                b_lines.append(f'    name = "{tname}",')
                b_lines.append(f'    objtool = ":{sanitize_target_name("tools/objtool/objtool")}",')
                b_lines.append(f'    objtool_args = {_emit_select_expr(ot_exprs, cfg_metas, single_cfg)},')
                b_lines.append(f'    out_rel = "{tgt}",')
                b_lines.append(f'    raw_obj = ":{cc_tname}",')
                b_lines.append(")")
            has_symver_any = any(irs[c]["nodes"].get(tgt, {}).get("symver_mode") for c in present_cfgs)
            if has_symver_any:
                sv_mode = next(irs[c]["nodes"][tgt]["symver_mode"] for c in present_cfgs if irs[c]["nodes"][tgt].get("symver_mode"))
                sv_tool = "scripts/gendwarfksyms/gendwarfksyms" if sv_mode == "gendwarfksyms" else "scripts/genksyms/genksyms"
                b_lines.append("kernel_symver(")
                b_lines.append(f'    name = "{tname}__symver",')
                b_lines.append(f'    mode = "{sv_mode}",')
                b_lines.append(f'    obj = ":{tname}",')
                b_lines.append(f'    obj_rel = "{tgt}",')
                b_lines.append(f'    symver_tool = ":{sanitize_target_name(sv_tool)}",')
                is_asm_sv = sample["src_rel"].endswith((".S", ".s"))
                if is_asm_sv and sample.get("symver_raw_cmd"):
                    esc_cc = sample["symver_raw_cmd"].replace("\\", "\\\\").replace('"', '\\"')
                    b_lines.append(f'    custom_cmd = "{esc_cc}",')
                    if symver_gen_s != "[]":
                        b_lines.append(f'    gen_deps = {symver_gen_s},')
                    if hdr_s != "[]":
                        b_lines.append(f'    hdrs = {hdr_s},')
                    b_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
                elif sv_mode == "genksyms":
                    b_lines.append(f'    copts = {_emit_select_expr(copts_exprs, cfg_metas, single_cfg)},')
                    if symver_gen_s != "[]":
                        b_lines.append(f'    gen_deps = {symver_gen_s},')
                    if hdr_s != "[]":
                        b_lines.append(f'    hdrs = {hdr_s},')
                    b_lines.append(f'    src = {_emit_select_expr(src_exprs, cfg_metas, single_cfg)},')
                    b_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
                b_lines.append(")")
            b_lines.append("")

        elif kind == "rust_crate":
            has_ot = any(irs[c]["nodes"].get(tgt, {}).get("objtool_args") is not None for c in present_cfgs)
            rc_tname = (tname + "__raw") if has_ot else tname
            rc_out = (tgt[:-2] + ".raw.o") if has_ot else tgt
            rflags_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["nodes"].get(tgt, sample)["rustc_flags"]], "    ") for c in cfg_names}
            rsrc_exprs = {c: f'"{src_label(irs[c]["nodes"].get(tgt, sample)["src_rel"]) if irs[c]["nodes"].get(tgt, sample)["src_tree"] == "src" else obj_dep_label(irs[c]["nodes"].get(tgt, sample)["src_rel"])}"' for c in cfg_names}
            rsrcs_exprs = {c: _format_list([src_label(x) for x in irs[c]["nodes"].get(tgt, sample)["src_deps"]], "    ") for c in cfg_names}
            rgen_exprs = {c: _format_list([obj_dep_label(x) for x in irs[c]["nodes"].get(tgt, sample)["gen_deps"]], "    ") for c in cfg_names}
            rcrate_exprs = {c: _format_list([obj_dep_label(x) for x in irs[c]["nodes"].get(tgt, sample)["crate_deps"]], "    ") for c in cfg_names}
            b_lines.append("kernel_rust_crate(")
            b_lines.append(f'    name = "{rc_tname}",')
            cd_s = _emit_select_expr(rcrate_exprs, cfg_metas, single_cfg)
            if cd_s != "[]":
                b_lines.append(f'    crate_deps = {cd_s},')
            gd_s = _emit_select_expr(rgen_exprs, cfg_metas, single_cfg)
            if gd_s != "[]":
                b_lines.append(f'    gen_deps = {gd_s},')
            b_lines.append(f'    out_rel = "{rc_out}",')
            if sample.get("rmeta_rel"):
                b_lines.append(f'    rmeta_rel = "{sample["rmeta_rel"]}",')
            b_lines.append(f'    rustc_flags = {_emit_select_expr(rflags_exprs, cfg_metas, single_cfg)},')
            b_lines.append(f'    src = {_emit_select_expr(rsrc_exprs, cfg_metas, single_cfg)},')
            rs_s = _emit_select_expr(rsrcs_exprs, cfg_metas, single_cfg)
            if rs_s != "[]":
                b_lines.append(f'    srcs = {rs_s},')
            b_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
            b_lines.append(")")
            if has_ot:
                ot_exprs = {c: _format_list(irs[c]["nodes"].get(tgt, sample).get("objtool_args") or [], "    ") for c in cfg_names}
                b_lines.append("kernel_objtool(")
                b_lines.append(f'    name = "{tname}",')
                b_lines.append(f'    objtool = ":{sanitize_target_name("tools/objtool/objtool")}",')
                b_lines.append(f'    objtool_args = {_emit_select_expr(ot_exprs, cfg_metas, single_cfg)},')
                b_lines.append(f'    out_rel = "{tgt}",')
                b_lines.append(f'    raw_obj = ":{rc_tname}",')
                b_lines.append(")")
            b_lines.append("")

        elif kind == "archive":
            mem_exprs: Dict[str, str] = {}
            for c in cfg_names:
                nd = irs[c]["nodes"].get(tgt)
                mems = [obj_dep_label(m) for m in (nd["members"] if nd else [])]
                mem_exprs[c] = _format_list(mems, "    ")
            b_lines.append("kernel_archive(")
            b_lines.append(f'    name = "{tname}",')
            b_lines.append(f'    ar_flags = "{sample["ar_flags"]}",')
            b_lines.append(f'    members = {_emit_select_expr(mem_exprs, cfg_metas, single_cfg)},')
            b_lines.append(f'    out_rel = "{tgt}",')
            b_lines.append(")")
            b_lines.append("")

        elif kind == "gen_action":
            cmds_exprs: Dict[str, str] = {}
            env_exprs: Dict[str, str] = {}
            deps_exprs: Dict[str, str] = {}
            union_outs: List[str] = list(sample["out_rels"])
            for c in present_cfgs:
                for o in irs[c]["nodes"][tgt]["out_rels"]:
                    if o not in union_outs:
                        union_outs.append(o)

            for c in cfg_names:
                nd = irs[c]["nodes"].get(tgt, sample)
                cmds_exprs[c] = _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in nd["cmds"]], "    ")
                ek = tuple(sorted(nd["env"].items())) if nd["env"] else ()
                if ek and ek in env_group_to_id:
                    env_exprs[c] = f'ENV_GROUPS["{env_group_to_id[ek]}"]'
                else:
                    env_exprs[c] = _format_dict(nd["env"], "    ")
                d_lbls = [src_label(x) for x in nd["src_deps"]] + [obj_dep_label(x) for x in nd["gen_deps"]]
                if tgt == "Module.symvers":
                    for sv_t in irs[c].get("symver_targets", []):
                        d_lbls.append(f":{sanitize_target_name(sv_t)}__symver")
                elif tgt == ".vmlinux.export.c":
                    for sv_t in irs[c].get("symver_targets", []):
                        sv_nd = irs[c]["nodes"].get(sv_t, {})
                        if "-DMODULE" not in sv_nd.get("copts", []):
                            d_lbls.append(f":{sanitize_target_name(sv_t)}__symver")
                if tgt == "kernel/kheaders_data.tar.xz":
                    d_lbls.append(f"{src_repo_pfx}//:headers")
                deps_exprs[c] = _format_list(d_lbls, "    ", compact=compact_mode)

            b_lines.append("kernel_gen_action(")
            b_lines.append(f'    name = "{tname}",')
            b_lines.append(f'    cmds = {_emit_select_expr(cmds_exprs, cfg_metas, single_cfg)},')
            d_s = _emit_select_expr(deps_exprs, cfg_metas, single_cfg)
            if d_s != "[]":
                b_lines.append(f'    deps = {d_s},')
            e_s = _emit_select_expr(env_exprs, cfg_metas, single_cfg)
            if e_s != "{}":
                b_lines.append(f'    env = {e_s},')
            if sample.get("link_host_elf_libs"):
                b_lines.append("    link_host_elf_libs = True,")
            if sample.get("linux_host"):
                b_lines.append("    linux_host = True,")
            b_lines.append(f'    out_rels = {_format_list(union_outs, "    ")},')
            b_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
            b_lines.append(")")
            b_lines.append("")

    # -----------------------------------------------------------------------
    # Emit Fixed Public Kernel Package Contract Labels
    # -----------------------------------------------------------------------
    boot_img_rel = first_meta.get("boot_image_rel", "vmlinux")
    if boot_img_rel not in all_targets and boot_img_rel not in all_aliases:
        boot_img_rel = "vmlinux"

    mod_c_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["sdk"]["module_c_flags"]], "    ") for c in cfg_names}
    mod_a_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["sdk"]["module_a_flags"]], "    ") for c in cfg_names}
    mod_ld_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["sdk"]["module_ld_flags"]], "    ") for c in cfg_names}
    mod_ot_exprs = {c: _format_list(irs[c]["sdk"]["module_objtool_flags"], "    ") for c in cfg_names}
    ko_exprs = {c: _format_list([obj_dep_label(k) for k in irs[c]["in_tree_kos"]], "    ") for c in cfg_names}
    dtb_exprs = {c: _format_list([obj_dep_label(d) for d in irs[c].get("in_tree_dtbs", [])], "    ") for c in cfg_names}
    sdk_gen_hdrs = sorted({h for c in cfg_names for h in irs[c]["sdk"]["generated_headers"]})

    b_lines.append("# Zero-rebuild compile_commands.json manifest")
    b_lines.append("exports_files(['compile_commands_manifest.json'])")
    b_lines.append("# Fixed public kernel contract")
    b_lines.append("kernel_sdk(")
    b_lines.append('    name = "kernel",')
    b_lines.append(f'    arch = "{first_meta["arch"]}",')
    b_lines.append(f'    bpftool = "{src_repo_pfx}//:bpftool",')
    b_lines.append('    compile_commands_manifest = ":compile_commands_manifest.json",')
    b_lines.append(f'    dtb_headers = ["{src_repo_pfx}//:dtb_headers"],')
    dtb_s = _emit_select_expr(dtb_exprs, cfg_metas, single_cfg)
    if dtb_s != "[]":
        b_lines.append(f'    dtbs = {dtb_s},')
    b_lines.append(f'    generated_headers = {_format_list([obj_dep_label(h) for h in sdk_gen_hdrs], "    ")},')
    b_lines.append(f'    image = "{obj_dep_label(boot_img_rel)}",')
    b_lines.append('    kconfig = ":_kconfig",')
    b_lines.append(f'    kernel_release = "{obj_dep_label("include/config/kernel.release")}",')
    b_lines.append(f'    kernel_version = "{first_meta["kernel_version"]}",')
    if "scripts/mod/modpost" in all_targets:
        b_lines.append(f'    modpost = "{obj_dep_label("scripts/mod/modpost")}",')
    b_lines.append(f'    module_a_flags = {_emit_select_expr(mod_a_exprs, cfg_metas, single_cfg)},')
    b_lines.append(f'    module_c_flags = {_emit_select_expr(mod_c_exprs, cfg_metas, single_cfg)},')
    mc_rel = first_ir["sdk"].get("module_common_o_rel", "")
    if mc_rel:
        b_lines.append(f'    module_common_o = "{obj_dep_label(mc_rel)}",')
    b_lines.append(f'    module_ld_flags = {_emit_select_expr(mod_ld_exprs, cfg_metas, single_cfg)},')
    if "scripts/module.lds" in all_targets:
        b_lines.append(f'    module_lds = "{obj_dep_label("scripts/module.lds")}",')
    b_lines.append(f'    module_objtool_flags = {_emit_select_expr(mod_ot_exprs, cfg_metas, single_cfg)},')
    if "Module.symvers" in all_targets:
        b_lines.append(f'    module_symvers = "{obj_dep_label("Module.symvers")}",')
    b_lines.append(f'    modules = {_emit_select_expr(ko_exprs, cfg_metas, single_cfg)},')
    if "modules.builtin" in all_targets:
        b_lines.append(f'    modules_builtin = "{obj_dep_label("modules.builtin")}",')
    if "modules.builtin.modinfo" in all_targets:
        b_lines.append(f'    modules_builtin_modinfo = "{obj_dep_label("modules.builtin.modinfo")}",')
    if "modules.builtin.ranges" in all_targets:
        b_lines.append(f'    modules_builtin_ranges = "{obj_dep_label("modules.builtin.ranges")}",')
    if "modules.order" in all_targets:
        b_lines.append(f'    modules_order = "{obj_dep_label("modules.order")}",')
    if first_ir["sdk"].get("has_objtool"):
        b_lines.append(f'    objtool = "{obj_dep_label("tools/objtool/objtool")}",')
    if first_ir["sdk"].get("has_resolve_btfids"):
        b_lines.append(f'    resolve_btfids = "{obj_dep_label("tools/bpf/resolve_btfids/resolve_btfids")}",')
    if first_ir["sdk"].get("has_genksyms"):
        b_lines.append(f'    genksyms = "{obj_dep_label("scripts/genksyms/genksyms")}",')
    if first_ir["sdk"].get("has_gendwarfksyms"):
        b_lines.append(f'    gendwarfksyms = "{obj_dep_label("scripts/gendwarfksyms/gendwarfksyms")}",')
    mv_mode = first_ir["sdk"].get("modversions_mode", "")
    if mv_mode:
        b_lines.append(f'    modversions_mode = "{mv_mode}",')
    mp_flags = first_ir["sdk"].get("modpost_flags", ["-M"])
    b_lines.append(f'    modpost_flags = {_format_list(mp_flags, "    ")},')
    if first_ir["sdk"].get("module_btf_enabled"):
        b_lines.append("    module_btf_enabled = True,")
        b_lines.append(f'    module_btf_flags = {_format_list(first_ir["sdk"].get("module_btf_flags", []), "    ")},')
    if first_ir["sdk"].get("has_sign_file"):
        b_lines.append(f'    sign_file = "{obj_dep_label("scripts/sign-file")}",')
    else:
        b_lines.append(f'    sign_file = "{src_repo_pfx}//:sign_file",')
    if first_ir["sdk"].get("rust_target_json"):
        b_lines.append(f'    rust_target_json = "{obj_dep_label(first_ir["sdk"]["rust_target_json"])}",')
    if first_ir["sdk"].get("rust_rmetas"):
        b_lines.append(f'    rust_rmetas = {_format_list([obj_dep_label(x) for x in first_ir["sdk"]["rust_rmetas"]], "    ")},')
    if first_ir["sdk"].get("rust_proc_macros"):
        b_lines.append(f'    rust_proc_macros = {_format_list([obj_dep_label(x) for x in first_ir["sdk"]["rust_proc_macros"]], "    ")},')
    if first_ir["sdk"].get("rust_generated_rs"):
        b_lines.append(f'    rust_generated_rs = {_format_list([obj_dep_label(x) for x in first_ir["sdk"]["rust_generated_rs"]], "    ")},')
    if first_ir["sdk"].get("rust_module_flags"):
        b_lines.append(f'    rust_module_flags = {_format_list([x.replace("\\", "\\\\").replace(chr(34), "\\" + chr(34)) for x in first_ir["sdk"]["rust_module_flags"]], "    ")},')
    b_lines.append(f'    source_files = ["{src_repo_pfx}//:source"],')
    b_lines.append(f'    source_headers = ["{src_repo_pfx}//:headers"],')
    b_lines.append(f'    srcarch = "{first_meta["srcarch"]}",')
    b_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
    b_lines.append(f'    system_map = "{obj_dep_label("System.map")}",')
    b_lines.append(f'    vmlinux = "{obj_dep_label("vmlinux")}",')
    b_lines.append(")")
    b_lines.append("")
    b_lines.append(f'alias(name = "sdk", actual = ":kernel")')
    b_lines.append(f'alias(name = "image", actual = "{obj_dep_label(boot_img_rel)}")')
    boot_alias_name = boot_img_rel.split("/")[-1]
    if boot_alias_name not in ("vmlinux", "image", "kernel", "sdk"):
        b_lines.append(f'alias(name = "{boot_alias_name}", actual = "{obj_dep_label(boot_img_rel)}")')
    b_lines.append(f'alias(name = "vmlinux", actual = "{obj_dep_label("vmlinux")}")')
    b_lines.append(f'alias(name = "config", actual = ":_kconfig_config")')
    b_lines.append(f'alias(name = "system_map", actual = "{obj_dep_label("System.map")}")')
    b_lines.append(f'alias(name = "kernel_release", actual = "{obj_dep_label("include/config/kernel.release")}")')
    if "Module.symvers" in all_targets:
        b_lines.append(f'alias(name = "module_symvers", actual = "{obj_dep_label("Module.symvers")}")')
    b_lines.append(f'filegroup(name = "modules", srcs = {_emit_select_expr(ko_exprs, cfg_metas, single_cfg)})')
    if "modules.order" in all_targets:
        b_lines.append(f'alias(name = "modules_order", actual = "{obj_dep_label("modules.order")}")')
    if "modules.builtin" in all_targets:
        b_lines.append(f'alias(name = "modules_builtin", actual = "{obj_dep_label("modules.builtin")}")')
    if "modules.builtin.modinfo" in all_targets:
        b_lines.append(f'alias(name = "modules_builtin_modinfo", actual = "{obj_dep_label("modules.builtin.modinfo")}")')
    if "modules.builtin.ranges" in all_targets:
        b_lines.append(f'alias(name = "modules_builtin_ranges", actual = "{obj_dep_label("modules.builtin.ranges")}")')
    # Expose friendly aliases for each in-tree .ko by basename (e.g., :configfs_ko)
    seen_ko_alias: Set[str] = set()
    for c in cfg_names:
        for ko in irs[c]["in_tree_kos"]:
            aname = re.sub(r"[^a-zA-Z0-9_]", "_", ko.split("/")[-1])
            if aname not in seen_ko_alias:
                seen_ko_alias.add(aname)
                b_lines.append(f'alias(name = "{aname}", actual = "{obj_dep_label(ko)}")')
    b_lines.append(f'filegroup(name = "dtbs", srcs = {_emit_select_expr(dtb_exprs, cfg_metas, single_cfg)})')
    b_lines.append("linux_uapi_headers(")
    b_lines.append('    name = "uapi_headers",')
    b_lines.append(f'    arch = "{first_meta["arch"]}",')
    b_lines.append(f'    srcarch = "{first_meta["srcarch"]}",')
    b_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
    b_lines.append(f'    uapi_files = ["{src_repo_pfx}//:uapi_files"],')
    b_lines.append(")")
    b_lines.append("")

    return "\n".join(b_lines), "\n".join(gd_lines)




def _choose_subpackages(
    irs: Dict[str, Dict[str, Any]],
    cfg_names: List[str],
    all_targets: Set[str],
    max_pkg_targets: int = 800,
    min_pkg_targets: int = 60,
) -> List[str]:
    """Selects deterministic, boundary-safe objtree sub-packages (relative to //obj)."""
    pinned_dirs: Set[str] = {"include", "scripts", "tools", "_modpost"}
    for c in cfg_names:
        sa = irs[c]["meta"].get("srcarch", "x86")
        pinned_dirs.add(f"arch/{sa}/include")
        pinned_dirs.add(f"arch/{sa}/boot")

    # Any non-Module.symvers target whose out_rels span multiple directories pins its output dirs
    for tgt in all_targets:
        if tgt == "Module.symvers":
            continue
        out_dirs: Set[str] = set()
        for c in cfg_names:
            nd = irs[c]["nodes"].get(tgt)
            if not nd:
                continue
            if nd["kind"] == "gen_action":
                for o in nd.get("out_rels", [tgt]):
                    out_dirs.add(posixpath.dirname(o))
            elif nd["kind"] == "rust_crate":
                out_dirs.add(posixpath.dirname(tgt))
                if nd.get("rmeta_rel"):
                    out_dirs.add(posixpath.dirname(nd["rmeta_rel"]))
        if len(out_dirs) > 1:
            split_parts = [d.split("/") if d else [] for d in out_dirs]
            common: List[str] = []
            for segs in zip(*split_parts):
                if len(set(segs)) == 1:
                    common.append(segs[0])
                else:
                    break
            if not common:
                for d in out_dirs:
                    if d:
                        pinned_dirs.add(d)
            else:
                pinned_dirs.add("/".join(common))

    def is_pinned(d: str) -> bool:
        for p in pinned_dirs:
            if d == p or d.startswith(p + "/") or p.startswith(d + "/"):
                return True
        return False

    dir_counts: Counter = Counter()
    children_of: Dict[str, Set[str]] = {}
    top_roots: Set[str] = set()
    for tgt in all_targets:
        d = posixpath.dirname(tgt)
        if not d:
            continue
        parts = d.split("/")
        if parts[0] == "arch":
            if len(parts) >= 3:
                root_d = "/".join(parts[:3])
                if not is_pinned(root_d):
                    top_roots.add(root_d)
        else:
            if not is_pinned(parts[0]):
                top_roots.add(parts[0])
        for depth in range(1, min(len(parts), 6) + 1):
            pref = "/".join(parts[:depth])
            dir_counts[pref] += 1
            if depth >= 2:
                par = "/".join(parts[: depth - 1])
                children_of.setdefault(par, set()).add(pref)

    chosen: Set[str] = set()

    def partition(d: str, depth: int) -> None:
        if is_pinned(d):
            return
        cnt = dir_counts.get(d, 0)
        eff_min = min(min_pkg_targets, 25) if len(all_targets) < 3000 else min_pkg_targets
        if cnt < eff_min:
            return
        if cnt <= max_pkg_targets or depth >= 6:
            chosen.add(d)
            return
        chosen.add(d)
        for ch in sorted(children_of.get(d, ())):
            if not is_pinned(ch) and dir_counts.get(ch, 0) >= eff_min:
                partition(ch, depth + 1)

    for r in sorted(top_roots):
        partition(r, r.count("/") + 1)

    return sorted(chosen, key=lambda p: (-len(p), p))


def emit_split_packages(
    irs: Dict[str, Dict[str, Any]],
    source_repo: str,
    sync_label: str,
    split_kconfig: bool = True,
    max_config_groups: int = 4096,
    repo_mode: bool = True,
    compact_threshold: int = 2000,
    max_pkg_targets: int = 800,
    min_pkg_targets: int = 60,
) -> Dict[str, str]:
    """Emits a multi-package Bazel kernel repository for parallel & lazy loading:
    - BUILD.bazel: tiny public contract (:kernel, :bzImage, :vmlinux, :modules, :<mod>_ko, :uapi_headers)
    - _groups/: shared FLAG_GROUPS, HDR_GROUPS, ENV_GROUPS, and multi-config config_settings
    - obj/: core kconfig, split-kconfig, vmlinux, Module.symvers (_modpost/*.mod.c), prepare targets
    - obj/<subsys>/: per-subsystem sub-packages (all declaring into unified <bin>/<repo>/obj/!)
    """
    cfg_names = sorted(irs.keys())
    single_cfg = len(cfg_names) == 1
    first_ir = irs[cfg_names[0]]
    first_meta = first_ir["meta"]

    _CPU_CV = {
        "x86": "@platforms//cpu:x86_64",
        "arm64": "@platforms//cpu:aarch64",
        "arm": "@platforms//cpu:armv7",
        "riscv": "@platforms//cpu:riscv64",
    }
    multi_arch = len({irs[c]["meta"].get("srcarch", "x86") for c in cfg_names}) > 1
    cfg_metas: Dict[str, Dict[str, Any]] = {}
    config_setting_defs: List[str] = []
    for cname in cfg_names:
        m = irs[cname]["meta"]
        comp = m.get("compiler", "clang")
        var = m.get("variant", "base")
        cs_name = f"_cfg_{re.sub(r'[^a-zA-Z0-9_]', '_', cname)}"
        cfg_metas[cname] = dict(m, config_setting=f"//_groups:{cs_name}")
        if not single_cfg:
            comp_cv = "@rules_linux//config:compiler_clang" if comp == "clang" else "@rules_linux//config:compiler_gcc"
            cvs = [comp_cv]
            if multi_arch:
                cvs.append(_CPU_CV.get(m.get("srcarch", "x86"), "@platforms//cpu:x86_64"))
            cvs_s = ", ".join(f'"{x}"' for x in cvs)
            config_setting_defs.append(
                f'config_setting(\n'
                f'    name = "{cs_name}",\n'
                f'    constraint_values = [{cvs_s}],\n'
                f'    flag_values = {{"@rules_linux//config:variant": "{var}"}},\n'
                f')\n'
            )

    all_targets: Set[str] = set()
    all_aliases: Dict[str, str] = {}
    for cname in cfg_names:
        ir = irs[cname]
        all_targets.update(ir["nodes"].keys())
        for sec, owner in ir["aliases"].items():
            all_aliases[sec] = owner

    chosen_pkgs_desc = _choose_subpackages(
        irs, cfg_names, all_targets,
        max_pkg_targets=max_pkg_targets,
        min_pkg_targets=min_pkg_targets,
    )
    chosen_pkgs_set = set(chosen_pkgs_desc)
    pkg_cache: Dict[str, str] = {}

    def pkg_of(rel: str) -> str:
        cached = pkg_cache.get(rel)
        if cached is not None:
            return cached
        d = posixpath.dirname(rel)
        cur = d
        while cur:
            if cur in chosen_pkgs_set:
                pkg_cache[rel] = cur
                return cur
            cur = posixpath.dirname(cur)
        pkg_cache[rel] = ""
        return ""

    def local_tname(rel: str, pkg: str) -> str:
        if pkg:
            assert rel.startswith(pkg + "/"), f"rel {rel!r} does not start with pkg {pkg!r}"
            return sanitize_target_name(rel[len(pkg) + 1:])
        return sanitize_target_name(rel)

    def obj_dep_label(rel: str, from_pkg: Optional[str]) -> str:
        if rel in _KCONFIG_OUTPUT_GROUPS:
            og = f"_kconfig_{_KCONFIG_OUTPUT_GROUPS[rel]}"
            return f":{og}" if from_pkg == "" else f"//obj:{og}"
        tp = pkg_of(rel)
        tn = local_tname(rel, tp)
        if tp == from_pkg:
            return f":{tn}"
        return f"//obj:{tn}" if tp == "" else f"//obj/{tp}:{tn}"

    src_repo_pfx = source_repo if source_repo.startswith("@") else f"@{source_repo}"

    def src_label(rel: str) -> str:
        return f"{src_repo_pfx}//:{rel}"

    # -----------------------------------------------------------------------
    # Shared Factoring: FLAG_GROUPS, HDR_GROUPS, CONFIG_GROUPS/BUNDLES, GEN_DEP_GROUPS, ENV_GROUPS
    # -----------------------------------------------------------------------
    flag_group_to_id: Dict[Tuple[str, ...], str] = {}
    flag_groups: Dict[str, List[str]] = {}

    def intern_flag_group(base: Tuple[str, ...]) -> str:
        gid = flag_group_to_id.get(base)
        if gid is None:
            gid = f"fg_{len(flag_groups):04d}"
            flag_group_to_id[base] = gid
            flag_groups[gid] = list(base)
        return gid

    hdr_freq: Counter = Counter()
    all_cc_hdr_sets: List[Set[str]] = []
    env_group_counts: Counter = Counter()
    for cname in cfg_names:
        for t in sorted(irs[cname]["nodes"].keys()):
            nd = irs[cname]["nodes"][t]
            if nd["kind"] == "cc_object":
                base, _ = _split_kbuild_per_file_defines(nd["copts"])
                intern_flag_group(base)
                hs = set(nd["src_hdrs"])
                all_cc_hdr_sets.append(hs)
                for h in hs:
                    hdr_freq[h] += 1
            elif nd["kind"] == "gen_action" and nd.get("env"):
                env_group_counts[tuple(sorted(nd["env"].items()))] += 1

    env_group_to_id: Dict[Tuple[Tuple[str, str], ...], str] = {}
    env_groups: Dict[str, Dict[str, str]] = {}
    for ekey, cnt in sorted(env_group_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if cnt >= 2:
            gid = f"eg_{len(env_groups):04d}"
            env_group_to_id[ekey] = gid
            env_groups[gid] = dict(ekey)

    n_cc = len(all_cc_hdr_sets)
    max_cc_per_cfg = max(
        (sum(1 for nd in irs[c]["nodes"].values() if nd["kind"] == "cc_object") for c in cfg_names),
        default=0,
    )
    compact_mode = max_cc_per_cfg > compact_threshold

    hdr_groups: Dict[str, List[str]] = {}
    hdr_to_group: Dict[str, str] = {}
    exact_hdr_groups = not compact_mode
    if exact_hdr_groups:
        tu_occ: Dict[str, List[int]] = {}
        for idx, hs in enumerate(all_cc_hdr_sets):
            for h in hs:
                tu_occ.setdefault(h, []).append(idx)
        sig_to_hdrs: Dict[Tuple[int, ...], List[str]] = {}
        for h, idxs in sorted(tu_occ.items()):
            sig_to_hdrs.setdefault(tuple(idxs), []).append(h)
        for sig, hlist in sorted(sig_to_hdrs.items(), key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0])):
            if len(hlist) >= 2 and len(sig) >= 2:
                gid = f"hg_{len(hdr_groups):04d}"
                hdr_groups[gid] = sorted(hlist)
                for h in hlist:
                    hdr_to_group[h] = gid
    else:
        dir_to_hdrs: Dict[str, List[str]] = {}
        for h, cnt in hdr_freq.items():
            if cnt >= 2:
                d = posixpath.dirname(h) or "."
                dir_to_hdrs.setdefault(d, []).append(h)
        for d in sorted(dir_to_hdrs.keys()):
            hlist = sorted(dir_to_hdrs[d], key=lambda x: (-hdr_freq[x], x))
            for i in range(0, len(hlist), 256):
                chunk = hlist[i : i + 256]
                if len(chunk) >= 2:
                    gid = f"hg_{len(hdr_groups):04d}"
                    hdr_groups[gid] = sorted(chunk)
                    for h in chunk:
                        hdr_to_group[h] = gid

    def factor_hdrs(hset_list: List[str]) -> Tuple[List[str], List[str]]:
        hset = set(hset_list)
        used_groups: Set[str] = set()
        direct: List[str] = []
        for h in sorted(hset):
            g = hdr_to_group.get(h)
            if g is not None:
                used_groups.add(g)
            else:
                direct.append(h)
        recon = set(direct)
        for g in used_groups:
            recon.update(hdr_groups[g])
        if exact_hdr_groups:
            assert recon == hset, f"Lossless HDR_GROUP reconstruction failed: diff={recon ^ hset}"
        else:
            assert hset.issubset(recon), f"HDR_GROUP missing headers: {hset - recon}"
        return [f"//_groups:_{g}" for g in sorted(used_groups, key=lambda g: (hdr_groups[g][0], g))], [src_label(h) for h in direct]

    config_groups: Dict[str, List[str]] = {}
    sym_to_cgroup: Dict[str, str] = {}
    config_bundles: Dict[str, List[str]] = {}
    cg_to_bundle: Dict[str, str] = {}
    exact_config_groups = True
    eff_max_config_groups = min(max_config_groups, 256) if (compact_mode and len(cfg_names) == 1) else max_config_groups
    if split_kconfig:
        sym_occ: Dict[str, List[int]] = {}
        tu_idx = 0
        for cname in cfg_names:
            for t in sorted(irs[cname]["nodes"].keys()):
                nd = irs[cname]["nodes"][t]
                if nd["kind"] == "cc_object" and "include/generated/autoconf.h" in nd.get("gen_deps", []):
                    for sym in nd.get("config_syms", []):
                        sym_occ.setdefault(sym, []).append(tu_idx)
                    tu_idx += 1
        sig_to_syms: Dict[Tuple[int, ...], List[str]] = {}
        for sym, idxs in sorted(sym_occ.items()):
            sig_to_syms.setdefault(tuple(idxs), []).append(sym)
        ordered_cclasses = sorted(
            sig_to_syms.items(),
            key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0]),
        )
        if len(ordered_cclasses) <= eff_max_config_groups:
            for _sig, slist in ordered_cclasses:
                gid = f"cg_{len(config_groups):04d}"
                config_groups[gid] = sorted(slist)
                for sym in slist:
                    sym_to_cgroup[sym] = gid
        else:
            exact_config_groups = False
            tail_target = 128 if compact_mode else 256
            exact_limit = max(1, eff_max_config_groups - tail_target)
            tail_buckets = max(1, eff_max_config_groups - exact_limit)
            for _sig, slist in ordered_cclasses[:exact_limit]:
                gid = f"cg_{len(config_groups):04d}"
                config_groups[gid] = sorted(slist)
                for sym in slist:
                    sym_to_cgroup[sym] = gid
            bucket_lists: Dict[int, List[str]] = {}
            for _sig, slist in ordered_cclasses[exact_limit:]:
                for sym in slist:
                    b = int(hashlib.sha256(sym.encode("utf-8")).hexdigest()[:8], 16) % tail_buckets
                    bucket_lists.setdefault(b, []).append(sym)
            for b in sorted(bucket_lists.keys()):
                gid = f"cg_{len(config_groups):04d}"
                slist = sorted(bucket_lists[b])
                config_groups[gid] = slist
                for sym in slist:
                    sym_to_cgroup[sym] = gid
        if compact_mode and len(cfg_names) == 1 and len(config_groups) > 16:
            cg_keys = sorted(config_groups.keys())
            bsize = max(2, (len(cg_keys) + 15) // 16)
            for i in range(0, len(cg_keys), bsize):
                chunk = cg_keys[i : i + bsize]
                bid = f"cb_{len(config_bundles):02d}"
                config_bundles[bid] = [f":_{g}" for g in chunk]
                for g in chunk:
                    cg_to_bundle[g] = bid

    use_split_kconfig = bool(split_kconfig and config_groups)
    use_config_bundles = bool(use_split_kconfig and config_bundles)

    def factor_configs(syms_list: List[str], from_pkg: str) -> List[str]:
        symset = set(syms_list)
        used_cgs = sorted({sym_to_cgroup[s] for s in symset if s in sym_to_cgroup})
        recon: Set[str] = set()
        for g in used_cgs:
            recon.update(config_groups[g])
        if exact_config_groups:
            assert recon == symset, f"Lossless CONFIG_GROUP reconstruction failed: diff={recon ^ symset}"
        else:
            assert symset.issubset(recon), f"CONFIG_GROUP missing symbols: {symset - recon}"
        pfx = ":" if from_pkg == "" else "//obj:"
        if use_config_bundles:
            used_cbs = sorted({cg_to_bundle[g] for g in used_cgs})
            if len(used_cbs) == len(config_bundles):
                return [f"{pfx}__preamble", f"{pfx}_cb_all"]
            return [f"{pfx}__preamble"] + [f"{pfx}_{b}" for b in used_cbs]
        return [f"{pfx}__preamble"] + [f"{pfx}_{g}" for g in used_cgs]

    gd_occ: Dict[str, List[int]] = {}
    gd_tu_idx = 0
    for cname in cfg_names:
        for t in sorted(irs[cname]["nodes"].keys()):
            nd = irs[cname]["nodes"][t]
            if nd["kind"] == "cc_object":
                gds = [g for g in nd.get("gen_deps", []) if not (use_split_kconfig and g == "include/generated/autoconf.h")]
                for g in set(gds):
                    gd_occ.setdefault(g, []).append(gd_tu_idx)
                gd_tu_idx += 1

    gen_dep_groups: Dict[str, List[str]] = {}
    gdep_to_group: Dict[str, str] = {}
    exact_gen_dep_groups = not compact_mode
    if exact_gen_dep_groups:
        sig_to_gdeps: Dict[Tuple[int, ...], List[str]] = {}
        for g, idxs in sorted(gd_occ.items()):
            sig_to_gdeps.setdefault(tuple(idxs), []).append(g)
        for sig, glist in sorted(sig_to_gdeps.items(), key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0])):
            if len(glist) >= 2 and len(sig) >= 2:
                gid = f"gg_{len(gen_dep_groups):04d}"
                gen_dep_groups[gid] = sorted(glist)
                for g in glist:
                    gdep_to_group[g] = gid
    else:
        def _has_cc_ancestor(g_rel: str) -> bool:
            for cname in cfg_names:
                ir = irs[cname]
                owner = ir["aliases"].get(g_rel, g_rel)
                seen_a: Set[str] = set()
                stk = [owner]
                while stk:
                    cur = stk.pop()
                    if cur in seen_a:
                        continue
                    seen_a.add(cur)
                    nd_a = ir["nodes"].get(cur)
                    if not nd_a:
                        continue
                    if nd_a["kind"] == "cc_object":
                        return True
                    for d_g in nd_a.get("gen_deps", []) + nd_a.get("members", []):
                        stk.append(ir["aliases"].get(d_g, d_g))
            return False

        prepare_hdrs: List[str] = []
        rest_occ: Dict[str, List[int]] = {}
        for g, idxs in sorted(gd_occ.items()):
            is_prep_dir = g.startswith("include/generated/") or "/include/generated/" in g
            if is_prep_dir and len(idxs) >= 2 and g != "include/generated/utsversion.h" and not _has_cc_ancestor(g):
                prepare_hdrs.append(g)
            else:
                rest_occ[g] = idxs
        if len(prepare_hdrs) >= 2:
            gid = f"gg_{len(gen_dep_groups):04d}"
            gen_dep_groups[gid] = sorted(prepare_hdrs)
            for g in prepare_hdrs:
                gdep_to_group[g] = gid
        sig_to_gdeps2: Dict[Tuple[int, ...], List[str]] = {}
        for g, idxs in sorted(rest_occ.items()):
            sig_to_gdeps2.setdefault(tuple(idxs), []).append(g)
        for sig, glist in sorted(sig_to_gdeps2.items(), key=lambda kv: (-len(kv[0]) * len(kv[1]), kv[1][0])):
            if len(glist) >= 2 and len(sig) >= 2:
                gid = f"gg_{len(gen_dep_groups):04d}"
                gen_dep_groups[gid] = sorted(glist)
                for g in glist:
                    gdep_to_group[g] = gid

    def factor_gen_deps(gdeps_list: List[str], from_pkg: str) -> List[str]:
        gset = set(gdeps_list)
        used_ggs: Set[str] = set()
        direct: List[str] = []
        for g in sorted(gset):
            gg = gdep_to_group.get(g)
            if gg is not None:
                used_ggs.add(gg)
            else:
                direct.append(g)
        recon = set(direct)
        for gg in used_ggs:
            recon.update(gen_dep_groups[gg])
        if exact_gen_dep_groups:
            assert recon == gset, f"Lossless GEN_DEP_GROUP reconstruction failed: diff={recon ^ gset}"
        else:
            assert gset.issubset(recon), f"GEN_DEP_GROUP missing deps: {gset - recon}"
        pfx = ":" if from_pkg == "" else "//obj:"
        return [f"{pfx}_{gg}" for gg in sorted(used_ggs)] + [obj_dep_label(g, from_pkg) for g in direct]

    _gen_note = (
        f"rules_linux linux_kernels module extension (@{sync_label})"
        if repo_mode
        else f"run `bazel run {sync_label}`"
    )

    out_files: Dict[str, str] = {}

    # 1. Emit //_groups/
    fg_lines = [f'"""Auto-generated FLAG_GROUPS (DO NOT EDIT — {_gen_note})."""', "", "FLAG_GROUPS = {"]
    for gid in sorted(flag_groups.keys()):
        if compact_mode:
            fls = ", ".join('"' + fl.replace("\\", "\\\\").replace('"', '\\"') + '"' for fl in flag_groups[gid])
            fg_lines.append(f'    "{gid}": [{fls}],')
        else:
            fg_lines.append(f'    "{gid}": [')
            for fl in flag_groups[gid]:
                esc = fl.replace("\\", "\\\\").replace('"', '\\"')
                fg_lines.append(f'        "{esc}",')
            fg_lines.append("    ],")
    fg_lines.append("}")
    out_files["_groups/flag_groups.bzl"] = "\n".join(fg_lines) + "\n"

    hg_lines = [f'"""Auto-generated HDR_GROUPS (DO NOT EDIT — {_gen_note})."""', "", "HDR_GROUPS = {"]
    for gid in sorted(hdr_groups.keys()):
        if compact_mode:
            hs_s = ", ".join(f'"{src_label(h)}"' for h in hdr_groups[gid])
            hg_lines.append(f'    "{gid}": [{hs_s}],')
        else:
            hg_lines.append(f'    "{gid}": [')
            for h in hdr_groups[gid]:
                hg_lines.append(f'        "{src_label(h)}",')
            hg_lines.append("    ],")
    hg_lines.append("}")
    out_files["_groups/hdr_groups.bzl"] = "\n".join(hg_lines) + "\n"

    if env_groups:
        eg_lines = [f'"""Auto-generated ENV_GROUPS (DO NOT EDIT — {_gen_note})."""', "", "ENV_GROUPS = {"]
        for gid in sorted(env_groups.keys()):
            eg_lines.append(f'    "{gid}": {_format_dict(env_groups[gid], "    ")},')
        eg_lines.append("}")
        out_files["_groups/env_groups.bzl"] = "\n".join(eg_lines) + "\n"

    grp_b = [
        f"# Auto-generated shared kernel groups (DO NOT EDIT — {_gen_note}).",
        'load(":hdr_groups.bzl", "HDR_GROUPS")',
        "",
        'package(default_visibility = ["//visibility:public"])',
        "",
    ]
    for cs_def in config_setting_defs:
        grp_b.append(cs_def)
    grp_b.append("[filegroup(name = '_' + k, srcs = v) for k, v in HDR_GROUPS.items()]")
    grp_b.append("")
    out_files["_groups/BUILD.bazel"] = "\n".join(grp_b)

    # 2. Emit //obj/kconfig_groups.bzl
    kc_bzl_lines = [f'"""Auto-generated Kconfig & prepare dep groups (DO NOT EDIT — {_gen_note})."""', ""]
    if gen_dep_groups:
        kc_bzl_lines.append("GEN_DEP_GROUPS = {")
        for gid in sorted(gen_dep_groups.keys()):
            gs_s = ", ".join(f'"{obj_dep_label(g, "")}"' for g in gen_dep_groups[gid])
            kc_bzl_lines.append(f'    "{gid}": [{gs_s}],')
        kc_bzl_lines.append("}")
        kc_bzl_lines.append("")
    if use_split_kconfig:
        kc_bzl_lines.append("CONFIG_GROUPS = {")
        for gid in sorted(config_groups.keys()):
            syms_s = ", ".join(f'"{x}"' for x in config_groups[gid])
            kc_bzl_lines.append(f'    "{gid}": [{syms_s}],')
        kc_bzl_lines.append("}")
        kc_bzl_lines.append("")
    if use_config_bundles:
        kc_bzl_lines.append("CONFIG_BUNDLES = {")
        for bid in sorted(config_bundles.keys()):
            bs_s = ", ".join(f'"{x}"' for x in config_bundles[bid])
            kc_bzl_lines.append(f'    "{bid}": [{bs_s}],')
        kc_bzl_lines.append("}")
        kc_bzl_lines.append("")
    has_kc_bzl = bool(gen_dep_groups or use_split_kconfig or use_config_bundles)
    if has_kc_bzl:
        out_files["obj/kconfig_groups.bzl"] = "\n".join(kc_bzl_lines)

    # 3. Partition targets and secondary aliases into packages
    pkg_targets: Dict[str, List[str]] = {"": []}
    for tgt in sorted(all_targets):
        p = pkg_of(tgt)
        pkg_targets.setdefault(p, []).append(tgt)

    pkg_aliases: Dict[str, List[Tuple[str, str, str]]] = {}
    for sec, owner in sorted(all_aliases.items()):
        if owner == "Module.symvers" and sec.endswith(".mod.c"):
            sp = pkg_of(sec)
            owner_lbl = ":t__Module.symvers" if sp == "" else "//obj:t__Module.symvers"
            pkg_aliases.setdefault(sp, []).append((local_tname(sec, sp), owner_lbl, f"_modpost/{sec}"))
            pkg_targets.setdefault(sp, [])
        else:
            op = pkg_of(owner)
            sp = pkg_of(sec)
            assert sp == op, f"Cross-package secondary output: {sec!r} (pkg={sp!r}) owned by {owner!r} (pkg={op!r})"
            pkg_aliases.setdefault(op, []).append((local_tname(sec, op), f":{local_tname(owner, op)}", sec))
            pkg_targets.setdefault(op, [])

    modpost_out_bzl_needed = False
    modpost_out_rels_list: List[str] = []

    # 4. Emit every package under obj/
    for pkg in sorted(pkg_targets.keys()):
        used_rules: Set[str] = set()
        uses_fg = False
        uses_eg = False
        body: List[str] = []

        if pkg == "":
            used_rules.add("kernel_kconfig")
            if use_split_kconfig:
                used_rules.add("kernel_kconfig_split")
            if gen_dep_groups:
                body.append("[filegroup(name = '_' + k, srcs = v) for k, v in GEN_DEP_GROUPS.items()]")
                body.append("")

            sha_map = {c: f'"{irs[c]["meta"]["config_sha256"]}"' for c in cfg_names}
            frag_map = {c: _format_list(irs[c]["meta"]["fragments"], "    ") for c in cfg_names}
            base_cfg_map = {c: f'"{irs[c]["meta"]["base_config"]}"' for c in cfg_names}
            has_bcf = any(irs[c]["meta"].get("base_config_file") for c in cfg_names)
            bcf_map = {c: (f'"{irs[c]["meta"]["base_config_file"]}"' if irs[c]["meta"].get("base_config_file") else "None") for c in cfg_names}
            hint_str = f"re-evaluate @{sync_label} (auto-invalidated on fragment edits)" if repo_mode else f"bazel run {sync_label}"

            body.append("kernel_kconfig(")
            body.append('    name = "_kconfig",')
            body.append(f'    arch = "{first_meta["arch"]}",')
            body.append(f'    base_config = {_emit_select_expr(base_cfg_map, cfg_metas, single_cfg)},')
            if has_bcf:
                body.append(f'    base_config_file = {_emit_select_expr(bcf_map, cfg_metas, single_cfg)},')
            body.append(f'    expected_config_sha256 = {_emit_select_expr(sha_map, cfg_metas, single_cfg)},')
            body.append(f'    fragments = {_emit_select_expr(frag_map, cfg_metas, single_cfg)},')
            body.append(f'    kconfig_conf = "{src_repo_pfx}//:kconfig_conf",')
            body.append(f'    kconfig_files = ["{src_repo_pfx}//:kconfig_files"],')
            body.append(f'    kernel_version = "{first_meta["kernel_version"]}",')
            body.append('    obj_prefix = "",')
            body.append(f'    srcarch = "{first_meta["srcarch"]}",')
            body.append(f'    sync_hint = "{hint_str}",')
            body.append(")")
            for rel, og in sorted(_KCONFIG_OUTPUT_GROUPS.items()):
                body.append(f'filegroup(name = "_kconfig_{og}", srcs = [":_kconfig"], output_group = "{og}")')
            if use_split_kconfig:
                body.append("kernel_kconfig_split(")
                body.append('    name = "_kconfig_split",')
                body.append('    autoconf_h = ":_kconfig_autoconf_h",')
                body.append('    groups = CONFIG_GROUPS,')
                body.append('    obj_prefix = "",')
                body.append(")")
                body.append('filegroup(name = "__preamble", srcs = [":_kconfig_split"], output_group = "_preamble")')
                body.append("[filegroup(name = '_' + k, srcs = [':_kconfig_split'], output_group = k) for k in CONFIG_GROUPS.keys()]")
                if use_config_bundles:
                    body.append("[filegroup(name = '_' + k, srcs = v) for k, v in CONFIG_BUNDLES.items()]")
                    body.append("filegroup(name = '_cb_all', srcs = ['_' + k for k in CONFIG_BUNDLES.keys()])")
            body.append("")

        for aname, owner_lbl, og_name in pkg_aliases.get(pkg, []):
            body.append(f'filegroup(name = "{aname}", srcs = ["{owner_lbl}"], output_group = "{og_name}")')
        if pkg_aliases.get(pkg):
            body.append("")

        for tgt in pkg_targets[pkg]:
            present_cfgs = [c for c in cfg_names if tgt in irs[c]["nodes"]]
            sample = irs[present_cfgs[0]]["nodes"][tgt]
            kind = sample["kind"]
            tname = local_tname(tgt, pkg)

            if kind == "cc_object":
                used_rules.add("kernel_cc_object")
                uses_fg = True
                has_objtool_any = any(irs[c]["nodes"][tgt].get("objtool_args") is not None for c in present_cfgs)
                cc_tname = (tname + "__raw") if has_objtool_any else tname
                cc_out_rel = (tgt[:-2] + ".raw.o") if has_objtool_any else tgt

                src_exprs: Dict[str, str] = {}
                copts_exprs: Dict[str, str] = {}
                hdrs_exprs: Dict[str, str] = {}
                gen_exprs: Dict[str, str] = {}
                symver_gen_exprs: Dict[str, str] = {}
                cfg_exprs: Dict[str, str] = {}
                ib_exprs: Dict[str, str] = {}
                apfs_exprs: Dict[str, str] = {}

                for c in cfg_names:
                    nd = irs[c]["nodes"].get(tgt, sample)
                    s_lbl = src_label(nd["src_rel"]) if nd["src_tree"] == "src" else obj_dep_label(nd["src_rel"], pkg)
                    src_exprs[c] = f'"{s_lbl}"'
                    base, extra = _split_kbuild_per_file_defines(nd["copts"])
                    gid = intern_flag_group(base)
                    if extra:
                        ex_s = ", ".join('"' + x.replace("\\", "\\\\").replace('"', '\\"') + '"' for x in extra)
                        copts_exprs[c] = f'FLAG_GROUPS["{gid}"] + [{ex_s}]'
                    else:
                        copts_exprs[c] = f'FLAG_GROUPS["{gid}"]'
                    g_lbls, d_lbls = factor_hdrs(nd["src_hdrs"])
                    hdrs_exprs[c] = _format_list(g_lbls + d_lbls, "    ", compact=compact_mode)
                    if use_split_kconfig and "include/generated/autoconf.h" in nd["gen_deps"]:
                        cc_gdeps = [g for g in nd["gen_deps"] if g != "include/generated/autoconf.h"]
                        factored_cc_gdeps = factor_gen_deps(cc_gdeps, pkg)
                        gen_exprs[c] = _format_list(factored_cc_gdeps, "    ", compact=compact_mode)
                        symver_gen_exprs[c] = _format_list(
                            [obj_dep_label("include/generated/autoconf.h", pkg)] + factored_cc_gdeps,
                            "    ",
                            compact=compact_mode,
                        )
                        cfg_exprs[c] = _format_list(factor_configs(nd.get("config_syms", []), pkg), "    ", compact=compact_mode)
                    else:
                        factored_all_gdeps = factor_gen_deps(nd["gen_deps"], pkg)
                        gen_exprs[c] = _format_list(factored_all_gdeps, "    ", compact=compact_mode)
                        symver_gen_exprs[c] = gen_exprs[c]
                        cfg_exprs[c] = "[]"
                    ib_lbls = [src_label(x) for x in nd["src_incbins"]] + [obj_dep_label(x, pkg) for x in nd["gen_incbins"]]
                    ib_exprs[c] = _format_list(ib_lbls, "    ", compact=compact_mode)
                    apfs_exprs[c] = _format_dict(nd.get("apfs_restores", {}), "    ")

                body.append("kernel_cc_object(")
                body.append(f'    name = "{cc_tname}",')
                body.append(f'    copts = {_emit_select_expr(copts_exprs, cfg_metas, single_cfg)},')
                cfg_s = _emit_select_expr(cfg_exprs, cfg_metas, single_cfg)
                if cfg_s != "[]":
                    body.append(f'    config_deps = {cfg_s},')
                gen_s = _emit_select_expr(gen_exprs, cfg_metas, single_cfg)
                symver_gen_s = _emit_select_expr(symver_gen_exprs, cfg_metas, single_cfg)
                if gen_s != "[]":
                    body.append(f'    gen_deps = {gen_s},')
                hdr_s = _emit_select_expr(hdrs_exprs, cfg_metas, single_cfg)
                if hdr_s != "[]":
                    body.append(f'    hdrs = {hdr_s},')
                ib_s = _emit_select_expr(ib_exprs, cfg_metas, single_cfg)
                if ib_s != "[]":
                    body.append(f'    incbin_deps = {ib_s},')
                apfs_s = _emit_select_expr(apfs_exprs, cfg_metas, single_cfg)
                if apfs_s != "{}":
                    body.append(f'    apfs_restores = {apfs_s},')
                body.append('    obj_prefix = "",')
                body.append(f'    out_rel = "{cc_out_rel}",')
                body.append(f'    src = {_emit_select_expr(src_exprs, cfg_metas, single_cfg)},')
                body.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
                if sample["src_tree"] == "src":
                    body.append(f'    src_rel = "{sample["src_rel"]}",')
                body.append(")")

                if has_objtool_any:
                    used_rules.add("kernel_objtool")
                    ot_exprs = {
                        c: _format_list(irs[c]["nodes"].get(tgt, sample).get("objtool_args") or sample.get("objtool_args") or [], "    ", compact=compact_mode)
                        for c in cfg_names
                    }
                    body.append("kernel_objtool(")
                    body.append(f'    name = "{tname}",')
                    body.append('    obj_prefix = "",')
                    body.append(f'    objtool = "{obj_dep_label("tools/objtool/objtool", pkg)}",')
                    body.append(f'    objtool_args = {_emit_select_expr(ot_exprs, cfg_metas, single_cfg)},')
                    body.append(f'    out_rel = "{tgt}",')
                    body.append(f'    raw_obj = ":{cc_tname}",')
                    body.append(")")

                has_symver_any = any(irs[c]["nodes"].get(tgt, {}).get("symver_mode") for c in present_cfgs)
                if has_symver_any:
                    used_rules.add("kernel_symver")
                    sv_mode = next(irs[c]["nodes"][tgt]["symver_mode"] for c in present_cfgs if irs[c]["nodes"][tgt].get("symver_mode"))
                    sv_tool = "scripts/gendwarfksyms/gendwarfksyms" if sv_mode == "gendwarfksyms" else "scripts/genksyms/genksyms"
                    body.append("kernel_symver(")
                    body.append(f'    name = "{tname}__symver",')
                    body.append(f'    mode = "{sv_mode}",')
                    body.append(f'    obj = ":{tname}",')
                    body.append('    obj_prefix = "",')
                    body.append(f'    obj_rel = "{tgt}",')
                    body.append(f'    symver_tool = "{obj_dep_label(sv_tool, pkg)}",')
                    is_asm_sv = sample["src_rel"].endswith((".S", ".s"))
                    if is_asm_sv and sample.get("symver_raw_cmd"):
                        esc_cc = sample["symver_raw_cmd"].replace("\\", "\\\\").replace('"', '\\"')
                        body.append(f'    custom_cmd = "{esc_cc}",')
                        if symver_gen_s != "[]":
                            body.append(f'    gen_deps = {symver_gen_s},')
                        if hdr_s != "[]":
                            body.append(f'    hdrs = {hdr_s},')
                        body.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
                    elif sv_mode == "genksyms":
                        body.append(f'    copts = {_emit_select_expr(copts_exprs, cfg_metas, single_cfg)},')
                        if symver_gen_s != "[]":
                            body.append(f'    gen_deps = {symver_gen_s},')
                        if hdr_s != "[]":
                            body.append(f'    hdrs = {hdr_s},')
                        body.append(f'    src = {_emit_select_expr(src_exprs, cfg_metas, single_cfg)},')
                        body.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
                    body.append(")")
                body.append("")

            elif kind == "rust_crate":
                used_rules.add("kernel_rust_crate")
                has_ot = any(irs[c]["nodes"].get(tgt, {}).get("objtool_args") is not None for c in present_cfgs)
                rc_tname = (tname + "__raw") if has_ot else tname
                rc_out = (tgt[:-2] + ".raw.o") if has_ot else tgt
                rflags_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["nodes"].get(tgt, sample)["rustc_flags"]], "    ") for c in cfg_names}
                rsrc_exprs = {c: f'"{src_label(irs[c]["nodes"].get(tgt, sample)["src_rel"]) if irs[c]["nodes"].get(tgt, sample)["src_tree"] == "src" else obj_dep_label(irs[c]["nodes"].get(tgt, sample)["src_rel"], pkg)}"' for c in cfg_names}
                rsrcs_exprs = {c: _format_list([src_label(x) for x in irs[c]["nodes"].get(tgt, sample)["src_deps"]], "    ") for c in cfg_names}
                rgen_exprs = {c: _format_list([obj_dep_label(x, pkg) for x in irs[c]["nodes"].get(tgt, sample)["gen_deps"]], "    ") for c in cfg_names}
                rcrate_exprs = {c: _format_list([obj_dep_label(x, pkg) for x in irs[c]["nodes"].get(tgt, sample)["crate_deps"]], "    ") for c in cfg_names}
                body.append("kernel_rust_crate(")
                body.append(f'    name = "{rc_tname}",')
                cd_s = _emit_select_expr(rcrate_exprs, cfg_metas, single_cfg)
                if cd_s != "[]":
                    body.append(f'    crate_deps = {cd_s},')
                gd_s = _emit_select_expr(rgen_exprs, cfg_metas, single_cfg)
                if gd_s != "[]":
                    body.append(f'    gen_deps = {gd_s},')
                body.append('    obj_prefix = "",')
                body.append(f'    out_rel = "{rc_out}",')
                if sample.get("rmeta_rel"):
                    assert pkg_of(sample["rmeta_rel"]) == pkg
                    body.append(f'    rmeta_rel = "{sample["rmeta_rel"]}",')
                body.append(f'    rustc_flags = {_emit_select_expr(rflags_exprs, cfg_metas, single_cfg)},')
                body.append(f'    src = {_emit_select_expr(rsrc_exprs, cfg_metas, single_cfg)},')
                rs_s = _emit_select_expr(rsrcs_exprs, cfg_metas, single_cfg)
                if rs_s != "[]":
                    body.append(f'    srcs = {rs_s},')
                body.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
                body.append(")")
                if has_ot:
                    used_rules.add("kernel_objtool")
                    ot_exprs = {c: _format_list(irs[c]["nodes"].get(tgt, sample).get("objtool_args") or [], "    ") for c in cfg_names}
                    body.append("kernel_objtool(")
                    body.append(f'    name = "{tname}",')
                    body.append('    obj_prefix = "",')
                    body.append(f'    objtool = "{obj_dep_label("tools/objtool/objtool", pkg)}",')
                    body.append(f'    objtool_args = {_emit_select_expr(ot_exprs, cfg_metas, single_cfg)},')
                    body.append(f'    out_rel = "{tgt}",')
                    body.append(f'    raw_obj = ":{rc_tname}",')
                    body.append(")")
                body.append("")

            elif kind == "archive":
                used_rules.add("kernel_archive")
                mem_exprs = {
                    c: _format_list([obj_dep_label(m, pkg) for m in (irs[c]["nodes"][tgt]["members"] if tgt in irs[c]["nodes"] else [])], "    ", compact=compact_mode)
                    for c in cfg_names
                }
                body.append("kernel_archive(")
                body.append(f'    name = "{tname}",')
                body.append(f'    ar_flags = "{sample["ar_flags"]}",')
                body.append(f'    members = {_emit_select_expr(mem_exprs, cfg_metas, single_cfg)},')
                body.append('    obj_prefix = "",')
                body.append(f'    out_rel = "{tgt}",')
                body.append(")")
                body.append("")

            elif kind == "gen_action":
                used_rules.add("kernel_gen_action")
                cmds_exprs: Dict[str, str] = {}
                env_exprs: Dict[str, str] = {}
                deps_exprs: Dict[str, str] = {}
                raw_union_outs: List[str] = list(sample["out_rels"])
                for c in present_cfgs:
                    for o in irs[c]["nodes"][tgt]["out_rels"]:
                        if o not in raw_union_outs:
                            raw_union_outs.append(o)

                has_reloc_modc = False
                union_outs: List[str] = []
                for o in raw_union_outs:
                    if tgt == "Module.symvers" and o.endswith(".mod.c"):
                        union_outs.append(f"_modpost/{o}")
                        has_reloc_modc = True
                    else:
                        assert pkg_of(o) == pkg, f"Package boundary error: {tgt!r} (pkg={pkg!r}) declares {o!r} (pkg={pkg_of(o)!r})"
                        union_outs.append(o)

                reloc_cmd = (
                    'python3 -c "import os,shutil; '
                    '[os.makedirs(os.path.dirname(\'_modpost/\'+m),exist_ok=True) or shutil.move(m,\'_modpost/\'+m) '
                    'for m in (l.strip()[:-2]+\'.mod.c\' for l in (open(\'modules.order\') if os.path.isfile(\'modules.order\') else []) '
                    'if l.strip().endswith(\'.o\')) if os.path.isfile(m)]"'
                )

                for c in cfg_names:
                    nd = irs[c]["nodes"].get(tgt, sample)
                    c_list = list(nd["cmds"])
                    if has_reloc_modc:
                        c_list.append(reloc_cmd)
                    cmds_exprs[c] = _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in c_list], "    ")
                    ek = tuple(sorted(nd["env"].items())) if nd["env"] else ()
                    if ek and ek in env_group_to_id:
                        uses_eg = True
                        env_exprs[c] = f'ENV_GROUPS["{env_group_to_id[ek]}"]'
                    else:
                        env_exprs[c] = _format_dict(nd["env"], "    ")
                    d_lbls = [src_label(x) for x in nd["src_deps"]] + [obj_dep_label(x, pkg) for x in nd["gen_deps"]]
                    if tgt == "Module.symvers":
                        for sv_t in irs[c].get("symver_targets", []):
                            tp_sv = pkg_of(sv_t)
                            tn_sv = local_tname(sv_t, tp_sv) + "__symver"
                            d_lbls.append(f":{tn_sv}" if tp_sv == pkg else (f"//obj:{tn_sv}" if tp_sv == "" else f"//obj/{tp_sv}:{tn_sv}"))
                    elif tgt == ".vmlinux.export.c":
                        for sv_t in irs[c].get("symver_targets", []):
                            sv_nd = irs[c]["nodes"].get(sv_t, {})
                            if "-DMODULE" not in sv_nd.get("copts", []):
                                tp_sv = pkg_of(sv_t)
                                tn_sv = local_tname(sv_t, tp_sv) + "__symver"
                                d_lbls.append(f":{tn_sv}" if tp_sv == pkg else (f"//obj:{tn_sv}" if tp_sv == "" else f"//obj/{tp_sv}:{tn_sv}"))
                    if tgt == "kernel/kheaders_data.tar.xz":
                        d_lbls.append(f"{src_repo_pfx}//:headers")
                    deps_exprs[c] = _format_list(d_lbls, "    ", compact=compact_mode)

                body.append("kernel_gen_action(")
                body.append(f'    name = "{tname}",')
                body.append(f'    cmds = {_emit_select_expr(cmds_exprs, cfg_metas, single_cfg)},')
                d_s = _emit_select_expr(deps_exprs, cfg_metas, single_cfg)
                if d_s != "[]":
                    body.append(f'    deps = {d_s},')
                e_s = _emit_select_expr(env_exprs, cfg_metas, single_cfg)
                if e_s != "{}":
                    body.append(f'    env = {e_s},')
                if sample.get("link_host_elf_libs"):
                    body.append("    link_host_elf_libs = True,")
                if sample.get("linux_host"):
                    body.append("    linux_host = True,")
                body.append('    obj_prefix = "",')
                if tgt == "Module.symvers" and len(union_outs) > 32:
                    modpost_out_bzl_needed = True
                    modpost_out_rels_list = union_outs
                    body.append("    out_rels = MODPOST_OUT_RELS,")
                else:
                    body.append(f'    out_rels = {_format_list(union_outs, "    ", compact=compact_mode)},')
                body.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
                body.append(")")
                body.append("")

        _RULE_LOADS = {
            "kernel_archive": 'load("@rules_linux//linux/private:archive.bzl", "kernel_archive")',
            "kernel_cc_object": 'load("@rules_linux//linux/private:cc_object.bzl", "kernel_cc_object")',
            "kernel_gen_action": 'load("@rules_linux//linux/private:gen_action.bzl", "kernel_gen_action")',
            "kernel_kconfig": 'load("@rules_linux//linux/private:kconfig.bzl", "kernel_kconfig")',
            "kernel_kconfig_split": 'load("@rules_linux//linux/private:kconfig_split.bzl", "kernel_kconfig_split")',
            "kernel_objtool": 'load("@rules_linux//linux/private:objtool.bzl", "kernel_objtool")',
            "kernel_rust_crate": 'load("@rules_linux//linux/private:rust_crate.bzl", "kernel_rust_crate")',
            "kernel_symver": 'load("@rules_linux//linux/private:symver.bzl", "kernel_symver")',
        }
        hdr = [f"# Auto-generated Linux kernel sub-package (DO NOT EDIT — {_gen_note})."]
        for rn in sorted(used_rules):
            hdr.append(_RULE_LOADS[rn])
        if uses_fg:
            hdr.append('load("//_groups:flag_groups.bzl", "FLAG_GROUPS")')
        if uses_eg:
            hdr.append('load("//_groups:env_groups.bzl", "ENV_GROUPS")')
        if pkg == "" and has_kc_bzl:
            kc_syms = sorted(
                (["GEN_DEP_GROUPS"] if gen_dep_groups else [])
                + (["CONFIG_GROUPS"] if use_split_kconfig else [])
                + (["CONFIG_BUNDLES"] if use_config_bundles else [])
            )
            hdr.append('load(":kconfig_groups.bzl", ' + ", ".join(f'"{x}"' for x in kc_syms) + ')')
        if pkg == "" and modpost_out_bzl_needed:
            hdr.append('load(":modpost_outs.bzl", "MODPOST_OUT_RELS")')
        hdr.extend(["", 'package(default_visibility = ["//visibility:public"])', ""])

        pkg_path = "obj/BUILD.bazel" if pkg == "" else f"obj/{pkg}/BUILD.bazel"
        out_files[pkg_path] = "\n".join(hdr + body)

    if modpost_out_bzl_needed:
        mo_lines = [f'"""Auto-generated Module.symvers outputs (DO NOT EDIT — {_gen_note})."""', "", "MODPOST_OUT_RELS = ["]
        for o in modpost_out_rels_list:
            mo_lines.append(f'    "{o}",')
        mo_lines.append("]")
        out_files["obj/modpost_outs.bzl"] = "\n".join(mo_lines) + "\n"

    # 5. Emit tiny root //BUILD.bazel (Fixed Public Kernel Package Contract)
    boot_img_rel = first_meta.get("boot_image_rel", "vmlinux")
    if boot_img_rel not in all_targets and boot_img_rel not in all_aliases:
        boot_img_rel = "vmlinux"

    mod_c_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["sdk"]["module_c_flags"]], "    ") for c in cfg_names}
    mod_a_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["sdk"]["module_a_flags"]], "    ") for c in cfg_names}
    mod_ld_exprs = {c: _format_list([x.replace("\\", "\\\\").replace('"', '\\"') for x in irs[c]["sdk"]["module_ld_flags"]], "    ") for c in cfg_names}
    mod_ot_exprs = {c: _format_list(irs[c]["sdk"]["module_objtool_flags"], "    ") for c in cfg_names}
    dtb_exprs = {c: _format_list([obj_dep_label(d, None) for d in irs[c].get("in_tree_dtbs", [])], "    ", compact=compact_mode) for c in cfg_names}
    sdk_gen_hdrs = sorted({h for c in cfg_names for h in irs[c]["sdk"]["generated_headers"]})

    seen_ko_alias: Dict[str, str] = {}
    for c in cfg_names:
        for ko in irs[c]["in_tree_kos"]:
            aname = re.sub(r"[^a-zA-Z0-9_]", "_", ko.split("/")[-1])
            if aname not in seen_ko_alias:
                seen_ko_alias[aname] = obj_dep_label(ko, None)

    use_mod_bzl = len(seen_ko_alias) > 32
    if use_mod_bzl:
        ma_lines = [f'"""Auto-generated in-tree module list & aliases (DO NOT EDIT — {_gen_note})."""', ""]
        if single_cfg:
            ma_lines.append("MODULES = [")
            for ko in first_ir["in_tree_kos"]:
                ma_lines.append(f'    "{obj_dep_label(ko, None)}",')
            ma_lines.append("]")
            ma_lines.append("")
        ma_lines.append("MODULE_ALIASES = {")
        for k, v in sorted(seen_ko_alias.items()):
            ma_lines.append(f'    "{k}": "{v}",')
        ma_lines.append("}")
        out_files["module_aliases.bzl"] = "\n".join(ma_lines) + "\n"

    ko_exprs = {c: _format_list([obj_dep_label(k, None) for k in irs[c]["in_tree_kos"]], "    ", compact=compact_mode) for c in cfg_names}
    ko_s = "MODULES" if (use_mod_bzl and single_cfg) else _emit_select_expr(ko_exprs, cfg_metas, single_cfg)

    r_lines: List[str] = [
        f"# Auto-generated Linux kernel public contract (DO NOT EDIT — {_gen_note}).",
        'load("@rules_linux//linux/private:packaging.bzl", "linux_uapi_headers")',
        'load("@rules_linux//linux/private:sdk.bzl", "kernel_sdk")',
    ]
    if use_mod_bzl:
        r_lines.append('load(":module_aliases.bzl", "MODULES", "MODULE_ALIASES")' if single_cfg else 'load(":module_aliases.bzl", "MODULE_ALIASES")')
    r_lines.extend([
        "",
        'package(default_visibility = ["//visibility:public"])',
        "",
        "exports_files(['compile_commands_manifest.json'])",
        "",
        "kernel_sdk(",
        '    name = "kernel",',
        f'    arch = "{first_meta["arch"]}",',
        f'    bpftool = "{src_repo_pfx}//:bpftool",',
        '    compile_commands_manifest = ":compile_commands_manifest.json",',
        f'    dtb_headers = ["{src_repo_pfx}//:dtb_headers"],',
    ])
    dtb_s = _emit_select_expr(dtb_exprs, cfg_metas, single_cfg)
    if dtb_s != "[]":
        r_lines.append(f'    dtbs = {dtb_s},')
    r_lines.append(f'    generated_headers = {_format_list([obj_dep_label(h, None) for h in sdk_gen_hdrs], "    ", compact=compact_mode)},')
    r_lines.append(f'    image = "{obj_dep_label(boot_img_rel, None)}",')
    r_lines.append('    kconfig = "//obj:_kconfig",')
    r_lines.append(f'    kernel_release = "{obj_dep_label("include/config/kernel.release", None)}",')
    r_lines.append(f'    kernel_version = "{first_meta["kernel_version"]}",')
    if "scripts/mod/modpost" in all_targets:
        r_lines.append(f'    modpost = "{obj_dep_label("scripts/mod/modpost", None)}",')
    r_lines.append(f'    module_a_flags = {_emit_select_expr(mod_a_exprs, cfg_metas, single_cfg)},')
    r_lines.append(f'    module_c_flags = {_emit_select_expr(mod_c_exprs, cfg_metas, single_cfg)},')
    mc_rel = first_ir["sdk"].get("module_common_o_rel", "")
    if mc_rel:
        r_lines.append(f'    module_common_o = "{obj_dep_label(mc_rel, None)}",')
    r_lines.append(f'    module_ld_flags = {_emit_select_expr(mod_ld_exprs, cfg_metas, single_cfg)},')
    if "scripts/module.lds" in all_targets:
        r_lines.append(f'    module_lds = "{obj_dep_label("scripts/module.lds", None)}",')
    r_lines.append(f'    module_objtool_flags = {_emit_select_expr(mod_ot_exprs, cfg_metas, single_cfg)},')
    if "Module.symvers" in all_targets:
        r_lines.append(f'    module_symvers = "{obj_dep_label("Module.symvers", None)}",')
    r_lines.append(f'    modules = {ko_s},')
    if "modules.builtin" in all_targets:
        r_lines.append(f'    modules_builtin = "{obj_dep_label("modules.builtin", None)}",')
    if "modules.builtin.modinfo" in all_targets:
        r_lines.append(f'    modules_builtin_modinfo = "{obj_dep_label("modules.builtin.modinfo", None)}",')
    if "modules.builtin.ranges" in all_targets:
        r_lines.append(f'    modules_builtin_ranges = "{obj_dep_label("modules.builtin.ranges", None)}",')
    if "modules.order" in all_targets:
        r_lines.append(f'    modules_order = "{obj_dep_label("modules.order", None)}",')
    if first_ir["sdk"].get("has_objtool"):
        r_lines.append(f'    objtool = "{obj_dep_label("tools/objtool/objtool", None)}",')
    if first_ir["sdk"].get("has_resolve_btfids"):
        r_lines.append(f'    resolve_btfids = "{obj_dep_label("tools/bpf/resolve_btfids/resolve_btfids", None)}",')
    if first_ir["sdk"].get("has_genksyms"):
        r_lines.append(f'    genksyms = "{obj_dep_label("scripts/genksyms/genksyms", None)}",')
    if first_ir["sdk"].get("has_gendwarfksyms"):
        r_lines.append(f'    gendwarfksyms = "{obj_dep_label("scripts/gendwarfksyms/gendwarfksyms", None)}",')
    mv_mode = first_ir["sdk"].get("modversions_mode", "")
    if mv_mode:
        r_lines.append(f'    modversions_mode = "{mv_mode}",')
    mp_flags = first_ir["sdk"].get("modpost_flags", ["-M"])
    r_lines.append(f'    modpost_flags = {_format_list(mp_flags, "    ")},')
    if first_ir["sdk"].get("module_btf_enabled"):
        r_lines.append("    module_btf_enabled = True,")
        r_lines.append(f'    module_btf_flags = {_format_list(first_ir["sdk"].get("module_btf_flags", []), "    ")},')
    if first_ir["sdk"].get("has_sign_file"):
        r_lines.append(f'    sign_file = "{obj_dep_label("scripts/sign-file", None)}",')
    else:
        r_lines.append(f'    sign_file = "{src_repo_pfx}//:sign_file",')
    if first_ir["sdk"].get("rust_target_json"):
        r_lines.append(f'    rust_target_json = "{obj_dep_label(first_ir["sdk"]["rust_target_json"], None)}",')
    if first_ir["sdk"].get("rust_rmetas"):
        r_lines.append(f'    rust_rmetas = {_format_list([obj_dep_label(x, None) for x in first_ir["sdk"]["rust_rmetas"]], "    ")},')
    if first_ir["sdk"].get("rust_proc_macros"):
        r_lines.append(f'    rust_proc_macros = {_format_list([obj_dep_label(x, None) for x in first_ir["sdk"]["rust_proc_macros"]], "    ")},')
    if first_ir["sdk"].get("rust_generated_rs"):
        r_lines.append(f'    rust_generated_rs = {_format_list([obj_dep_label(x, None) for x in first_ir["sdk"]["rust_generated_rs"]], "    ")},')
    if first_ir["sdk"].get("rust_module_flags"):
        r_lines.append(f'    rust_module_flags = {_format_list([x.replace("\\", "\\\\").replace(chr(34), "\\" + chr(34)) for x in first_ir["sdk"]["rust_module_flags"]], "    ")},')
    r_lines.append(f'    source_files = ["{src_repo_pfx}//:source"],')
    r_lines.append(f'    source_headers = ["{src_repo_pfx}//:headers"],')
    r_lines.append(f'    srcarch = "{first_meta["srcarch"]}",')
    r_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
    r_lines.append(f'    system_map = "{obj_dep_label("System.map", None)}",')
    r_lines.append(f'    vmlinux = "{obj_dep_label("vmlinux", None)}",')
    r_lines.append(")")
    r_lines.append("")
    r_lines.append('alias(name = "sdk", actual = ":kernel")')
    r_lines.append(f'alias(name = "image", actual = "{obj_dep_label(boot_img_rel, None)}")')
    boot_alias_name = boot_img_rel.split("/")[-1]
    if boot_alias_name not in ("vmlinux", "image", "kernel", "sdk"):
        r_lines.append(f'alias(name = "{boot_alias_name}", actual = "{obj_dep_label(boot_img_rel, None)}")')
    r_lines.append(f'alias(name = "vmlinux", actual = "{obj_dep_label("vmlinux", None)}")')
    r_lines.append('alias(name = "config", actual = "//obj:_kconfig_config")')
    r_lines.append(f'alias(name = "system_map", actual = "{obj_dep_label("System.map", None)}")')
    r_lines.append(f'alias(name = "kernel_release", actual = "{obj_dep_label("include/config/kernel.release", None)}")')
    if "Module.symvers" in all_targets:
        r_lines.append(f'alias(name = "module_symvers", actual = "{obj_dep_label("Module.symvers", None)}")')
    r_lines.append(f'filegroup(name = "modules", srcs = {ko_s})')
    if "modules.order" in all_targets:
        r_lines.append(f'alias(name = "modules_order", actual = "{obj_dep_label("modules.order", None)}")')
    if "modules.builtin" in all_targets:
        r_lines.append(f'alias(name = "modules_builtin", actual = "{obj_dep_label("modules.builtin", None)}")')
    if "modules.builtin.modinfo" in all_targets:
        r_lines.append(f'alias(name = "modules_builtin_modinfo", actual = "{obj_dep_label("modules.builtin.modinfo", None)}")')
    if "modules.builtin.ranges" in all_targets:
        r_lines.append(f'alias(name = "modules_builtin_ranges", actual = "{obj_dep_label("modules.builtin.ranges", None)}")')
    if use_mod_bzl:
        r_lines.append("[alias(name = k, actual = v) for k, v in MODULE_ALIASES.items()]")
    else:
        for k, v in sorted(seen_ko_alias.items()):
            r_lines.append(f'alias(name = "{k}", actual = "{v}")')
    r_lines.append(f'filegroup(name = "dtbs", srcs = {_emit_select_expr(dtb_exprs, cfg_metas, single_cfg)})')
    r_lines.append("linux_uapi_headers(")
    r_lines.append('    name = "uapi_headers",')
    r_lines.append(f'    arch = "{first_meta["arch"]}",')
    r_lines.append(f'    srcarch = "{first_meta["srcarch"]}",')
    r_lines.append(f'    srctree_anchor = "{src_repo_pfx}//:Makefile",')
    r_lines.append(f'    uapi_files = ["{src_repo_pfx}//:uapi_files"],')
    r_lines.append(")")
    r_lines.append("")

    out_files["BUILD.bazel"] = "\n".join(r_lines)
    return out_files


def build_compile_commands_manifest_json(irs: Dict[str, Dict[str, Any]]) -> str:
    """Builds compact JSON manifest of kernel compile units for zero-rebuild compile_commands.json."""
    first_ir = irs[sorted(irs.keys())[0]]
    fg_map: Dict[Tuple[str, ...], str] = {}
    fgs: Dict[str, List[str]] = {}
    units: List[Dict[str, Any]] = []
    for t in sorted(first_ir["nodes"].keys()):
        nd = first_ir["nodes"][t]
        if nd["kind"] != "cc_object":
            continue
        base, extra = _split_kbuild_per_file_defines(nd["copts"])
        gid = fg_map.get(base)
        if gid is None:
            gid = f"fg_{len(fgs):04d}"
            fg_map[base] = gid
            fgs[gid] = list(base)
        units.append({"src_tree": nd["src_tree"], "src_rel": nd["src_rel"], "out_rel": t, "fg": gid, "extra": extra})
    return json.dumps({"flag_groups": fgs, "units": units}, separators=(",", ":"))
