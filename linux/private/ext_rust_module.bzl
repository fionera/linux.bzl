"""Zero-sync, zero-shell out-of-tree Rust-for-Linux module rule with C <-> Rust Module.symvers chaining."""

load("//linux:providers.bzl", "KernelModuleInfo", "KernelSdkInfo")
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_pahole_wrapper_body",
    "resolve_target_cc",
)
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

KernelRustModuleInfo = provider(
    doc = "Metadata about an out-of-tree Rust-for-Linux module for linux_rust_project (rust-analyzer).",
    fields = {
        "modname": "str: module / crate name.",
        "crate_root": "File: root .rs source file.",
        "srcs": "depset[File]: all .rs source files.",
        "kernel_label": "Label: owning kernel target label.",
    },
)

def _linux_rust_module_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    if sdk.rust_sdk == None:
        fail("linux_rust_module '{}': kernel '{}' was not built with CONFIG_RUST=y (KernelSdkInfo.rust_sdk is None)".format(
            ctx.label,
            ctx.attr.kernel.label,
        ))
    rust_tc = ctx.toolchains["//linux/toolchains:rust_toolchain_type"]
    if rust_tc == None:
        fail("linux_rust_module '{}': requires a registered //linux/toolchains:rust_toolchain_type toolchain".format(ctx.label))
    rust = rust_tc.rust_info
    rsdk = sdk.rust_sdk

    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    linux_host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf

    modname = ctx.attr.modname if ctx.attr.modname else ctx.label.name
    out_dir = ctx.label.name

    # Validate & collect chained C or Rust module dependencies (cross-language Module.symvers!)
    dep_symvers_sets = [depset([sdk.module_symvers])]
    for dep in ctx.attr.deps:
        mi = dep[KernelModuleInfo]
        if mi.kernel_label != sdk.kernel_label:
            fail("linux_rust_module '{}': dep '{}' was built for kernel '{}', not '{}'".format(
                ctx.label,
                dep.label,
                mi.kernel_label,
                sdk.kernel_label,
            ))
        dep_symvers_sets.append(mi.transitive_symvers)
    all_symvers = depset(transitive = dep_symvers_sets).to_list()

    crate_root = ctx.file.crate_root if ctx.file.crate_root != None else ctx.files.srcs[0]

    # Expand tokenized rustc flags relative to execroot
    def expand_rflags(fls):
        out = []
        for fl in fls:
            fl2 = (
                fl.replace("{{SRCTREE}}", sdk.srctree_root)
                .replace("{{OBJTREE}}", sdk.objtree_root)
                .replace("{{RUST_LIB_SRC}}", rust.rust_lib_src)
                .replace("{{PROC_MACRO_EXT}}", rust.proc_macro_ext)
            )
            out.append(fl2)
        return out

    def expand_cflags(fls):
        out = []
        for fl in fls:
            fl2 = fl.replace("{{SRCTREE}}", sdk.srctree_root).replace("{{OBJTREE}}", sdk.objtree_root)
            if fl2.startswith("-I./"):
                fl2 = "-I" + sdk.objtree_root + "/" + fl2[4:]
            elif fl2 == "-I.":
                fl2 = "-I" + sdk.objtree_root
            out.append(fl2)
        return out

    base_rflags = expand_rflags(rsdk.rust_module_flags)
    base_cflags = expand_cflags(sdk.module_c_flags)
    base_ldflags = expand_cflags(sdk.module_ld_flags)

    # 1. Compile Rust crate -> <modname>.o via pure C99 kbuild_cc_runner + rustc --emit=dep-info!
    need_objtool = (sdk.objtool != None and sdk.module_objtool_flags != None)
    raw_o = ctx.actions.declare_file(out_dir + "/" + modname + (".raw.o" if need_objtool else ".o"))
    depfile = ctx.actions.declare_file(out_dir + "/" + modname + ".o.d")
    unused_file = ctx.actions.declare_file(out_dir + "/" + modname + ".o.unused")

    rust_sdk_inputs = depset(
        direct = [rsdk.rustc_cfg] + ([rsdk.target_json] if rsdk.target_json != None else []),
        transitive = [rsdk.rmetas, rsdk.proc_macros, rsdk.generated_rs],
    )
    prunable_srcs = depset([f for f in ctx.files.srcs if f.path != crate_root.path])

    cand_args = ctx.actions.args()
    cand_args.use_param_file("--candidates-file=%s", use_always = True)
    cand_args.set_param_file_format("multiline")
    cand_args.add_all(prunable_srcs)

    r_args = ctx.actions.args()
    r_args.add("--cc", rust.rustc.path)
    r_args.add("--out", raw_o.path)
    r_args.add("--depfile", depfile.path)
    r_args.add("--unused-out", unused_file.path)
    r_args.add("--no-mkdir-i")
    r_args.add("--env", "OBJTREE=" + sdk.objtree_root)
    r_args.add("--env", "KBUILD_MODNAME=" + modname)
    for k, v in REPRODUCIBLE_ENV.items():
        r_args.add("--env", k + "=" + v)

    rc_args = ctx.actions.args()
    rc_args.add("--")
    rc_args.add_all(base_rflags)
    if rsdk.target_json != None and not any([f.startswith("--target") for f in base_rflags]):
        rc_args.add("--target=" + rsdk.target_json.path)
    rc_args.add("@" + rsdk.rustc_cfg.path)
    rc_args.add("-L", sdk.objtree_root + "/rust")
    rc_args.add("--sysroot=/dev/null")
    rc_args.add("--crate-type=rlib")
    rc_args.add("--crate-name=" + modname)
    rc_args.add("--cfg=MODULE")
    for cf in ctx.attr.cfg_flags:
        rc_args.add("--cfg=" + cf)
    rc_args.add_all(ctx.attr.rustc_flags)
    rc_args.add("--emit=dep-info=" + depfile.path)
    rc_args.add("--emit=obj=" + raw_o.path)
    rc_args.add(crate_root.path)

    ctx.actions.run(
        executable = ctx.executable._cc_runner,
        tools = rust.all_files,
        inputs = depset(direct = [crate_root], transitive = [rust_sdk_inputs, prunable_srcs]),
        outputs = [raw_o, depfile, unused_file],
        unused_inputs_list = unused_file,
        arguments = [r_args, cand_args, rc_args],
        mnemonic = "KernelExtRustModCompile",
        progress_message = "RUSTC [M] " + modname + ".o",
        use_default_shell_env = False,
    )

    # 2. Optional objtool in linux_host exec_group
    if need_objtool:
        prelink_o = ctx.actions.declare_file(out_dir + "/" + modname + ".o")
        ot_args = ctx.actions.args()
        ot_args.add("--copy-in", raw_o.path + "=" + prelink_o.path)
        for k, v in REPRODUCIBLE_ENV.items():
            ot_args.add("--env", k + "=" + v)
        ot_args.add("--")
        ot_args.add(sdk.objtool.path)
        ot_args.add_all(sdk.module_objtool_flags)
        ot_args.add(prelink_o.path)
        ctx.actions.run(
            executable = ctx.executable._linux_exec_runner,
            tools = [sdk.objtool],
            inputs = [raw_o],
            outputs = [prelink_o],
            arguments = [ot_args],
            exec_group = "linux_host",
            mnemonic = "KernelExtRustModObjtool",
            progress_message = "OBJTOOL [M] " + modname + ".o",
            use_default_shell_env = False,
        )
    else:
        prelink_o = raw_o

    # 3. Optional gendwarfksyms for CONFIG_MODVERSIONS
    symver_cmds = []
    if sdk.modversions_mode == "gendwarfksyms" and sdk.gendwarfksyms != None:
        cmd_f = ctx.actions.declare_file(out_dir + "/." + modname + ".o.cmd")
        sv_lines = [
            "set -euo pipefail",
            'printf \'savedcmd_%s := true\\n\' "' + prelink_o.path + '" > "' + cmd_f.path + '"',
            'kbuild-nm "' + prelink_o.path + '" 2>/dev/null > ._nm.tmp || true',
            "if grep -q ' __export_symbol_' ._nm.tmp; then",
            "  sed -n 's/.* __export_symbol_\\(.*\\)/\\1/p' ._nm.tmp | \"$RL_EXECROOT/" + sdk.gendwarfksyms.path + '" "' + prelink_o.path + '" >> "' + cmd_f.path + '"',
            "fi",
        ]
        sv_script = ctx.actions.declare_file(out_dir + "/" + modname + "_symver.sh")
        ctx.actions.write(output = sv_script, content = "\n".join(sv_lines) + "\n")
        sv_args = ctx.actions.args()
        sv_args.add("--bash", linux_host_tools.bash.path)
        sv_args.add("--recipe-file", sv_script.path)
        add_host_tool_shims(sv_args, linux_host_tools)
        if target_cc.nm:
            sv_args.add("--wrapper", 'kbuild-nm=exec "$RL_EXECROOT/' + target_cc.nm + '" "$@"')
        for k, v in REPRODUCIBLE_ENV.items():
            sv_args.add("--env", k + "=" + v)
        ctx.actions.run(
            executable = ctx.executable._linux_recipe_runner,
            tools = depset(direct = [sdk.gendwarfksyms], transitive = [linux_host_tools.all_files, target_cc.all_files]),
            inputs = [prelink_o, sv_script],
            outputs = [cmd_f],
            arguments = [sv_args],
            exec_group = "linux_host",
            mnemonic = "KernelExtRustModSymver",
            progress_message = "SYMVER [M] " + modname + ".o (gendwarfksyms)",
            use_default_shell_env = False,
        )
        symver_cmds.append(cmd_f)

    # 4. Modpost (in linux_host) -> <modname>.mod.c + Module.symvers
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
    mp_args.add_all(sdk.modpost_flags)
    mp_args.add("-o", out_symvers.path)
    for sv in all_symvers:
        mp_args.add("-i", sv.path)
    mp_args.add("-e")
    mp_args.add("-T", mod_order.path)

    ctx.actions.run(
        executable = ctx.executable._linux_exec_runner,
        tools = [sdk.modpost],
        inputs = [prelink_o, mod_manifest, mod_order] + symver_cmds + all_symvers,
        outputs = [mod_c, out_symvers],
        arguments = [mp_args],
        exec_group = "linux_host",
        mnemonic = "KernelExtModpost",
        progress_message = "MODPOST [M] " + modname,
        use_default_shell_env = False,
    )

    # 5. Compile <modname>.mod.c -> <modname>.mod.o
    all_hdrs = depset(transitive = [sdk.source_headers, sdk.generated_headers])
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

    # 6. Link <modname>.ko (+ optional external module BTF in linux_host!)
    want_btf = sdk.module_btf_enabled and sdk.resolve_btfids != None
    linked_ko = ctx.actions.declare_file(out_dir + "/" + modname + (".nobtf.ko" if want_btf else ".ko"))
    ko_inputs = [prelink_o, mod_o, sdk.module_lds]
    ko_args = ctx.actions.args()
    for k, v in REPRODUCIBLE_ENV.items():
        ko_args.add("--env", k + "=" + v)
    ko_args.add("--")
    ko_args.add(target_cc.ld)
    ko_args.add("-r")
    ko_args.add_all(base_ldflags)
    ko_args.add("-T", sdk.module_lds.path)
    ko_args.add("-o", linked_ko.path)
    ko_args.add(prelink_o.path, mod_o.path)
    if sdk.module_common_o:
        ko_inputs.append(sdk.module_common_o)
        ko_args.add(sdk.module_common_o.path)

    ctx.actions.run(
        executable = ctx.executable._exec_runner,
        tools = target_cc.all_files,
        inputs = ko_inputs,
        outputs = [linked_ko],
        arguments = [ko_args],
        mnemonic = "KernelExtModLink",
        progress_message = "LD [M] " + modname + ".ko",
        use_default_shell_env = False,
    )

    if want_btf:
        ko_file = ctx.actions.declare_file(out_dir + "/" + modname + ".ko")
        btf_flags_str = " ".join(sdk.module_btf_flags) if sdk.module_btf_flags else "-j1 --btf_features=encode_force,var,float,enum64,decl_tag,type_tag,optimized_func,consistent_func,decl_tag_kfuncs,distilled_base --lang_exclude=rust"
        btf_lines = [
            "set -euo pipefail",
            'cp "$RL_EXECROOT/' + linked_ko.path + '" "$RL_EXECROOT/' + ko_file.path + '"',
            'chmod u+w "$RL_EXECROOT/' + ko_file.path + '"',
            'LLVM_OBJCOPY="kbuild-objcopy" pahole -J ' + btf_flags_str + ' --btf_base "$RL_EXECROOT/' + sdk.vmlinux.path + '" "$RL_EXECROOT/' + ko_file.path + '"',
            '"$RL_EXECROOT/' + sdk.resolve_btfids.path + '" -b "$RL_EXECROOT/' + sdk.vmlinux.path + '" "$RL_EXECROOT/' + ko_file.path + '"',
        ]
        btf_script = ctx.actions.declare_file(out_dir + "/" + modname + "_btf.sh")
        ctx.actions.write(output = btf_script, content = "\n".join(btf_lines) + "\n")
        btf_args = ctx.actions.args()
        btf_args.add("--bash", linux_host_tools.bash.path)
        btf_args.add("--recipe-file", btf_script.path)
        add_host_tool_shims(btf_args, linux_host_tools, elf_btf = elf_btf)
        btf_args.add("--wrapper", "pahole=" + build_pahole_wrapper_body(elf_btf.pahole.path))
        if target_cc.objcopy:
            btf_args.add("--wrapper", 'kbuild-objcopy=exec "$RL_EXECROOT/' + target_cc.objcopy + '" "$@"')
        for k, v in REPRODUCIBLE_ENV.items():
            btf_args.add("--env", k + "=" + v)
        ctx.actions.run(
            executable = ctx.executable._linux_recipe_runner,
            tools = depset(direct = [sdk.resolve_btfids], transitive = [linux_host_tools.all_files, elf_btf.all_files, target_cc.all_files]),
            inputs = [linked_ko, sdk.vmlinux, btf_script],
            outputs = [ko_file],
            arguments = [btf_args],
            exec_group = "linux_host",
            mnemonic = "KernelExtModBtf",
            progress_message = "BTF [M] " + modname + ".ko",
            use_default_shell_env = False,
        )
    else:
        ko_file = linked_ko

    return [
        DefaultInfo(files = depset([ko_file])),
        OutputGroupInfo(ko = depset([ko_file]), symvers = depset([out_symvers])),
        KernelModuleInfo(
            kernel_label = sdk.kernel_label,
            modname = modname,
            ko = ko_file,
            symvers = out_symvers,
            transitive_symvers = depset(direct = [out_symvers], transitive = [d[KernelModuleInfo].transitive_symvers for d in ctx.attr.deps]),
            hdrs = depset(transitive = [d[KernelModuleInfo].hdrs for d in ctx.attr.deps]),
            includes = depset(transitive = [d[KernelModuleInfo].includes for d in ctx.attr.deps]),
        ),
        KernelRustModuleInfo(
            modname = modname,
            crate_root = crate_root,
            srcs = depset(ctx.files.srcs),
            kernel_label = sdk.kernel_label,
        ),
    ]

linux_rust_module = rule(
    implementation = _linux_rust_module_impl,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo], mandatory = True),
        "srcs": attr.label_list(allow_files = [".rs"], mandatory = True),
        "crate_root": attr.label(allow_single_file = [".rs"]),
        "modname": attr.string(default = ""),
        "rustc_flags": attr.string_list(default = []),
        "cfg_flags": attr.string_list(default = []),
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
        "_linux_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
        config_common.toolchain_type("//linux/toolchains:rust_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
    doc = "Builds an out-of-tree Rust-for-Linux kernel module (.ko) with cross-language C <-> Rust Module.symvers chaining.",
)
