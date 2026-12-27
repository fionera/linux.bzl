"""Zero-shell native Kconfig rule with cryptographic auto.conf SHA-256 drift verification."""

load("//linux:providers.bzl", "KernelConfigInfo")
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "declare_obj_file", "relative_path")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_target_cc_wrapper_body",
    "resolve_target_cc",
)

def _kernel_kconfig_impl(ctx):
    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf
    rust_tc = eg_tcs["//linux/toolchains:rust_toolchain_type"]
    rust_info = rust_tc.rust_info if rust_tc != None else None
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    obj_prefix = ctx.attr.obj_prefix
    dot_config = declare_obj_file(ctx, ".config", obj_prefix)
    auto_conf = declare_obj_file(ctx, "include/config/auto.conf", obj_prefix)
    auto_conf_cmd = declare_obj_file(ctx, "include/config/auto.conf.cmd", obj_prefix)
    autoconf_h = declare_obj_file(ctx, "include/generated/autoconf.h", obj_prefix)
    rustc_cfg = declare_obj_file(ctx, "include/generated/rustc_cfg", obj_prefix)

    objtree_root = dot_config.dirname
    # Determine srctree_root from Makefile in kconfig_files
    srctree_root = ""
    for f in ctx.files.kconfig_files:
        if f.basename == "Makefile" and f.short_path.endswith("/Makefile") or f.short_path == "Makefile":
            if "/" not in f.short_path or f.short_path.startswith("../") and f.short_path.count("/") == 2:
                srctree_root = f.dirname
                break
    if not srctree_root:
        srctree_root = ctx.files.kconfig_files[0].dirname
        for f in ctx.files.kconfig_files:
            if len(f.dirname) < len(srctree_root):
                srctree_root = f.dirname

    rel_srctree = relative_path(objtree_root, srctree_root)
    conf_bin_rel = relative_path(objtree_root, ctx.executable.kconfig_conf.path)
    exec_runner_rel = relative_path(objtree_root, ctx.executable._exec_runner.path)

    # Merge config fragments into one seed file (pure ctx.actions.run / recipe runner — ZERO run_shell)
    frag_rels = [relative_path(objtree_root, f.path) for f in ctx.files.fragments]
    base_cfg = ctx.attr.base_config

    recipe_lines = [
        "set -euo pipefail",
        "mkdir -p include/config include/generated",
        'export srctree="' + rel_srctree + '"',
        'export ARCH="' + ctx.attr.arch + '"',
        'export SRCARCH="' + ctx.attr.srcarch + '"',
        'export KERNELVERSION="' + ctx.attr.kernel_version + '"',
        'export CC="kbuild-cc"',
        'export LD="kbuild-ld"',
        'export AS="kbuild-cc"',
        'export AR="kbuild-ar"',
        'export NM="kbuild-nm"',
        'export OBJCOPY="kbuild-objcopy"',
        'export READELF="kbuild-readelf"',
        'export STRIP="kbuild-strip"',
        'export RUSTC="' + ("kbuild-rustc" if rust_info != None else "false") + '"',
        'export BINDGEN="' + ("kbuild-bindgen" if rust_info != None else "false") + '"',
        'export PAHOLE="pahole"',
        'export KCONFIG_CONFIG=".config"',
        'export KCONFIG_AUTOCONFIG="include/config/auto.conf"',
        'export KCONFIG_AUTOHEADER="include/generated/autoconf.h"',
        'export KCONFIG_RUSTCCFG="include/generated/rustc_cfg"',
        'export KCONFIG_TRISTATE="include/config/tristate.conf"',
    ]
    if target_cc.is_clang:
        recipe_lines.append('export LLVM="1"')
        recipe_lines.append('export CLANG_FLAGS="-fintegrated-as"')
    else:
        recipe_lines.append('export CLANG_FLAGS=""')

    if base_cfg in ("allnoconfig", "tinyconfig", "allyesconfig", "allmodconfig", "alldefconfig"):
        conf_flag = "--allnoconfig" if base_cfg == "tinyconfig" else ("--" + base_cfg)
        recipe_lines.append("rm -f .seed.config && : > .seed.config")
        if base_cfg == "tinyconfig":
            recipe_lines.append('cat "$srctree/kernel/configs/tiny.config" >> .seed.config')
        for fr in frag_rels:
            recipe_lines.append('sed -E "s/^[[:space:]]*(CONFIG_[A-Za-z0-9_]+)[[:space:]]*=[[:space:]]*/\\1=/" "' + fr + '" >> .seed.config')
        recipe_lines.append('KCONFIG_ALLCONFIG=.seed.config "' + conf_bin_rel + '" ' + conf_flag + ' "$srctree/Kconfig"')
    elif base_cfg == "defconfig" or base_cfg.endswith("_defconfig"):
        if base_cfg == "defconfig":
            if ctx.attr.srcarch == "x86":
                defcfg_name = "x86_64_defconfig"
            elif ctx.attr.srcarch == "arm":
                defcfg_name = "multi_v7_defconfig"
            else:
                defcfg_name = "defconfig"
        else:
            defcfg_name = base_cfg
        recipe_lines.append('"' + conf_bin_rel + '" --defconfig="$srctree/arch/' + ctx.attr.srcarch + '/configs/' + defcfg_name + '" "$srctree/Kconfig"')
        for fr in frag_rels:
            recipe_lines.append('sed -E "s/^[[:space:]]*(CONFIG_[A-Za-z0-9_]+)[[:space:]]*=[[:space:]]*/\\1=/" "' + fr + '" >> .config')
        recipe_lines.append('"' + conf_bin_rel + '" --olddefconfig "$srctree/Kconfig"')
    else:
        recipe_lines.append('cp "' + relative_path(objtree_root, ctx.file.base_config_file.path) + '" .config')
        for fr in frag_rels:
            recipe_lines.append('sed -E "s/^[[:space:]]*(CONFIG_[A-Za-z0-9_]+)[[:space:]]*=[[:space:]]*/\\1=/" "' + fr + '" >> .config')
        recipe_lines.append('"' + conf_bin_rel + '" --olddefconfig "$srctree/Kconfig"')

    recipe_lines.extend([
        'yes "" | "' + conf_bin_rel + '" --syncconfig "$srctree/Kconfig" >/dev/null || "' + conf_bin_rel + '" --syncconfig "$srctree/Kconfig"',
        # Ensure rustc_cfg & auto.conf.cmd always exist even when CONFIG_RUST is disabled
        '[ -f include/generated/rustc_cfg ] || : > include/generated/rustc_cfg',
        '[ -f include/config/auto.conf.cmd ] || : > include/config/auto.conf.cmd',
        # Reject non-hermetic Kconfig options
        'if grep -q "^CONFIG_X86_NATIVE_CPU=y$" include/config/auto.conf; then echo "ERROR: CONFIG_X86_NATIVE_CPU=y is forbidden for hermetic builds" >&2; exit 1; fi',
        'if grep -q "^CONFIG_MODULE_SIG=y$" include/config/auto.conf && grep -q "^CONFIG_MODULE_SIG_KEY=\"certs/signing_key.pem\"$" include/config/auto.conf; then echo "ERROR: Ephemeral certs/signing_key.pem auto-generation is forbidden for reproducible builds. Set CONFIG_MODULE_SIG_KEY=\"\" and use linux_sign_module(), or pin a deterministic key." >&2; exit 1; fi',
    ])

    if ctx.attr.check_fragments and frag_rels:
        vf_args = " ".join(['--verify-fragment "' + fr + '"' for fr in frag_rels])
        recipe_lines.append('"{runner}" --verify-dot-config .config {vfa} -- "$RL_SHIM_DIR/true"'.format(runner = exec_runner_rel, vfa = vf_args))
    if ctx.attr.expected_config_sha256:
        recipe_lines.append(
            '"{runner}" --verify-autoconf include/config/auto.conf "{sha}" --sync-hint "{hint}" -- "$RL_SHIM_DIR/true"'.format(
                runner = exec_runner_rel,
                sha = ctx.attr.expected_config_sha256,
                hint = ctx.attr.sync_hint,
            ),
        )

    recipe_file = ctx.actions.declare_file(ctx.label.name + "_kconfig.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(recipe_lines) + "\n")

    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    args.add("--chdir", objtree_root)
    add_host_tool_shims(args, host_tools, elf_btf = elf_btf)
    args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
    if target_cc.ld:
        args.add("--wrapper", "kbuild-ld=exec \"$RL_EXECROOT/" + target_cc.ld + "\" \"$@\"")
    if target_cc.ar:
        args.add("--wrapper", "kbuild-ar=exec \"$RL_EXECROOT/" + target_cc.ar + "\" \"$@\"")
    if target_cc.nm:
        args.add("--wrapper", "kbuild-nm=exec \"$RL_EXECROOT/" + target_cc.nm + "\" \"$@\"")
    if target_cc.objcopy:
        args.add("--wrapper", "kbuild-objcopy=exec \"$RL_EXECROOT/" + target_cc.objcopy + "\" \"$@\"")
    if target_cc.readelf:
        args.add("--wrapper", "kbuild-readelf=exec \"$RL_EXECROOT/" + target_cc.readelf + "\" \"$@\"")
    if target_cc.strip:
        args.add("--wrapper", "kbuild-strip=exec \"$RL_EXECROOT/" + target_cc.strip + "\" \"$@\"")
    if rust_info != None:
        args.add("--wrapper", 'kbuild-rustc=exec "$RL_EXECROOT/' + rust_info.rustc.path + '" "$@"')
        bg_body = ('export LIBCLANG_PATH="$RL_EXECROOT/' + rust_info.libclang.dirname + '"\n' if rust_info.libclang != None else '') + 'exec "$RL_EXECROOT/' + rust_info.bindgen.path + '" "$@"'
        args.add("--wrapper", "kbuild-bindgen=" + bg_body)
        args.add("--env", "RUST_LIB_SRC=" + rust_info.rust_lib_src)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    inputs = list(ctx.files.kconfig_files) + list(ctx.files.fragments) + [recipe_file]
    if ctx.file.base_config_file:
        inputs.append(ctx.file.base_config_file)

    ctx.actions.run(
        executable = ctx.executable._recipe_runner,
        exec_group = "linux_host",
        tools = depset(
            direct = [ctx.executable.kconfig_conf, ctx.executable._exec_runner],
            transitive = [host_tools.all_files, elf_btf.all_files, target_cc.all_files] + ([rust_info.all_files] if rust_info != None else []),
        ),
        inputs = inputs,
        outputs = [dot_config, auto_conf, auto_conf_cmd, autoconf_h, rustc_cfg],
        arguments = [args],
        mnemonic = "KernelKconfig",
        progress_message = "Configuring Linux kernel ({} / {})".format(ctx.attr.arch, target_cc.compiler_name),
        use_default_shell_env = False,
    )

    return [
        DefaultInfo(files = depset([dot_config, auto_conf, auto_conf_cmd, autoconf_h, rustc_cfg])),
        OutputGroupInfo(
            config = depset([dot_config]),
            auto_conf = depset([auto_conf]),
            auto_conf_cmd = depset([auto_conf_cmd]),
            autoconf_h = depset([autoconf_h]),
            rustc_cfg = depset([rustc_cfg]),
        ),
        KernelConfigInfo(
            config = dot_config,
            auto_conf = auto_conf,
            autoconf_h = autoconf_h,
            rustc_cfg = rustc_cfg,
            config_sha256 = ctx.attr.expected_config_sha256,
        ),
    ]

kernel_kconfig = rule(
    implementation = _kernel_kconfig_impl,
    attrs = {
        "kconfig_files": attr.label_list(allow_files = True, mandatory = True),
        "kconfig_conf": attr.label(executable = True, cfg = config.exec("linux_host"), mandatory = True),
        "fragments": attr.label_list(allow_files = True, default = []),
        "base_config": attr.string(default = "allnoconfig"),
        "base_config_file": attr.label(allow_single_file = True),
        "arch": attr.string(default = "x86_64"),
        "srcarch": attr.string(default = "x86"),
        "kernel_version": attr.string(default = "6.12.123"),
        "obj_prefix": attr.string(default = "obj"),
        "expected_config_sha256": attr.string(default = ""),
        "check_fragments": attr.bool(default = True),
        "sync_hint": attr.string(default = "bazel run //:sync"),
        "_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
        "_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        "//linux/toolchains:host_tools_toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
)
