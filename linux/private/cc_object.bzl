"""Zero-shell per-object C/Assembly compilation rule with unused_inputs_list header pruning."""

load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load("//linux/toolchains:cc_adapter.bzl", "resolve_target_cc")

def _kernel_cc_object_impl(ctx):
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    obj_prefix = ctx.attr.obj_prefix.rstrip("/")
    out_rel = ctx.attr.out_rel
    out_o = ctx.actions.declare_file(obj_prefix + "/" + out_rel)
    depfile = ctx.actions.declare_file(obj_prefix + "/" + out_rel + ".d")
    unused_file = ctx.actions.declare_file(obj_prefix + "/" + out_rel + ".unused")

    # Compute exact objtree_root by stripping out_rel from out_o.path
    suffix = "/" + out_rel
    if not out_o.path.endswith(suffix):
        fail("kernel_cc_object: out_o.path '{}' does not end with '{}'".format(out_o.path, suffix))
    objtree_root = out_o.path[:-len(suffix)]

    # Compute srctree_root reliably from srctree_anchor (works for BOTH source & generated .c/.S!)
    src_file = ctx.file.src
    if ctx.file.srctree_anchor:
        srctree_root = ctx.file.srctree_anchor.dirname
    elif ctx.attr.src_rel:
        src_suf = "/" + ctx.attr.src_rel
        srctree_root = src_file.path[:-len(src_suf)] if src_file.path.endswith(src_suf) else src_file.dirname
    else:
        srctree_root = objtree_root

    rel_srctree = relative_path(objtree_root, srctree_root)
    rel_src = relative_path(objtree_root, src_file.path)
    rel_depfile = relative_path(objtree_root, depfile.path)

    # Expand tokenized copts ({{SRCTREE}} -> rel_srctree, {{OBJTREE}} -> ".")
    expanded_copts = []
    for fl in ctx.attr.copts:
        fl2 = fl.replace("{{SRCTREE}}", rel_srctree).replace("{{OBJTREE}}", ".")
        expanded_copts.append(fl2)

    # Prefix freestanding target flags (relocating Clang -resource-dir relative to objtree_root!)
    prefix_flags = []
    for fl in target_cc.cc_prefix_flags:
        if fl.startswith("-resource-dir="):
            rd = fl[len("-resource-dir="):]
            prefix_flags.append("-resource-dir=" + relative_path(objtree_root, rd))
        elif fl.startswith("-B") and not fl[2:].startswith("/"):
            prefix_flags.append("-B" + relative_path(objtree_root, fl[2:]))
        else:
            prefix_flags.append(fl)

    # Gather prunable candidate inputs (headers + generated headers; NEVER incbin_deps or src!)
    prunable_depset = depset(
        transitive = [t[DefaultInfo].files for t in ctx.attr.hdrs] + [t[DefaultInfo].files for t in ctx.attr.gen_deps],
    )
    incbin_depset = depset(
        transitive = [t[DefaultInfo].files for t in ctx.attr.incbin_deps],
    )

    cand_args = ctx.actions.args()
    cand_args.use_param_file("--candidates-file=%s", use_always = True)
    cand_args.set_param_file_format("multiline")
    cand_args.add_all(prunable_depset)

    args = ctx.actions.args()
    args.add("--cc", target_cc.cc)
    args.add("--out", out_o.path)
    args.add("--depfile", depfile.path)
    args.add("--unused-out", unused_file.path)
    args.add("--chdir", objtree_root)
    for d in ctx.attr.extra_mkdirs:
        args.add("--mkdir", objtree_root + "/" + d)
    for k, v in ctx.attr.apfs_restores.items():
        args.add("--apfs-restore", srctree_root + "/" + k + "=" + srctree_root + "/" + v)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    cc_args = ctx.actions.args()
    cc_args.add("--")
    cc_args.add_all(prefix_flags)
    cc_args.add_all(expanded_copts)
    cc_args.add("-Wp,-MMD," + rel_depfile)
    cc_args.add("-fmacro-prefix-map=" + rel_srctree + "/=")
    cc_args.add("-fdebug-prefix-map=" + rel_srctree + "/=")
    cc_args.add("-c", rel_src)
    cc_args.add("-o", out_rel)

    all_inputs = depset(
        direct = [src_file],
        transitive = [prunable_depset, incbin_depset],
    )

    ctx.actions.run(
        executable = ctx.executable._cc_runner,
        tools = target_cc.all_files,
        inputs = all_inputs,
        outputs = [out_o, depfile, unused_file],
        unused_inputs_list = unused_file,
        arguments = [args, cand_args, cc_args],
        mnemonic = "KernelCcCompile",
        progress_message = "CC {} ({})".format(out_rel, target_cc.compiler_name),
        use_default_shell_env = False,
    )

    return [DefaultInfo(files = depset([out_o]))]

kernel_cc_object = rule(
    implementation = _kernel_cc_object_impl,
    attrs = {
        "src": attr.label(allow_single_file = True, mandatory = True),
        "src_rel": attr.string(default = ""),
        "srctree_anchor": attr.label(allow_single_file = True),
        "out_rel": attr.string(mandatory = True),
        "obj_prefix": attr.string(default = "obj"),
        "copts": attr.string_list(default = []),
        "hdrs": attr.label_list(allow_files = True, default = []),
        "gen_deps": attr.label_list(allow_files = True, default = []),
        "incbin_deps": attr.label_list(allow_files = True, default = []),
        "extra_mkdirs": attr.string_list(default = []),
        "apfs_restores": attr.string_dict(default = {}),
        "_cc_runner": attr.label(
            default = Label("//linux/tools:kbuild_cc_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    fragments = ["cpp"],
)
