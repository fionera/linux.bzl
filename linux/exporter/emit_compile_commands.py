"""Zero-shell generator for compile_commands.json (clangd IDE support across kernel + external modules)."""

import argparse
import json
import os
import sys
from typing import Any, Dict, List


def build_compile_commands_list(cfg: Dict[str, Any], ws_root: str) -> List[Dict[str, Any]]:
    """Merges kernel compile-units manifest + out-of-tree module/library JSON fragments."""
    execroot = os.path.join(ws_root, "bazel-workspace")
    if not os.path.isdir(execroot):
        execroot = ws_root
    srctree = cfg.get("srctree", "")
    objtree = cfg.get("objtree", "")
    cc = cfg.get("cc", "clang")
    cc_prefix = cfg.get("cc_prefix_flags", [])

    entries: List[Dict[str, Any]] = []
    seen = set()

    # 1. Kernel compile units (from compact manifest emitted at sync time — zero rebuild!)
    manifest_path = cfg.get("kernel_manifest", "")
    if manifest_path and os.path.isfile(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as f:
            mdata = json.load(f)
        flag_groups = mdata.get("flag_groups", {})
        for u in mdata.get("units", []):
            src_rel = u["src_rel"]
            src_tree = u.get("src_tree", "src")
            src_path = os.path.join(srctree if src_tree == "src" else objtree, src_rel)
            base_flags = flag_groups.get(u.get("fg", ""), [])
            extra_flags = u.get("extra", [])
            args = [cc] + list(cc_prefix)
            for fl in list(base_flags) + list(extra_flags):
                args.append(fl.replace("{{SRCTREE}}", srctree).replace("{{OBJTREE}}", objtree))
            args.extend(["-c", src_path, "-o", os.path.join(objtree, u["out_rel"])])
            key = (src_path, u["out_rel"])
            if key not in seen:
                seen.add(key)
                entries.append({
                    "directory": execroot,
                    "file": os.path.join(execroot, src_path) if not os.path.isabs(src_path) else src_path,
                    "arguments": args,
                })

    # 2. Out-of-tree linux_cc_module & linux_cc_library fragments
    for frag_path in cfg.get("fragment_files", []):
        if not os.path.isfile(frag_path):
            continue
        with open(frag_path, "r", encoding="utf-8") as f:
            frags = json.load(f)
        for item in frags:
            fp = item["file"]
            key = (fp, " ".join(item.get("arguments", [])))
            if key not in seen:
                seen.add(key)
                entries.append({
                    "directory": execroot,
                    "file": os.path.join(execroot, fp) if not os.path.isabs(fp) else fp,
                    "arguments": item["arguments"],
                })

    return entries


def main() -> int:
    ap = argparse.ArgumentParser(description="Emit compile_commands.json for clangd")
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default="", help="Output path (defaults to <workspace>/compile_commands.json)")
    args = ap.parse_args()

    ws_root = os.environ.get("BUILD_WORKSPACE_DIRECTORY", os.getcwd())
    rf_root = os.environ.get("RL_RUNFILES_ROOT", "")
    with open(args.config, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    def resolve_rf(p: str) -> str:
        if not p or os.path.isabs(p):
            return p
        cand = os.path.join(rf_root, "_main", p) if rf_root else p
        if os.path.isfile(cand):
            return cand
        if p.startswith("../") and rf_root:
            cand2 = os.path.join(rf_root, p[3:])
            if os.path.isfile(cand2):
                return cand2
        return p

    cfg["kernel_manifest"] = resolve_rf(cfg.get("kernel_manifest", ""))
    cfg["fragment_files"] = [resolve_rf(p) for p in cfg.get("fragment_files", [])]

    entries = build_compile_commands_list(cfg, ws_root)
    out_path = args.out if args.out else os.path.join(ws_root, "compile_commands.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2)
        f.write("\n")
    print(f"[rules_linux] wrote {out_path} ({len(entries)} compile commands)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
