"""Zero-shell objtool post-processing rule routed to linux_host exec_group with path-mapping cache sharing."""

load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "declare_obj_file")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _kernel_objtool_impl(ctx):
    obj_prefix = ctx.attr.obj_prefix
    out_rel = ctx.attr.out_rel
    out_o = declare_obj_file(ctx, out_rel, obj_prefix)

    args = ctx.actions.args()
    args.add("--out", out_o)
    args.add("--out-rel", out_rel)
    args.add("--copy-in-pair", ctx.file.raw_obj)
    args.add(out_o)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)
    args.add("--")
    args.add(ctx.file.objtool)
    args.add_all(ctx.attr.objtool_args)
    args.add(out_rel)

    ctx.actions.run(
        executable = ctx.executable._exec_runner,
        tools = [ctx.file.objtool],
        inputs = [ctx.file.raw_obj],
        outputs = [out_o],
        arguments = [args],
        execution_requirements = {"supports-path-mapping": "1"},
        exec_group = "linux_host",
        mnemonic = "KernelObjtool",
        progress_message = "OBJTOOL " + out_rel,
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset([out_o]))]

kernel_objtool = rule(
    implementation = _kernel_objtool_impl,
    attrs = {
        "raw_obj": attr.label(allow_single_file = True, mandatory = True),
        "objtool": attr.label(allow_single_file = True, mandatory = True),
        "out_rel": attr.string(mandatory = True),
        "obj_prefix": attr.string(default = "obj"),
        "objtool_args": attr.string_list(default = []),
        "_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
    },
    exec_groups = LINUX_HOST_EXEC_GROUPS,
)
