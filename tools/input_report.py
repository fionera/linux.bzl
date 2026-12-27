"""Zero-Go Bazel aquery action input-fanout, byte-accounting, and zero-shell CI audit report."""

import argparse
import json
import os
import statistics
import sys
from collections import Counter
from typing import Any, Dict, List, Set


def analyze_aquery(data: Dict[str, Any], execroot: str = "") -> Dict[str, Any]:
    artifacts = {a["id"]: a for a in data.get("artifacts", [])}
    path_frags = {p["id"]: p for p in data.get("pathFragments", [])}
    dep_sets = {d["id"]: d for d in data.get("depSetOfFiles", [])}

    frag_cache: Dict[int, str] = {}

    def resolve_path(frag_id: int) -> str:
        if frag_id in frag_cache:
            return frag_cache[frag_id]
        parts: List[str] = []
        cur = frag_id
        while cur:
            pf = path_frags.get(cur)
            if not pf:
                break
            parts.append(pf.get("label", ""))
            cur = pf.get("parentId", 0)
        res = "/".join(reversed(parts))
        frag_cache[frag_id] = res
        return res

    art_path: Dict[int, str] = {}
    for aid, a in artifacts.items():
        art_path[aid] = resolve_path(a.get("pathFragmentId", 0))

    ds_cache: Dict[int, Set[int]] = {}

    def expand_depset(ds_id: int) -> Set[int]:
        if ds_id in ds_cache:
            return ds_cache[ds_id]
        out: Set[int] = set()
        stack = [ds_id]
        seen = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            if cur in ds_cache:
                out.update(ds_cache[cur])
                continue
            ds = dep_sets.get(cur)
            if not ds:
                continue
            for aid in ds.get("directArtifactIds", []):
                out.add(aid)
            for tid in ds.get("transitiveDepSetIds", []):
                stack.append(tid)
        ds_cache[ds_id] = out
        return out

    actions = data.get("actions", [])
    # Map output artifact -> producing action index for producer-fanout analysis
    art_producer: Dict[int, int] = {}
    for idx, act in enumerate(actions):
        for oid in act.get("outputIds", []):
            art_producer[oid] = idx

    mnemonics: Counter = Counter()
    genrules = 0
    bad_shell_argv0: List[Dict[str, str]] = []
    cc_input_counts: List[int] = []
    cc_producer_counts: List[int] = []
    unique_cc_arts: Set[int] = set()

    for act in actions:
        m = act.get("mnemonic", "")
        mnemonics[m] += 1
        if m == "Genrule":
            genrules += 1
        argv = act.get("arguments", [])
        if argv and argv[0] in ("/none", "/bin/sh", "/bin/bash", "/usr/bin/env"):
            bad_shell_argv0.append({"mnemonic": m, "argv0": argv[0]})

        if m in ("KernelCcCompile", "KernelRustCompile"):
            in_arts: Set[int] = set()
            for ds_id in act.get("inputDepSetIds", []):
                in_arts.update(expand_depset(ds_id))
            cc_input_counts.append(len(in_arts))
            unique_cc_arts.update(in_arts)
            prods = {art_producer[a] for a in in_arts if a in art_producer}
            cc_producer_counts.append(len(prods))

    # Optional deduplicated materialized byte accounting when --execroot is supplied
    total_unique_bytes = 0
    counted_files = 0
    if execroot:
        for aid in unique_cc_arts:
            rel = art_path.get(aid, "")
            if not rel:
                continue
            full = os.path.join(execroot, rel)
            try:
                st = os.stat(full)
                if os.path.isfile(full):
                    total_unique_bytes += st.st_size
                    counted_files += 1
            except OSError:
                pass

    def pct(vals: List[int], p: float) -> int:
        if not vals:
            return 0
        s = sorted(vals)
        return s[min(len(s) - 1, int(len(s) * p))]

    return {
        "total_actions": len(actions),
        "genrules": genrules,
        "bad_shell_argv0": bad_shell_argv0,
        "kernel_mnemonics": {k: v for k, v in sorted(mnemonics.items()) if k.startswith("Kernel")},
        "compile_actions": len(cc_input_counts),
        "compile_inputs": {
            "min": min(cc_input_counts) if cc_input_counts else 0,
            "p50": pct(cc_input_counts, 0.50),
            "p90": pct(cc_input_counts, 0.90),
            "max": max(cc_input_counts) if cc_input_counts else 0,
            "mean": round(statistics.mean(cc_input_counts), 1) if cc_input_counts else 0.0,
        },
        "compile_producer_fanout": {
            "p50": pct(cc_producer_counts, 0.50),
            "p90": pct(cc_producer_counts, 0.90),
            "max": max(cc_producer_counts) if cc_producer_counts else 0,
        },
        "unique_compile_input_artifacts": len(unique_cc_arts),
        "materialized_unique_bytes": total_unique_bytes,
        "materialized_files_stat": counted_files,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="rules_linux aquery input-fanout & zero-shell audit report")
    ap.add_argument("--aquery-json", default="-", help="Path to `bazel aquery --output=jsonproto` JSON (or '-' for stdin)")
    ap.add_argument("--execroot", default="", help="Optional Bazel execroot path for deduplicated byte accounting")
    ap.add_argument("--json-out", default="", help="Optional path to write full JSON report")
    ap.add_argument("--fail-on-shell", action="store_true", help="Exit 1 if any Genrule or shell argv[0] is found")
    ap.add_argument("--max-p90-inputs", type=int, default=0, help="Optional CI budget gate on p90 KernelCcCompile inputs")
    args = ap.parse_args()

    if args.aquery_json == "-":
        data = json.load(sys.stdin)
    else:
        with open(args.aquery_json, "r", encoding="utf-8") as f:
            data = json.load(f)

    report = analyze_aquery(data, execroot = args.execroot)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent = 2)
            f.write("\n")

    ci = report["compile_inputs"]
    pf = report["compile_producer_fanout"]
    print(
        f"[rules_linux input_report] total_actions={report['total_actions']} | "
        f"Genrule={report['genrules']} | shell_argv0={len(report['bad_shell_argv0'])}"
    )
    print(
        f"  compile_actions={report['compile_actions']} | "
        f"inputs min={ci['min']} p50={ci['p50']} p90={ci['p90']} max={ci['max']} mean={ci['mean']} | "
        f"producer_fanout p50={pf['p50']} p90={pf['p90']} max={pf['max']}"
    )
    if args.execroot:
        mb = report["materialized_unique_bytes"] / (1024 * 1024)
        print(
            f"  unique_compile_artifacts={report['unique_compile_input_artifacts']} | "
            f"deduplicated_materialized={mb:.2f} MiB ({report['materialized_files_stat']} files)"
        )

    if args.fail_on_shell and (report["genrules"] > 0 or report["bad_shell_argv0"]):
        print("FAIL: zero-shell hermeticity violation detected!", file = sys.stderr)
        return 1
    if args.max_p90_inputs > 0 and ci["p90"] > args.max_p90_inputs:
        print(f"FAIL: p90 compile inputs ({ci['p90']}) exceeded budget ({args.max_p90_inputs})!", file = sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
