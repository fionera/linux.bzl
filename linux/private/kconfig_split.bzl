"""Zero-shell fixdep-style per-symbol Kconfig header splitter (include/config/split/*.h)."""

load("//linux/private:reproducibility.bzl", "declare_obj_file")

def _kernel_kconfig_split_impl(ctx):
    obj_prefix = ctx.attr.obj_prefix
    preamble = declare_obj_file(ctx, "include/config/split/_preamble.h", obj_prefix)
    outputs = [preamble]
    out_groups = {"_preamble": depset([preamble])}

    manifest_lines = []
    for gid in sorted(ctx.attr.groups.keys()):
        syms = ctx.attr.groups[gid]
        out_f = declare_obj_file(ctx, "include/config/split/" + gid + ".h", obj_prefix)
        outputs.append(out_f)
        out_groups[gid] = depset([out_f])
        manifest_lines.append(gid + (" " + " ".join(syms) if syms else ""))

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
        progress_message = "Splitting Kconfig autoconf.h into {} symbol groups".format(len(ctx.attr.groups)),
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
    doc = "Splits include/generated/autoconf.h into deterministic per-symbol-group headers for fine-grained Bazel incremental caching.",
)
