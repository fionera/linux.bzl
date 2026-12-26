"""Zero-shell Python test rule using pure C99 sync_launcher + hermetic rules_python (NO sh_test!)."""

def _zero_shell_py_test_impl(ctx):
    py_tc = ctx.toolchains["@rules_python//python:toolchain_type"].py3_runtime
    exe = ctx.actions.declare_file(ctx.label.name)
    ctx.actions.symlink(output = exe, target_file = ctx.executable._launcher, is_executable = True)

    manifest = ctx.actions.declare_file(ctx.label.name + ".manifest")
    ctx.actions.write(
        output = manifest,
        content = "PYTHON=" + py_tc.interpreter.short_path + "\nSCRIPT=" + ctx.file.main.short_path + "\n",
    )

    rf = ctx.runfiles(
        transitive_files = depset(
            direct = [manifest, ctx.file.main, py_tc.interpreter] + ctx.files.srcs,
            transitive = [py_tc.files],
        ),
    )
    return [DefaultInfo(executable = exe, files = depset([exe, manifest]), runfiles = rf)]

zero_shell_py_test = rule(
    implementation = _zero_shell_py_test_impl,
    test = True,
    attrs = {
        "main": attr.label(allow_single_file = [".py"], mandatory = True),
        "srcs": attr.label_list(allow_files = True, default = []),
        "_launcher": attr.label(
            default = Label("//linux/tools:sync_launcher"),
            executable = True,
            cfg = "exec",
        ),
    },
    toolchains = ["@rules_python//python:toolchain_type"],
)
