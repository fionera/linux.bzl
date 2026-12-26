"""Zero-sync, zero-shell out-of-tree C/Assembly kernel module rule with Module.symvers chaining."""

load("//linux:providers.bzl", "KernelModuleInfo", "KernelSdkInfo")
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load("//linux/toolchains:cc_adapter.bzl", "resolve_target_cc")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _linux_cc_module_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    modname = ctx.attr.modname if ctx.attr.modname else ctx.label.name
    out_dir = ctx.label.name

    # Validate & collect chained module dependencies
    dep_symvers_sets = [depset([sdk.module_symvers])]
    dep_hdrs_sets = [sdk.source_headers, sdk.generated_headers, depset(ctx.files.hdrs)]
    dep_inc_sets = [depset([ctx.label.package + "/" + d if ctx.label.package else d for d in ctx.attr.includes])]

    for dep in ctx.attr.deps:
        mi = dep[KernelModuleInfo]
        if mi.kernel_label != sdk.kernel_label:
            fail("linux_cc_module '{}': dep '{}' was built against kernel '{}', not '{}'".format(
                ctx.label,
                dep.label,
                mi.kernel_label,
                sdk.kernel_label,
            ))
        dep_symvers_sets.append(mi.transitive_symvers)
        dep_hdrs_sets.append(mi.hdrs)
        dep_inc_sets.append(mi.includes)

    all_hdrs = depset(transitive = dep_hdrs_sets)
    all_inc_dirs = depset(transitive = dep_inc_sets).to_list()
    all_symvers = depset(transitive = dep_symvers_sets).to_list()

    # Build base module compiler flags (expanding {{SRCTREE}} / {{OBJTREE}} relative to execroot!)
    def expand_flags(flag_list):
        out = []
        for fl in flag_list:
            fl2 = fl.replace("{{SRCTREE}}", sdk.srctree_root).replace("{{OBJTREE}}", sdk.objtree_root)
            if fl2.startswith("-I./"):
                fl2 = "-I" + sdk.objtree_root + "/" + fl2[4:]
            elif fl2 == "-I.":
                fl2 = "-I" + sdk.objtree_root
            out.append(fl2)
        return out

    base_cflags = expand_flags(sdk.module_c_flags)
    base_aflags = expand_flags(sdk.module_a_flags)
    base_ldflags = expand_flags(sdk.module_ld_flags)

    user_flags = []
    for d in all_inc_dirs:
        user_flags.append("-I" + d)
    if ctx.label.package:
        user_flags.append("-I" + ctx.label.package)
    for d in ctx.attr.local_defines:
        user_flags.append("-D" + d)
    user_flags.extend(ctx.attr.copts)

    # 1. Compile each .c / .S source as its own Bazel action with unused_inputs_list!
    obj_files = []
    for src in ctx.files.srcs:
        is_asm = src.extension in ("S", "s")
        stem = src.basename[:-(len(src.extension) + 1)]
        raw_o = ctx.actions.declare_file(out_dir + "/objs/" + stem + ".raw.o" if sdk.objtool and sdk.module_objtool_flags else out_dir + "/objs/" + stem + ".o")
        depfile = ctx.actions.declare_file(out_dir + "/objs/" + stem + ".o.d")
        unused_file = ctx.actions.declare_file(out_dir + "/objs/" + stem + ".o.unused")

        cand_args = ctx.actions.args()
        cand_args.use_param_file("--candidates-file=%s", use_always = True)
        cand_args.set_param_file_format("multiline")
        cand_args.add_all(all_hdrs)

        args = ctx.actions.args()
        args.add("--cc", target_cc.cc)
        args.add("--out", raw_o.path)
        args.add("--depfile", depfile.path)
        args.add("--unused-out", unused_file.path)
        for k, v in REPRODUCIBLE_ENV.items():
            args.add("--env", k + "=" + v)
        cc_args = ctx.actions.args()
        cc_args.add("--")
        cc_args.add_all(target_cc.cc_prefix_flags)
        cc_args.add_all(base_aflags if is_asm else base_cflags)
        cc_args.add('-DKBUILD_MODFILE="' + modname + '"')
        cc_args.add('-DKBUILD_BASENAME="' + stem + '"')
        cc_args.add('-DKBUILD_MODNAME="' + modname + '"')
        cc_args.add_all(user_flags)
        cc_args.add("-Wp,-MMD," + depfile.path)
        cc_args.add("-c", src.path)
        cc_args.add("-o", raw_o.path)

        ctx.actions.run(
            executable = ctx.executable._cc_runner,
            tools = target_cc.all_files,
            inputs = depset(direct = [src], transitive = [all_hdrs]),
            outputs = [raw_o, depfile, unused_file],
            unused_inputs_list = unused_file,
            arguments = [args, cand_args, cc_args],
            mnemonic = "KernelExtModCompile",
            progress_message = "CC [M] {}/{}".format(modname, src.basename),
            use_default_shell_env = False,
        )

        # Optional objtool step in linux_host exec_group
        if sdk.objtool and sdk.module_objtool_flags:
            final_o = ctx.actions.declare_file(out_dir + "/objs/" + stem + ".o")
            ot_args = ctx.actions.args()
            ot_args.add("--copy-in", raw_o.path + "=" + final_o.path)
            for k, v in REPRODUCIBLE_ENV.items():
                ot_args.add("--env", k + "=" + v)
            ot_args.add("--")
            ot_args.add(sdk.objtool.path)
            ot_args.add_all(sdk.module_objtool_flags)
            ot_args.add(final_o.path)
            ctx.actions.run(
                executable = ctx.executable._linux_exec_runner,
                tools = [sdk.objtool],
                inputs = [raw_o],
                outputs = [final_o],
                arguments = [ot_args],
                exec_group = "linux_host",
                mnemonic = "KernelExtModObjtool",
                progress_message = "OBJTOOL [M] {}/{}.o".format(modname, stem),
                use_default_shell_env = False,
            )
            obj_files.append(final_o)
        else:
            obj_files.append(raw_o)

    # 2. Composite pre-link: ld -r -> <modname>.o
    prelink_o = ctx.actions.declare_file(out_dir + "/" + modname + ".o")
    ld_args = ctx.actions.args()
    ld_args.add("--mkdir", prelink_o.dirname)
    for k, v in REPRODUCIBLE_ENV.items():
        ld_args.add("--env", k + "=" + v)
    ld_args.add("--")
    ld_args.add(target_cc.ld)
    ld_args.add("-r")
    ld_args.add("-o", prelink_o.path)
    ld_args.add_all([f.path for f in obj_files])
    ctx.actions.run(
        executable = ctx.executable._exec_runner,
        tools = target_cc.all_files,
        inputs = obj_files,
        outputs = [prelink_o],
        arguments = [ld_args],
        mnemonic = "KernelExtModPrelink",
        progress_message = "LD [M] " + modname + ".o",
        use_default_shell_env = False,
    )

    # 3. Modpost (in linux_host exec_group) -> <modname>.mod.c + Module.symvers
    mod_manifest = ctx.actions.declare_file(out_dir + "/" + modname + ".mod")
    ctx.actions.write(output = mod_manifest, content = prelink_o.path + "\n")
    mod_order = ctx.actions.declare_file(out_dir + "/modules.order")
    ctx.actions.write(output = mod_order, content = prelink_o.path + "\n")
    mod_c = ctx.actions.declare_file(out_dir + "/" + modname + ".mod.c")
    out_symvers = ctx.actions.declare_file(out_dir + "/Module.symvers")

    mp_args = ctx.actions.args()
    for k, v in REPRODUCIBLE_ENV.items():
        mp_args.add("--env", k + "=" + v)
    mp_args.add("--")
    mp_args.add(sdk.modpost.path)
    mp_args.add("-M")
    mp_args.add("-o", out_symvers.path)
    for sv in all_symvers:
        mp_args.add("-i", sv.path)
    mp_args.add("-e")
    mp_args.add("-T", mod_order.path)

    ctx.actions.run(
        executable = ctx.executable._linux_exec_runner,
        tools = [sdk.modpost],
        inputs = [prelink_o, mod_manifest, mod_order] + all_symvers,
        outputs = [mod_c, out_symvers],
        arguments = [mp_args],
        exec_group = "linux_host",
        mnemonic = "KernelExtModpost",
        progress_message = "MODPOST [M] " + modname,
        use_default_shell_env = False,
    )

    # 4. Compile <modname>.mod.c -> <modname>.mod.o
    mod_o = ctx.actions.declare_file(out_dir + "/" + modname + ".mod.o")
    mod_d = ctx.actions.declare_file(out_dir + "/" + modname + ".mod.o.d")
    mod_unused = ctx.actions.declare_file(out_dir + "/" + modname + ".mod.o.unused")

    mc_cand = ctx.actions.args()
    mc_cand.use_param_file("--candidates-file=%s", use_always = True)
    mc_cand.set_param_file_format("multiline")
    mc_cand.add_all(all_hdrs)

    mc_args = ctx.actions.args()
    mc_args.add("--cc", target_cc.cc)
    mc_args.add("--out", mod_o.path)
    mc_args.add("--depfile", mod_d.path)
    mc_args.add("--unused-out", mod_unused.path)
    for k, v in REPRODUCIBLE_ENV.items():
        mc_args.add("--env", k + "=" + v)
    mc_cc = ctx.actions.args()
    mc_cc.add("--")
    mc_cc.add_all(target_cc.cc_prefix_flags)
    mc_cc.add_all(base_cflags)
    mc_cc.add('-DKBUILD_MODFILE="' + modname + '"')
    mc_cc.add('-DKBUILD_BASENAME="' + modname + '.mod"')
    mc_cc.add('-DKBUILD_MODNAME="' + modname + '"')
    mc_cc.add("-Wp,-MMD," + mod_d.path)
    mc_cc.add("-c", mod_c.path)
    mc_cc.add("-o", mod_o.path)

    ctx.actions.run(
        executable = ctx.executable._cc_runner,
        tools = target_cc.all_files,
        inputs = depset(direct = [mod_c], transitive = [all_hdrs]),
        outputs = [mod_o, mod_d, mod_unused],
        unused_inputs_list = mod_unused,
        arguments = [mc_args, mc_cand, mc_cc],
        mnemonic = "KernelExtModCompile",
        progress_message = "CC [M] " + modname + ".mod.o",
        use_default_shell_env = False,
    )

    # 5. Final module link: ld -r -T scripts/module.lds -> <modname>.ko
    ko_file = ctx.actions.declare_file(out_dir + "/" + modname + ".ko")
    ko_inputs = [prelink_o, mod_o, sdk.module_lds]
    ko_args = ctx.actions.args()
    for k, v in REPRODUCIBLE_ENV.items():
        ko_args.add("--env", k + "=" + v)
    ko_args.add("--")
    ko_args.add(target_cc.ld)
    ko_args.add("-r")
    ko_args.add_all(base_ldflags)
    ko_args.add("-T", sdk.module_lds.path)
    ko_args.add("-o", ko_file.path)
    ko_args.add(prelink_o.path, mod_o.path)
    if sdk.module_common_o:
        ko_inputs.append(sdk.module_common_o)
        ko_args.add(sdk.module_common_o.path)

    ctx.actions.run(
        executable = ctx.executable._exec_runner,
        tools = target_cc.all_files,
        inputs = ko_inputs,
        outputs = [ko_file],
        arguments = [ko_args],
        mnemonic = "KernelExtModLink",
        progress_message = "LD [M] " + modname + ".ko",
        use_default_shell_env = False,
    )

    return [
        DefaultInfo(files = depset([ko_file])),
        OutputGroupInfo(
            ko = depset([ko_file]),
            symvers = depset([out_symvers]),
        ),
        KernelModuleInfo(
            kernel_label = sdk.kernel_label,
            modname = modname,
            ko = ko_file,
            symvers = out_symvers,
            transitive_symvers = depset(direct = [out_symvers], transitive = [d[KernelModuleInfo].transitive_symvers for d in ctx.attr.deps]),
            hdrs = depset(direct = ctx.files.hdrs, transitive = [d[KernelModuleInfo].hdrs for d in ctx.attr.deps]),
            includes = depset(transitive = dep_inc_sets),
        ),
    ]

linux_cc_module = rule(
    implementation = _linux_cc_module_impl,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo], mandatory = True),
        "srcs": attr.label_list(allow_files = [".c", ".S", ".s"], mandatory = True),
        "hdrs": attr.label_list(allow_files = [".h"], default = []),
        "includes": attr.string_list(default = []),
        "copts": attr.string_list(default = []),
        "local_defines": attr.string_list(default = []),
        "modname": attr.string(default = ""),
        "deps": attr.label_list(providers = [KernelModuleInfo], default = []),
        "_cc_runner": attr.label(
            default = Label("//linux/tools:kbuild_cc_runner"),
            executable = True,
            cfg = "exec",
        ),
        "_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
            executable = True,
            cfg = "exec",
        ),
        "_linux_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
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
)
