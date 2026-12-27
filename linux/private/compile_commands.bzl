"""Zero-rebuild, zero-shell runnable compile_commands.json generator for clangd IDE navigation."""

load("//linux:providers.bzl", "KernelCompileCommandsInfo", "KernelSdkInfo")
load("//linux/toolchains:cc_adapter.bzl", "resolve_target_cc")
load("//linux/toolchains:defs.bzl", "ExecPyInfo")

def _linux_compile_commands_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    py_tc = ctx.attr._exec_py[ExecPyInfo]
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    k_manifest = None
    if KernelCompileCommandsInfo in ctx.attr.kernel:
        k_frags = ctx.attr.kernel[KernelCompileCommandsInfo].fragments.to_list()
        if k_frags:
            k_manifest = k_frags[0]

    mod_frags = depset(
        transitive = [m[KernelCompileCommandsInfo].fragments for m in ctx.attr.modules],
    ).to_list()

    cfg_file = ctx.actions.declare_file(ctx.label.name + "_cc_cfg.json")
    ctx.actions.write(
        output = cfg_file,
        content = json.encode_indent({
            "srctree": sdk.srctree_root,
            "objtree": sdk.objtree_root,
            "cc": target_cc.cc,
            "cc_prefix_flags": list(target_cc.cc_prefix_flags),
            "kernel_manifest": k_manifest.short_path if k_manifest != None else "",
            "fragment_files": [f.short_path for f in mod_frags],
        }),
    )

    exe = ctx.actions.declare_file(ctx.label.name)
    ctx.actions.symlink(output = exe, target_file = ctx.executable._sync_launcher, is_executable = True)

    manifest = ctx.actions.declare_file(ctx.label.name + ".manifest")
    ctx.actions.write(
        output = manifest,
        content = "\n".join([
            "PYTHON=" + py_tc.interpreter.short_path,
            "SCRIPT=" + ctx.file._emit_script.short_path,
            "CONFIG=" + cfg_file.short_path,
        ]) + "\n",
    )

    rf_files = [manifest, cfg_file, py_tc.interpreter, ctx.file._emit_script] + mod_frags
    if k_manifest != None:
        rf_files.append(k_manifest)

    rf = ctx.runfiles(files = rf_files, transitive_files = py_tc.files)
    return [DefaultInfo(executable = exe, files = depset([exe, manifest, cfg_file]), runfiles = rf)]

linux_compile_commands = rule(
    implementation = _linux_compile_commands_impl,
    executable = True,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo], mandatory = True),
        "modules": attr.label_list(providers = [KernelCompileCommandsInfo], default = []),
        "_sync_launcher": attr.label(
            default = Label("//linux/tools:sync_launcher"),
            executable = True,
            cfg = "exec",
        ),
        "_emit_script": attr.label(
            default = Label("//linux/exporter:emit_compile_commands.py"),
            allow_single_file = True,
        ),
        "_exec_py": attr.label(
            default = Label("//linux/toolchains:exec_py"),
            providers = [ExecPyInfo],
            cfg = "exec",
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    fragments = ["cpp"],
    doc = "Zero-shell, zero-rebuild runnable target generating compile_commands.json across the full kernel + external modules.",
)
