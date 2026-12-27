"""Reproducible Bzlmod repository rule generating static Linux kernel Bazel build graphs with zero checked-in files."""

def _parse_apfs_metadata(meta_txt):
    """Parses CASE_SAFE_ENABLED & CASE_RENAME_RESTORE from linux_source_repository's metadata.bzl."""
    if "CASE_SAFE_ENABLED = True" not in meta_txt:
        return {}
    canon_to_renamed = {}
    in_map = False
    for line in meta_txt.splitlines():
        s = line.strip()
        if s.startswith("CASE_RENAME_RESTORE = {"):
            in_map = True
            continue
        if in_map:
            if s == "}":
                break
            if '": "' in s:
                left, right = s.split('": "', 1)
                renamed = left.lstrip('"')
                canon = right.rstrip('",')
                if canon and renamed:
                    canon_to_renamed[canon] = renamed
    return canon_to_renamed

def _kernel_graph_repository_impl(repository_ctx):
    # Resolve all paths upfront before executing to avoid Skyframe restarts
    py_bin = repository_ctx.path(repository_ctx.attr._python)
    manifest_path = repository_ctx.path(repository_ctx.attr._trace_tools_manifest)
    trace_script = repository_ctx.path(repository_ctx.attr._trace_script)
    norm_script = repository_ctx.path(repository_ctx.attr._normalize_script)
    scan_script = repository_ctx.path(repository_ctx.attr._scan_script)
    emit_script = repository_ctx.path(repository_ctx.attr._emit_script)

    stubs = {
        "empty_c": str(repository_ctx.path(repository_ctx.attr._stub_empty_c)),
        "empty_mod_c": str(repository_ctx.path(repository_ctx.attr._stub_empty_mod_c)),
        "x86": str(repository_ctx.path(repository_ctx.attr._stub_x86)),
        "arm64": str(repository_ctx.path(repository_ctx.attr._stub_arm64)),
        "arm": str(repository_ctx.path(repository_ctx.attr._stub_arm)),
        "riscv": str(repository_ctx.path(repository_ctx.attr._stub_riscv)),
    }

    src_makefile = repository_ctx.path(repository_ctx.attr.source)
    srctree = src_makefile.dirname
    frag_paths = [repository_ctx.path(l) for l in repository_ctx.attr.fragments]
    bcf_paths = [repository_ctx.path(l) for l in repository_ctx.attr.base_config_files]
    gcc_paths = [repository_ctx.path(l) for l in repository_ctx.attr.gcc_repos]

    # Watch every input so edits to fragments, base configs, source, or exporter auto-invalidate cleanly
    repository_ctx.watch(src_makefile)
    repository_ctx.watch(manifest_path)
    for sc in (trace_script, norm_script, scan_script, emit_script):
        repository_ctx.watch(sc)
    for fp in frag_paths:
        repository_ctx.watch(fp)
    for bp in bcf_paths:
        repository_ctx.watch(bp)

    apfs_map = {}
    meta_path = srctree.get_child("metadata.bzl")
    if meta_path.exists:
        repository_ctx.watch(meta_path)
        apfs_map = _parse_apfs_metadata(repository_ctx.read(meta_path))

    # Build canonical source_repo prefix (works in ANY consumer module regardless of repo renames!)
    src_repo_name = repository_ctx.attr.source.repo_name
    source_repo_canonical = "@@" + src_repo_name

    raw_configs = json.decode(repository_ctx.attr.configs_json)
    resolved_configs = {}
    for cname, cfg in raw_configs.items():
        f_idxs = cfg["fragment_indices"]
        c_frag_paths = [str(frag_paths[i]) for i in f_idxs]
        c_frag_labels = [str(repository_ctx.attr.fragments[i]) for i in f_idxs]
        bcf_idx = cfg["base_config_file_idx"]
        bcf_path = str(bcf_paths[bcf_idx]) if bcf_idx >= 0 else ""
        bcf_label = str(repository_ctx.attr.base_config_files[bcf_idx]) if bcf_idx >= 0 else ""
        gcc_idx = cfg["gcc_idx"]
        gcc_bin_dir = ""
        if gcc_idx >= 0:
            gp = gcc_paths[gcc_idx]
            if gp.basename in ("BUILD", "BUILD.bazel", "REPO.bazel"):
                gcc_bin_dir = str(gp.dirname) + "/bin"
            else:
                gcc_bin_dir = str(gp.dirname)
        resolved_configs[cname] = {
            "arch": cfg["arch"],
            "srcarch": cfg["srcarch"],
            "kernel_version": cfg["kernel_version"],
            "compiler": cfg["compiler"],
            "variant": cfg["variant"],
            "base_config": cfg["base_config"],
            "base_config_file_path": bcf_path,
            "base_config_file_label": bcf_label,
            "fragment_paths": c_frag_paths,
            "fragment_labels": c_frag_labels,
            "targets": cfg["targets"],
            "gcc_bin_dir": gcc_bin_dir,
        }

    out_dir = repository_ctx.path(".")
    spec_file = "repo_spec.json"
    repository_ctx.file(
        spec_file,
        json.encode_indent({
            "source_repo": source_repo_canonical,
            "srctree": str(srctree),
            "repo_name": repository_ctx.attr.display_name or repository_ctx.name,
            "trace_tools_manifest": str(manifest_path),
            "stubs": stubs,
            "apfs_canon_to_renamed": apfs_map,
            "stub_cc": repository_ctx.attr.stub_cc,
            "split_kconfig": repository_ctx.attr.split_kconfig,
            "configs": resolved_configs,
        }),
        executable = False,
    )

    repository_ctx.report_progress("Tracing Linux Kbuild graph for @{}".format(repository_ctx.attr.display_name or repository_ctx.name))
    res = repository_ctx.execute(
        [
            str(py_bin),
            str(trace_script),
            "--repo-mode",
            "--config",
            str(repository_ctx.path(spec_file)),
            "--out-dir",
            str(out_dir),
        ],
        environment = {
            "HOME": str(out_dir),
            "PATH": "/none",
            "BAZEL_SH": "/none",
            "LC_ALL": "C",
            "LANG": "C",
            "TZ": "UTC",
        },
        timeout = 1800,
    )
    repository_ctx.delete(spec_file)
    if res.return_code != 0:
        fail("linux_kernels failed while tracing @{} (rc={}):\nSTDOUT:\n{}\nSTDERR:\n{}".format(
            repository_ctx.attr.display_name or repository_ctx.name,
            res.return_code,
            res.stdout,
            res.stderr,
        ))

    if hasattr(repository_ctx, "repo_metadata"):
        return repository_ctx.repo_metadata(reproducible = True)
    return None

kernel_graph_repository = repository_rule(
    implementation = _kernel_graph_repository_impl,
    attrs = {
        "display_name": attr.string(default = ""),
        "source": attr.label(mandatory = True),
        "configs_json": attr.string(mandatory = True),
        "fragments": attr.label_list(default = []),
        "base_config_files": attr.label_list(default = []),
        "gcc_repos": attr.label_list(default = []),
        "stub_cc": attr.bool(default = True),
        "split_kconfig": attr.bool(default = True),
        "_python": attr.label(default = Label("@python_3_12_host//:python")),
        "_trace_tools_manifest": attr.label(default = Label("@rules_linux_trace_tools//:manifest.json")),
        "_trace_script": attr.label(default = Label("//linux/exporter:trace_kbuild.py")),
        "_normalize_script": attr.label(default = Label("//linux/exporter:normalize_ir.py")),
        "_scan_script": attr.label(default = Label("//linux/exporter:scan_includes.py")),
        "_emit_script": attr.label(default = Label("//linux/exporter:emit_bazel.py")),
        "_stub_empty_c": attr.label(default = Label("//linux/exporter:stubs/empty.c")),
        "_stub_empty_mod_c": attr.label(default = Label("//linux/exporter:stubs/empty_mod.c")),
        "_stub_x86": attr.label(default = Label("//linux/exporter:stubs/empty_vmlinux_x86_64.S")),
        "_stub_arm64": attr.label(default = Label("//linux/exporter:stubs/empty_vmlinux_arm64.S")),
        "_stub_arm": attr.label(default = Label("//linux/exporter:stubs/empty_vmlinux_arm.S")),
        "_stub_riscv": attr.label(default = Label("//linux/exporter:stubs/empty_vmlinux_riscv64.S")),
    },
    doc = "Generates a reproducible, per-object static Linux kernel Bazel package inside an external repository (zero checked-in files).",
)
