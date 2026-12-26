"""Zero-shell rust-project.json generator for Rust-for-Linux + out-of-tree linux_rust_module IDE support."""

import argparse
import json
import os
import sys
from typing import Any, Dict, List


def build_rust_project_dict(spec: Dict[str, Any], ws_root: str) -> Dict[str, Any]:
    srctree = spec["srctree"]
    objtree = spec["objtree"]
    rust_lib_src = spec.get("rust_lib_src", "")
    cfgs = list(spec.get("cfgs", []))
    edition = spec.get("edition", "2021")
    is_6_18 = bool(spec.get("has_pin_init", False))

    crates: List[Dict[str, Any]] = []
    idx: Dict[str, int] = {}

    def add_crate(
        name: str,
        root_module: str,
        deps: List[str],
        is_proc_macro: bool = False,
        proc_macro_dylib_path: str = "",
        extra_cfgs: List[str] = (),
        crate_edition: str = "",
    ) -> int:
        c: Dict[str, Any] = {
            "display_name": name,
            "root_module": root_module,
            "edition": crate_edition or edition,
            "deps": [{"crate": idx[d], "name": d} for d in deps if d in idx],
            "cfg": cfgs + list(extra_cfgs),
            "is_workspace_member": name not in ("core", "compiler_builtins"),
            "is_proc_macro": is_proc_macro,
            "env": {"OBJTREE": objtree},
        }
        if is_proc_macro and proc_macro_dylib_path:
            c["proc_macro_dylib_path"] = proc_macro_dylib_path
        i = len(crates)
        crates.append(c)
        idx[name] = i
        return i

    if rust_lib_src:
        add_crate("core", os.path.join(rust_lib_src, "core/src/lib.rs"), [], extra_cfgs=["no_fp_fmt_parse"])
    else:
        add_crate("core", os.path.join(srctree, "rust/core/src/lib.rs"), [], extra_cfgs=["no_fp_fmt_parse"])

    add_crate("compiler_builtins", os.path.join(srctree, "rust/compiler_builtins.rs"), ["core"])
    add_crate("ffi", os.path.join(srctree, "rust/ffi.rs"), ["core"])
    add_crate(
        "macros",
        os.path.join(srctree, "rust/macros/lib.rs"),
        [],
        is_proc_macro=True,
        proc_macro_dylib_path=spec.get("macros_dylib", ""),
    )
    add_crate("build_error", os.path.join(srctree, "rust/build_error.rs"), ["core"])
    add_crate("bindings", os.path.join(srctree, "rust/bindings/lib.rs"), ["core", "ffi"])
    add_crate("uapi", os.path.join(srctree, "rust/uapi/lib.rs"), ["core", "ffi"])

    kernel_deps = ["core", "macros", "build_error", "bindings", "uapi", "ffi"]
    if is_6_18:
        add_crate(
            "pin_init_internal",
            os.path.join(srctree, "rust/pin-init/internal/src/lib.rs"),
            [],
            is_proc_macro=True,
            proc_macro_dylib_path=spec.get("pin_init_internal_dylib", ""),
            extra_cfgs=["kernel"],
        )
        add_crate(
            "pin_init",
            os.path.join(srctree, "rust/pin-init/src/lib.rs"),
            ["core", "pin_init_internal"],
            extra_cfgs=["kernel"],
        )
        kernel_deps.append("pin_init")

    add_crate("kernel", os.path.join(srctree, "rust/kernel/lib.rs"), kernel_deps)

    for mod in spec.get("modules", []):
        m_deps = ["core", "kernel", "macros"]
        if is_6_18:
            m_deps.append("pin_init")
        root_p = mod["crate_root"]
        if not os.path.isabs(root_p):
            root_p = os.path.join(ws_root, root_p)
        add_crate(mod["modname"], root_p, m_deps, extra_cfgs=["MODULE"])

    res: Dict[str, Any] = {"crates": crates}
    if rust_lib_src:
        res["sysroot_src"] = rust_lib_src
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate rust-project.json for rules_linux")
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default="", help="Output path (defaults to $BUILD_WORKSPACE_DIRECTORY/rust-project.json)")
    args = ap.parse_args()

    ws_root = os.environ.get("BUILD_WORKSPACE_DIRECTORY", os.getcwd())
    with open(args.config, "r", encoding="utf-8") as f:
        spec = json.load(f)

    # Parse --cfg=... entries from rustc_cfg file if provided
    rustc_cfg_path = spec.get("rustc_cfg_file", "")
    if rustc_cfg_path and os.path.isfile(rustc_cfg_path):
        cfgs = list(spec.get("cfgs", []))
        with open(rustc_cfg_path, "r", encoding="utf-8", errors="ignore") as f:
            for ln in f:
                s = ln.strip()
                if s.startswith("--cfg="):
                    cfgs.append(s[6:])
        spec["cfgs"] = cfgs

    doc = build_rust_project_dict(spec, ws_root)
    out_path = args.out or os.path.join(ws_root, "rust-project.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
    print(f"[rules_linux] wrote {out_path} ({len(doc['crates'])} crates)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
