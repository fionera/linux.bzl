"""Zero-shell per-crate Rust-for-Linux compilation rule with rustc dep-info -> unused_inputs_list."""

load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")

def _kernel_rust_crate_impl(ctx):
    rust_tc = ctx.toolchains["//linux/toolchains:rust_toolchain_type"]
    if rust_tc == None:
        fail("kernel_rust_crate '{}' requires a registered //linux/toolchains:rust_toolchain_type toolchain".format(ctx.label))
    rust = rust_tc.rust_info

    obj_prefix = ctx.attr.obj_prefix.rstrip("/")
    out_rel = ctx.attr.out_rel
    out_o = ctx.actions.declare_file(obj_prefix + "/" + out_rel)
    depfile = ctx.actions.declare_file(obj_prefix + "/" + out_rel + ".d")
    unused_file = ctx.actions.declare_file(obj_prefix + "/" + out_rel + ".unused")

    outputs = [out_o, depfile, unused_file]
    out_groups = {out_rel: depset([out_o])}

    rmeta_file = None
    if ctx.attr.rmeta_rel:
        rmeta_file = ctx.actions.declare_file(obj_prefix + "/" + ctx.attr.rmeta_rel)
        outputs.append(rmeta_file)
        out_groups[ctx.attr.rmeta_rel] = depset([rmeta_file])

    suffix = "/" + out_rel
    objtree_root = out_o.path[:-len(suffix)]
    srctree_root = ctx.file.srctree_anchor.dirname if ctx.file.srctree_anchor else objtree_root

    rel_srctree = relative_path(objtree_root, srctree_root)
    rel_rust_lib_src = relative_path(objtree_root, rust.rust_lib_src)
    rel_src = relative_path(objtree_root, ctx.file.src.path)
    rel_depfile = relative_path(objtree_root, depfile.path)

    expanded_flags = []
    for fl in ctx.attr.rustc_flags:
        fl2 = (
            fl.replace("{{SRCTREE}}", rel_srctree)
            .replace("{{OBJTREE}}", ".")
            .replace("{{RUST_LIB_SRC}}", rel_rust_lib_src)
            .replace("{{PROC_MACRO_EXT}}", rust.proc_macro_ext)
        )
        expanded_flags.append(fl2)

    prunable_depset = depset(
        transitive = [t[DefaultInfo].files for t in ctx.attr.srcs] + [t[DefaultInfo].files for t in ctx.attr.gen_deps],
    )
    fixed_depset = depset(
        direct = [ctx.file.src],
        transitive = [t[DefaultInfo].files for t in ctx.attr.crate_deps],
    )

    cand_args = ctx.actions.args()
    cand_args.use_param_file("--candidates-file=%s", use_always = True)
    cand_args.set_param_file_format("multiline")
    cand_args.add_all(prunable_depset)

    args = ctx.actions.args()
    args.add("--cc", rust.rustc.path)
    args.add("--out", out_o.path)
    args.add("--depfile", depfile.path)
    args.add("--unused-out", unused_file.path)
    args.add("--chdir", objtree_root)
    args.add("--no-mkdir-i")
    args.add("--set-objtree-env")
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    rc_args = ctx.actions.args()
    rc_args.add("--")
    rc_args.add_all(expanded_flags)
    rc_args.add("--emit=dep-info=" + rel_depfile)
    rc_args.add("--emit=obj=" + out_rel)
    if ctx.attr.rmeta_rel:
        rc_args.add("--emit=metadata=" + ctx.attr.rmeta_rel)
    rc_args.add(rel_src)

    ctx.actions.run(
        executable = ctx.executable._cc_runner,
        tools = rust.all_files,
        inputs = depset(transitive = [fixed_depset, prunable_depset]),
        outputs = outputs,
        unused_inputs_list = unused_file,
        arguments = [args, cand_args, rc_args],
        mnemonic = "KernelRustCompile",
        progress_message = "RUSTC " + out_rel,
        use_default_shell_env = False,
    )

    return [
        DefaultInfo(files = depset([out_o])),
        OutputGroupInfo(**out_groups),
    ]

kernel_rust_crate = rule(
    implementation = _kernel_rust_crate_impl,
    attrs = {
        "src": attr.label(allow_single_file = True, mandatory = True),
        "srctree_anchor": attr.label(allow_single_file = True),
        "out_rel": attr.string(mandatory = True),
        "rmeta_rel": attr.string(default = ""),
        "obj_prefix": attr.string(default = "obj"),
        "rustc_flags": attr.string_list(default = []),
        "srcs": attr.label_list(allow_files = True, default = []),
        "gen_deps": attr.label_list(allow_files = True, default = []),
        "crate_deps": attr.label_list(allow_files = True, default = []),
        "_cc_runner": attr.label(
            default = Label("//linux/tools:kbuild_cc_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
    toolchains = [
        config_common.toolchain_type("//linux/toolchains:rust_toolchain_type", mandatory = False),
    ],
)
