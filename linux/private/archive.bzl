"""Zero-shell thin archive rule propagating transitive .o files with path-mapping cache sharing."""

load("//linux:providers.bzl", "KernelArchiveInfo")
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "declare_obj_file", "relative_path")
load("//linux/toolchains:cc_adapter.bzl", "resolve_target_cc")

def _kernel_archive_impl(ctx):
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    obj_prefix = ctx.attr.obj_prefix
    out_rel = ctx.attr.out_rel
    out_a = declare_obj_file(ctx, out_rel, obj_prefix)
    suffix = "/" + out_rel
    objtree_root = out_a.path[:-len(suffix)]

    direct_members = []
    transitive_objs_sets = []
    member_rels = []
    for dep in ctx.attr.members:
        if KernelArchiveInfo in dep:
            ai = dep[KernelArchiveInfo]
            direct_members.append(ai.archive)
            transitive_objs_sets.append(ai.transitive_objs)
            member_rels.append(relative_path(objtree_root, ai.archive.path))
        else:
            for f in dep[DefaultInfo].files.to_list():
                direct_members.append(f)
                transitive_objs_sets.append(depset([f]))
                member_rels.append(relative_path(objtree_root, f.path))

    args = ctx.actions.args()
    args.add("--out", out_a)
    args.add("--out-rel", out_rel)
    args.add("--unlink", out_a)
    args.add("--mkdir-parent", out_a)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)
    args.add("--")
    args.add(target_cc.ar)
    args.add(ctx.attr.ar_flags)
    args.add(out_rel)
    args.add_all(member_rels)

    all_inputs = depset(direct = direct_members, transitive = transitive_objs_sets)

    ctx.actions.run(
        executable = ctx.executable._exec_runner,
        tools = target_cc.all_files,
        inputs = all_inputs,
        outputs = [out_a],
        arguments = [args],
        execution_requirements = {"supports-path-mapping": "1"},
        mnemonic = "KernelArchive",
        progress_message = "AR " + out_rel,
        use_default_shell_env = False,
    )

    return [
        DefaultInfo(files = depset([out_a])),
        KernelArchiveInfo(
            archive = out_a,
            transitive_objs = all_inputs,
        ),
    ]

kernel_archive = rule(
    implementation = _kernel_archive_impl,
    attrs = {
        "out_rel": attr.string(mandatory = True),
        "obj_prefix": attr.string(default = "obj"),
        "ar_flags": attr.string(default = "cDPrST"),
        "members": attr.label_list(allow_files = True, default = []),
        "_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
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
