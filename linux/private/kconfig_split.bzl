"""Zero-shell fixdep-style per-symbol Kconfig header splitter (include/config/split/s_<SYM>.h)."""

load("//linux/private:reproducibility.bzl", "declare_obj_file")

def _kernel_kconfig_split_impl(ctx):
    obj_prefix = ctx.attr.obj_prefix
    preamble = declare_obj_file(ctx, "include/config/split/_preamble.h", obj_prefix)
    outputs = [preamble]
    out_groups = {"_preamble": depset([preamble])}

    # Declare one stable per-symbol header `include/config/split/s_<SYM>.h` for every
    # unique referenced Kconfig symbol while keeping OutputGroupInfo keyed by group ID (`gid`).
    # Because Bazel flattens filegroups into underlying File paths when hashing ActionDigest:
    #   - Renumbering or splitting/merging CONFIG_GROUPS across re-traces never changes File paths
    #   - No two unrelated Kconfig symbols ever share a physical .h file (zero hash-bucket collisions)
    all_syms = {}
    for gid in sorted(ctx.attr.groups.keys()):
        for sym in ctx.attr.groups[gid]:
            all_syms[sym] = True

    sym_files = {}
    manifest_lines = []
    for sym in sorted(all_syms.keys()):
        out_f = declare_obj_file(ctx, "include/config/split/s_" + sym + ".h", obj_prefix)
        sym_files[sym] = out_f
        outputs.append(out_f)
        manifest_lines.append("s_" + sym + " " + sym)

    for gid in sorted(ctx.attr.groups.keys()):
        syms = ctx.attr.groups[gid]
        out_groups[gid] = depset([sym_files[s] for s in syms])

    manifest = ctx.actions.declare_file(ctx.label.name + "_manifest.txt")
    ctx.actions.write(
        output = manifest,
        content = "\n".join(manifest_lines) + "\n",
    )

    args = ctx.actions.args()
    args.add("--autoconf", ctx.file.autoconf_h)
    args.add("--manifest", manifest)
    args.add("--out-dir", preamble.dirname)

    ctx.actions.run(
        executable = ctx.executable._splitter,
        inputs = [ctx.file.autoconf_h, manifest],
        outputs = outputs,
        arguments = [args],
        mnemonic = "KernelKconfigSplit",
        progress_message = "Splitting Kconfig autoconf.h into {} per-symbol headers ({} groups)".format(
            len(sym_files),
            len(ctx.attr.groups),
        ),
        use_default_shell_env = False,
    )

    return [
        DefaultInfo(files = depset(outputs)),
        OutputGroupInfo(**out_groups),
    ]

kernel_kconfig_split = rule(
    implementation = _kernel_kconfig_split_impl,
    attrs = {
        "autoconf_h": attr.label(allow_single_file = True, mandatory = True),
        "groups": attr.string_list_dict(default = {}),
        "obj_prefix": attr.string(default = "obj"),
        "_splitter": attr.label(
            default = Label("//linux/tools:kconfig_splitter"),
            executable = True,
            cfg = "exec",
        ),
    },
    doc = "Splits include/generated/autoconf.h into deterministic per-symbol headers for fine-grained Bazel local & remote caching.",
)
