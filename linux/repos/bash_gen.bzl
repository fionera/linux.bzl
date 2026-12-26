"""Zero-shell Starlark rules for GNU Bash 5.3 build-time generators."""

def _symlink_file_impl(ctx):
    out = ctx.outputs.out
    ctx.actions.symlink(output = out, target_file = ctx.file.src)
    return [DefaultInfo(files = depset([out]))]

symlink_file = rule(
    implementation = _symlink_file_impl,
    attrs = {
        "src": attr.label(allow_single_file = True, mandatory = True),
        "out": attr.output(mandatory = True),
    },
    doc = "Zero-shell replacement for bazel_skylib copy_file.",
)

def _bash_mksyntax_impl(ctx):
    out = ctx.outputs.out
    ctx.actions.run(
        executable = ctx.executable.tool,
        arguments = ["-o", out.path],
        outputs = [out],
        mnemonic = "BashMkSyntax",
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset([out]))]

bash_mksyntax = rule(
    implementation = _bash_mksyntax_impl,
    attrs = {
        "tool": attr.label(executable = True, cfg = "exec", mandatory = True),
        "out": attr.output(mandatory = True),
    },
)

def _bash_mksignames_impl(ctx):
    out = ctx.outputs.out
    ctx.actions.run(
        executable = ctx.executable.tool,
        arguments = [out.path],
        outputs = [out],
        mnemonic = "BashMkSignames",
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset([out]))]

bash_mksignames = rule(
    implementation = _bash_mksignames_impl,
    attrs = {
        "tool": attr.label(executable = True, cfg = "exec", mandatory = True),
        "out": attr.output(mandatory = True),
    },
)

def _bash_mkbuiltins_impl(ctx):
    outs = list(ctx.outputs.outs)
    if not outs:
        fail("bash_mkbuiltins: outs must be non-empty")
    out_dir = outs[0].dirname
    src_dir = ctx.files.srcs[0].dirname
    args = ctx.actions.args()
    args.add(ctx.executable.tool.path)
    args.add(out_dir)
    args.add(src_dir)
    for f in ctx.files.srcs:
        args.add(f.path)
    ctx.actions.run(
        executable = ctx.executable._runner,
        tools = [ctx.executable.tool],
        inputs = ctx.files.srcs,
        outputs = outs,
        arguments = [args],
        mnemonic = "BashMkBuiltins",
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset(outs))]

bash_mkbuiltins = rule(
    implementation = _bash_mkbuiltins_impl,
    attrs = {
        "tool": attr.label(executable = True, cfg = "exec", mandatory = True),
        "srcs": attr.label_list(allow_files = True, mandatory = True),
        "outs": attr.output_list(mandatory = True),
        "_runner": attr.label(
            default = Label("//linux/tools:mkbuiltins_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
)
