"""Zero-sync, zero-shell out-of-tree C/Assembly kernel module rule (Module.symvers, MODVERSIONS, BTF)."""

load("//linux:providers.bzl", "KernelCompileCommandsInfo", "KernelHeadersInfo", "KernelLibraryInfo", "KernelModuleInfo", "KernelSdkInfo")
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_pahole_wrapper_body",
    "build_target_cc_wrapper_body",
    "resolve_target_cc",
)
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _linux_cc_module_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    linux_host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf

    modname = ctx.attr.modname if ctx.attr.modname else ctx.label.name
    out_dir = ctx.label.name

    # Validate & collect chained module dependencies
    dep_symvers_sets = [depset([sdk.module_symvers])]
    dep_hdrs_sets = [sdk.source_headers, sdk.generated_headers, depset(ctx.files.hdrs)]
    dep_inc_sets = [depset([relative_path(".", ctx.label.package + "/" + d if ctx.label.package else d) for d in ctx.attr.includes])]
    dep_def_sets = [depset(ctx.attr.local_defines)]
    dep_lib_objs = []
    dep_lib_srcs = []
    dep_lib_cmds = []
    dep_cc_frags = []
    dep_mod_symver_trans = []

    for dep in ctx.attr.deps:
        if KernelModuleInfo in dep:
            mi = dep[KernelModuleInfo]
            if mi.kernel_label != sdk.kernel_label:
                fail("linux_cc_module '{}': dep '{}' was built against kernel '{}', not '{}'".format(
                    ctx.label,
                    dep.label,
                    mi.kernel_label,
                    sdk.kernel_label,
                ))
            dep_symvers_sets.append(mi.transitive_symvers)
            dep_mod_symver_trans.append(mi.transitive_symvers)
            dep_hdrs_sets.append(mi.hdrs)
            dep_inc_sets.append(mi.includes)
        elif KernelLibraryInfo in dep:
            li = dep[KernelLibraryInfo]
            if li.kernel_label != sdk.kernel_label:
                fail("linux_cc_module '{}': dep '{}' was built against kernel '{}', not '{}'".format(
                    ctx.label,
                    dep.label,
                    li.kernel_label,
                    sdk.kernel_label,
                ))
            dep_lib_objs.append(li.objs)
            dep_lib_srcs.append(li.srcs)
            dep_lib_cmds.append(li.symver_cmds)
            dep_hdrs_sets.append(li.hdrs)
            dep_inc_sets.append(li.includes)
            dep_def_sets.append(li.local_defines)
        elif KernelHeadersInfo in dep:
            hi = dep[KernelHeadersInfo]
            dep_hdrs_sets.extend([hi.hdrs, hi.textual_hdrs])
            dep_inc_sets.append(hi.includes)
            dep_def_sets.append(hi.local_defines)
        if KernelCompileCommandsInfo in dep:
            dep_cc_frags.append(dep[KernelCompileCommandsInfo].fragments)

    all_hdrs = depset(transitive = dep_hdrs_sets)
    all_inc_dirs = depset(transitive = dep_inc_sets).to_list()
    all_symvers = depset(transitive = dep_symvers_sets).to_list()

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
    for d in depset(transitive = dep_def_sets).to_list():
        user_flags.append("-D" + d)
    user_flags.extend(ctx.attr.copts)

    # 1. Compile each .c / .S source as its own Bazel action with unused_inputs_list!
    obj_files = depset(transitive = dep_lib_objs).to_list()
    symver_cmd_files = depset(transitive = dep_lib_cmds).to_list()
    cc_entries = []
    modver_mode = sdk.modversions_mode
    modver_tool = sdk.gendwarfksyms if modver_mode == "gendwarfksyms" else sdk.genksyms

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

        tu_defines = [
            '-DKBUILD_MODFILE="' + modname + '"',
            '-DKBUILD_BASENAME="' + stem + '"',
            '-DKBUILD_MODNAME="' + modname + '"',
        ]
        tu_flags = (base_aflags if is_asm else base_cflags) + tu_defines + user_flags

        args = ctx.actions.args()
        args.add("--cc", target_cc.cc)
        args.add("--out", raw_o)
        args.add("--depfile", depfile)
        args.add("--unused-out", unused_file)
        for k, v in REPRODUCIBLE_ENV.items():
            args.add("--env", k + "=" + v)
        cc_args = ctx.actions.args()
        cc_args.add("--")
        cc_args.add_all(target_cc.cc_prefix_flags)
        cc_args.add_all(tu_flags)
        cc_args.add(depfile, format = "-Wp,-MMD,%s")
        cc_args.add("-c", src)
        cc_args.add("-o", raw_o)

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
            final_o = raw_o
            obj_files.append(final_o)

        cc_entries.append({
            "file": src.path,
            "arguments": [target_cc.cc] + list(target_cc.cc_prefix_flags) + tu_flags + ["-c", src.path, "-o", raw_o.path],
        })
        # Always emit .<stem>.o.cmd (source_/deps_ for modpost srcversion=, plus optional MODVERSIONS CRCs)
        cmd_f = ctx.actions.declare_file(out_dir + "/objs/." + stem + ".o.cmd")
        if modver_mode and modver_tool != None:
            sv_lines = [
                "set -euo pipefail",
                'printf \'savedcmd_%s := true\\nsource_%s := %s\\ndeps_%s := %s\\n\' "' + final_o.path + '" "' + final_o.path + '" "' + src.path + '" "' + final_o.path + '" "' + src.path + '" > "' + cmd_f.path + '"',
                'kbuild-nm "' + final_o.path + '" 2>/dev/null > ._nm.tmp || true',
                'if grep -q \' __export_symbol_\' ._nm.tmp; then',
            ]
            if modver_mode == "gendwarfksyms":
                sv_lines.append(
                    '  kbuild-nm "' + final_o.path + '" | sed -n \'s/.* __export_symbol_\\(.*\\)/\\1/p\' | "$RL_EXECROOT/' + modver_tool.path + '" "' + final_o.path + '" >> "' + cmd_f.path + '"'
                )
            else:
                q_fl = " ".join(["'" + fl.replace("'", "'\"'\"'") + "'" for fl in tu_flags])
                if is_asm:
                    sv_lines.append(
                        '  { echo "#include <linux/kernel.h>"; echo "#include <asm/asm-prototypes.h>"; ' +
                        'kbuild-nm "' + final_o.path + '" | sed -n \'s/.* __export_symbol_\\(.*\\)/EXPORT_SYMBOL(\\1);/p\'; } ' +
                        '| kbuild-cc -E -D__GENKSYMS__ ' + q_fl + ' -xc - | "$RL_EXECROOT/' + modver_tool.path + '" -r /dev/null >> "' + cmd_f.path + '"'
                    )
                else:
                    sv_lines.append(
                        '  kbuild-cc -E -D__GENKSYMS__ ' + q_fl + ' "' + src.path + '" | "$RL_EXECROOT/' + modver_tool.path + '" -r /dev/null >> "' + cmd_f.path + '"'
                    )
            sv_lines.append("fi")
            sv_script = ctx.actions.declare_file(out_dir + "/objs/" + stem + "_symver.sh")
            ctx.actions.write(output = sv_script, content = "\n".join(sv_lines) + "\n")

            sv_args = ctx.actions.args()
            sv_args.add("--bash", linux_host_tools.bash.path)
            sv_args.add("--recipe-file", sv_script.path)
            add_host_tool_shims(sv_args, linux_host_tools)
            sv_args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
            if target_cc.nm:
                sv_args.add("--wrapper", "kbuild-nm=exec \"$RL_EXECROOT/" + target_cc.nm + "\" \"$@\"")
            for k, v in REPRODUCIBLE_ENV.items():
                sv_args.add("--env", k + "=" + v)

            sv_in = [final_o, sv_script] + ([src] if modver_mode != "gendwarfksyms" else [])
            sv_trans = [all_hdrs] if modver_mode != "gendwarfksyms" else []
            ctx.actions.run(
                executable = ctx.executable._linux_recipe_runner,
                tools = depset(direct = [modver_tool], transitive = [linux_host_tools.all_files, target_cc.all_files]),
                inputs = depset(direct = sv_in, transitive = sv_trans),
                outputs = [cmd_f],
                arguments = [sv_args],
                exec_group = "linux_host",
                mnemonic = "KernelExtModSymver",
                progress_message = "SYMVER [M] {}/{}.o ({})".format(modname, stem, modver_mode),
                use_default_shell_env = False,
            )
            symver_cmd_files.append(cmd_f)
        else:
            ctx.actions.write(
                output = cmd_f,
                content = "savedcmd_{o} := true\nsource_{o} := {s}\ndeps_{o} := {s}\n".format(o = final_o.path, s = src.path),
            )
            symver_cmd_files.append(cmd_f)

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
    # List individual member .o files in <modname>.mod (exact upstream Kbuild convention!)
    # so modpost reads each objs/.<stem>.o.cmd for real CONFIG_MODVERSIONS CRCs!
    mod_manifest = ctx.actions.declare_file(out_dir + "/" + modname + ".mod")
    ctx.actions.write(output = mod_manifest, content = "\n".join([f.path for f in obj_files]) + "\n")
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
        inputs = depset(direct = [prelink_o, mod_manifest, mod_order] + obj_files + symver_cmd_files + all_symvers + list(ctx.files.srcs), transitive = dep_lib_srcs),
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

    # 5. Final module link: ld -r -T scripts/module.lds -> <modname>.ko (or raw.ko if BTF enabled)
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

    # 6. Optional BTF generation (pahole -J -j1 --btf_features=...,distilled_base + resolve_btfids) in linux_host!
    if want_btf:
        ko_file = ctx.actions.declare_file(out_dir + "/" + modname + ".ko")
        btf_flags_str = " ".join(sdk.module_btf_flags) if sdk.module_btf_flags else "-j1 --btf_features=encode_force,var,float,enum64,decl_tag,type_tag,optimized_func,consistent_func,decl_tag_kfuncs,distilled_base"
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

    cc_frag = ctx.actions.declare_file(out_dir + "/compile_commands_frag.json")
    ctx.actions.write(output = cc_frag, content = json.encode(cc_entries))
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
            transitive_symvers = depset(direct = [out_symvers], transitive = dep_mod_symver_trans),
            hdrs = depset(direct = ctx.files.hdrs, transitive = [d[KernelModuleInfo].hdrs for d in ctx.attr.deps if KernelModuleInfo in d] + [d[KernelHeadersInfo].hdrs for d in ctx.attr.deps if KernelHeadersInfo in d] + [d[KernelLibraryInfo].hdrs for d in ctx.attr.deps if KernelLibraryInfo in d]),
            includes = depset(transitive = dep_inc_sets),
        ),
        KernelCompileCommandsInfo(
            fragments = depset(direct = [cc_frag], transitive = dep_cc_frags),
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
        "deps": attr.label_list(default = []),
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
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
)
