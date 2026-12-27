"""Zero-shell developer helper rules: linux_rust_project (rust-analyzer) and linux_savedefconfig."""

load("//linux:providers.bzl", "KernelConfigInfo", "KernelSdkInfo", "LinuxKernelInfo")
load("//linux/private:ext_rust_module.bzl", "KernelRustModuleInfo")
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load("//linux/toolchains:cc_adapter.bzl", "add_host_tool_shims", "build_target_cc_wrapper_body", "resolve_target_cc")
load("//linux/toolchains:defs.bzl", "ExecPyInfo")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _linux_rust_project_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    py_tc = ctx.attr._exec_py[ExecPyInfo]
    rust_tc = ctx.toolchains["//linux/toolchains:rust_toolchain_type"]

    rsdk = sdk.rust_sdk
    mods = []
    for m in ctx.attr.modules:
        rm = m[KernelRustModuleInfo]
        mods.append({
            "modname": rm.modname,
            "crate_root": rm.crate_root.short_path,
        })

    macros_dylib = ""
    pin_init_dylib = ""
    if rsdk != None:
        for pm in rsdk.proc_macros.to_list():
            if pm.basename.startswith("libmacros."):
                macros_dylib = pm.path
            elif pm.basename.startswith("libpin_init_internal."):
                pin_init_dylib = pm.path

    cfg_file = ctx.actions.declare_file(ctx.label.name + "_rust_project_cfg.json")
    ctx.actions.write(
        output = cfg_file,
        content = json.encode_indent({
            "srctree": sdk.srctree_root,
            "objtree": sdk.objtree_root,
            "rust_lib_src": rust_tc.rust_info.rust_lib_src if rust_tc != None else "",
            "rustc_cfg_file": rsdk.rustc_cfg.path if (rsdk != None and rsdk.rustc_cfg != None) else "",
            "has_pin_init": bool(pin_init_dylib),
            "macros_dylib": macros_dylib,
            "pin_init_internal_dylib": pin_init_dylib,
            "modules": mods,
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

    rf_files = [manifest, cfg_file, py_tc.interpreter, ctx.file._emit_script]
    if rsdk != None and rsdk.rustc_cfg != None:
        rf_files.append(rsdk.rustc_cfg)
    rf = ctx.runfiles(
        files = rf_files,
        transitive_files = py_tc.files,
    )
    return [DefaultInfo(executable = exe, files = depset([exe, manifest, cfg_file]), runfiles = rf)]

linux_rust_project = rule(
    implementation = _linux_rust_project_impl,
    executable = True,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo], mandatory = True),
        "modules": attr.label_list(providers = [KernelRustModuleInfo], default = []),
        "_sync_launcher": attr.label(
            default = Label("//linux/tools:sync_launcher"),
            executable = True,
            cfg = "exec",
        ),
        "_emit_script": attr.label(
            default = Label("//linux/exporter:emit_rust_project.py"),
            allow_single_file = True,
        ),
        "_exec_py": attr.label(
            default = Label("//linux/toolchains:exec_py"),
            providers = [ExecPyInfo],
            cfg = "exec",
        ),
    },
    toolchains = [
        config_common.toolchain_type("//linux/toolchains:rust_toolchain_type", mandatory = False),
    ],
    doc = "Zero-shell runnable target generating rust-project.json for rust-analyzer.",
)

def _linux_savedefconfig_impl(ctx):
    kinfo = ctx.attr.kernel[LinuxKernelInfo]
    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    out_def = ctx.actions.declare_file(ctx.label.name + "/defconfig")
    srctree = ctx.file.srctree_anchor.dirname

    recipe_lines = [
        "set -euo pipefail",
        'WORK="$PWD/_savedef_work"',
        'mkdir -p "$WORK"',
        'cp "$RL_EXECROOT/' + kinfo.config.path + '" "$WORK/.config"',
        'chmod u+w "$WORK/.config"',
        'cd "$WORK"',
        'export srctree="$RL_EXECROOT/' + srctree + '"',
        'export ARCH="' + kinfo.arch + '"',
        'export SRCARCH="' + kinfo.srcarch + '"',
        'export KERNELVERSION="' + kinfo.version + '"',
        'export CC="kbuild-cc" LD="kbuild-ld" AS="kbuild-cc" RUSTC="false" BINDGEN="false" PAHOLE="pahole"',
        'export CLANG_FLAGS="' + ("-fintegrated-as" if target_cc.is_clang else "") + '"',
        ('export LLVM="1"' if target_cc.is_clang else ':'),
        'export KCONFIG_CONFIG=".config"',
        '"$RL_EXECROOT/' + ctx.executable.kconfig_conf.path + '" --savedefconfig="$RL_EXECROOT/' + out_def.path + '" "$srctree/Kconfig"',
    ]
    recipe_file = ctx.actions.declare_file(ctx.label.name + "_savedef.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(recipe_lines) + "\n")

    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    add_host_tool_shims(args, host_tools, elf_btf = elf_btf)
    args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
    if target_cc.ld:
        args.add("--wrapper", 'kbuild-ld=exec "$RL_EXECROOT/' + target_cc.ld + '" "$@"')
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    ctx.actions.run(
        executable = ctx.executable._linux_recipe_runner,
        tools = depset(direct = [ctx.executable.kconfig_conf], transitive = [host_tools.all_files, elf_btf.all_files, target_cc.all_files]),
        inputs = depset(
            direct = [kinfo.config, ctx.file.srctree_anchor, recipe_file],
            transitive = [t[DefaultInfo].files for t in ctx.attr.kconfig_files],
        ),
        outputs = [out_def],
        arguments = [args],
        exec_group = "linux_host",
        mnemonic = "KernelSavedefconfig",
        progress_message = "Generating minimal defconfig (" + kinfo.arch + ")",
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset([out_def]))]

linux_savedefconfig = rule(
    implementation = _linux_savedefconfig_impl,
    attrs = {
        "kernel": attr.label(providers = [LinuxKernelInfo], mandatory = True),
        "kconfig_conf": attr.label(executable = True, cfg = config.exec("linux_host"), mandatory = True),
        "kconfig_files": attr.label_list(allow_files = True, mandatory = True),
        "srctree_anchor": attr.label(allow_single_file = True, mandatory = True),
        "_linux_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
    doc = "Generates a minimal savedefconfig from a built kernel's resolved .config.",
)
