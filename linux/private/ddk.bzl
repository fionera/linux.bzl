"""DDK modularity rules: linux_cc_headers (standalone header APIs) & linux_cc_library (reusable kernel .o libs)."""

load(
    "//linux:providers.bzl",
    "KernelCompileCommandsInfo",
    "KernelHeadersInfo",
    "KernelLibraryInfo",
    "KernelModuleInfo",
    "KernelSdkInfo",
)
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_target_cc_wrapper_body",
    "resolve_target_cc",
)
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _pkg_inc_paths(ctx, includes):
    out = []
    for d in includes:
        full = (ctx.label.package + "/" + d) if ctx.label.package else d
        out.append(relative_path(".", full))
    return out

def _linux_cc_headers_impl(ctx):
    hdr_sets = [depset(ctx.files.hdrs)]
    txt_sets = [depset(ctx.files.textual_hdrs)]
    inc_sets = [depset(_pkg_inc_paths(ctx, ctx.attr.includes))]
    def_sets = [depset(ctx.attr.local_defines)]
    for dep in ctx.attr.deps:
        if KernelHeadersInfo in dep:
            hi = dep[KernelHeadersInfo]
            hdr_sets.append(hi.hdrs)
            txt_sets.append(hi.textual_hdrs)
            inc_sets.append(hi.includes)
            def_sets.append(hi.local_defines)
        elif KernelLibraryInfo in dep:
            li = dep[KernelLibraryInfo]
            hdr_sets.append(li.hdrs)
            inc_sets.append(li.includes)
            def_sets.append(li.local_defines)
        elif KernelModuleInfo in dep:
            mi = dep[KernelModuleInfo]
            hdr_sets.append(mi.hdrs)
            inc_sets.append(mi.includes)
    all_hdrs = depset(transitive = hdr_sets + txt_sets)
    return [
        DefaultInfo(files = all_hdrs),
        KernelHeadersInfo(
            hdrs = depset(transitive = hdr_sets),
            textual_hdrs = depset(transitive = txt_sets),
            includes = depset(transitive = inc_sets),
            local_defines = depset(transitive = def_sets),
        ),
    ]

linux_cc_headers = rule(
    implementation = _linux_cc_headers_impl,
    attrs = {
        "hdrs": attr.label_list(allow_files = True, default = []),
        "textual_hdrs": attr.label_list(allow_files = True, default = []),
        "includes": attr.string_list(default = []),
        "local_defines": attr.string_list(default = []),
        "deps": attr.label_list(default = []),
    },
    doc = "Declares a standalone DDK header library (KernelHeadersInfo) consumed by linux_cc_module and linux_cc_library without building a dummy .ko.",
)

def _linux_cc_library_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    linux_host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools

    libname = ctx.label.name
    out_dir = ctx.label.name

    dep_hdrs_sets = [sdk.source_headers, sdk.generated_headers, depset(ctx.files.hdrs)]
    dep_pub_hdrs = [depset(ctx.files.hdrs)]
    dep_inc_sets = [depset(_pkg_inc_paths(ctx, ctx.attr.includes))]
    dep_def_sets = [depset(ctx.attr.local_defines)]
    dep_obj_sets = []
    dep_src_sets = [depset(ctx.files.srcs)]
    dep_cmd_sets = []
    dep_cc_frags = []

    for dep in ctx.attr.deps:
        if KernelHeadersInfo in dep:
            hi = dep[KernelHeadersInfo]
            dep_hdrs_sets.extend([hi.hdrs, hi.textual_hdrs])
            dep_pub_hdrs.extend([hi.hdrs, hi.textual_hdrs])
            dep_inc_sets.append(hi.includes)
            dep_def_sets.append(hi.local_defines)
        elif KernelLibraryInfo in dep:
            li = dep[KernelLibraryInfo]
            if li.kernel_label != sdk.kernel_label:
                fail("linux_cc_library '{}': dep '{}' was built against kernel '{}', not '{}'".format(
                    ctx.label,
                    dep.label,
                    li.kernel_label,
                    sdk.kernel_label,
                ))
            dep_hdrs_sets.append(li.hdrs)
            dep_pub_hdrs.append(li.hdrs)
            dep_inc_sets.append(li.includes)
            dep_def_sets.append(li.local_defines)
            dep_obj_sets.append(li.objs)
            dep_src_sets.append(li.srcs)
            dep_cmd_sets.append(li.symver_cmds)
        elif KernelModuleInfo in dep:
            mi = dep[KernelModuleInfo]
            if mi.kernel_label != sdk.kernel_label:
                fail("linux_cc_library '{}': dep '{}' was built against kernel '{}', not '{}'".format(
                    ctx.label,
                    dep.label,
                    mi.kernel_label,
                    sdk.kernel_label,
                ))
            dep_hdrs_sets.append(mi.hdrs)
            dep_inc_sets.append(mi.includes)
        if KernelCompileCommandsInfo in dep:
            dep_cc_frags.append(dep[KernelCompileCommandsInfo].fragments)

    all_hdrs = depset(transitive = dep_hdrs_sets)
    all_inc_dirs = depset(transitive = dep_inc_sets).to_list()
    all_defines = depset(transitive = dep_def_sets).to_list()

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

    user_flags = ["-I" + d for d in all_inc_dirs]
    if ctx.label.package:
        user_flags.append("-I" + ctx.label.package)
    for d in all_defines:
        user_flags.append("-D" + d)
    user_flags.extend(ctx.attr.copts)

    obj_files = []
    cmd_files = []
    cc_entries = []
    modver_mode = sdk.modversions_mode
    modver_tool = sdk.gendwarfksyms if modver_mode == "gendwarfksyms" else sdk.genksyms

    for src in ctx.files.srcs:
        is_asm = src.extension in ("S", "s")
        stem = src.basename[:-(len(src.extension) + 1)]
        need_ot = bool(sdk.objtool and sdk.module_objtool_flags)
        raw_o = ctx.actions.declare_file(out_dir + "/objs/" + stem + (".raw.o" if need_ot else ".o"))
        depfile = ctx.actions.declare_file(out_dir + "/objs/" + stem + ".o.d")
        unused_file = ctx.actions.declare_file(out_dir + "/objs/" + stem + ".o.unused")

        cand_args = ctx.actions.args()
        cand_args.use_param_file("--candidates-file=%s", use_always = True)
        cand_args.set_param_file_format("multiline")
        cand_args.add_all(all_hdrs)

        tu_defines = [
            '-DKBUILD_MODFILE="' + libname + '"',
            '-DKBUILD_BASENAME="' + stem + '"',
            '-DKBUILD_MODNAME="' + libname + '"',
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
            mnemonic = "KernelLibCompile",
            progress_message = "CC [L] " + src.short_path,
            use_default_shell_env = False,
        )

        cc_entries.append({
            "file": src.path,
            "arguments": [target_cc.cc] + list(target_cc.cc_prefix_flags) + tu_flags + ["-c", src.path, "-o", raw_o.path],
        })

        if need_ot:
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
                mnemonic = "KernelLibObjtool",
                progress_message = "OBJTOOL [L] " + final_o.basename,
                use_default_shell_env = False,
            )
            obj_files.append(final_o)
        else:
            final_o = raw_o
            obj_files.append(final_o)

        # Always emit .<stem>.o.cmd (source_ + deps_ for modpost srcversion=, plus optional symver CRCs!)
        cmd_f = ctx.actions.declare_file(out_dir + "/objs/." + stem + ".o.cmd")
        if modver_mode and modver_tool != None:
            sv_lines = [
                "set -euo pipefail",
                'printf \'savedcmd_%s := true\\nsource_%s := %s\\ndeps_%s := %s\\n\' "' + final_o.path + '" "' + final_o.path + '" "' + src.path + '" "' + final_o.path + '" "' + src.path + '" > "' + cmd_f.path + '"',
                'kbuild-nm "' + final_o.path + '" 2>/dev/null > ._nm.tmp || true',
                "if grep -q ' __export_symbol_' ._nm.tmp; then",
            ]
            if modver_mode == "gendwarfksyms":
                sv_lines.append("  sed -n 's/.* __export_symbol_\\(.*\\)/\\1/p' ._nm.tmp | \"$RL_EXECROOT/" + modver_tool.path + '" "' + final_o.path + '" >> "' + cmd_f.path + '"')
            else:
                q_flags = " ".join(["'" + fl.replace("'", "'\"'\"'") + "'" for fl in tu_flags])
                sv_lines.append('  kbuild-cc -E -D__GENKSYMS__ ' + q_flags + ' "' + src.path + '" | "$RL_EXECROOT/' + modver_tool.path + '" -r /dev/null >> "' + cmd_f.path + '"')
            sv_lines.append("fi")
            sv_script = ctx.actions.declare_file(out_dir + "/objs/" + stem + "_symver.sh")
            ctx.actions.write(output = sv_script, content = "\n".join(sv_lines) + "\n")
            sv_args = ctx.actions.args()
            sv_args.add("--bash", linux_host_tools.bash.path)
            sv_args.add("--recipe-file", sv_script.path)
            add_host_tool_shims(sv_args, linux_host_tools)
            sv_args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
            if target_cc.nm:
                sv_args.add("--wrapper", 'kbuild-nm=exec "$RL_EXECROOT/' + target_cc.nm + '" "$@"')
            for k, v in REPRODUCIBLE_ENV.items():
                sv_args.add("--env", k + "=" + v)
            ctx.actions.run(
                executable = ctx.executable._linux_recipe_runner,
                tools = depset(direct = [modver_tool], transitive = [linux_host_tools.all_files, target_cc.all_files]),
                inputs = depset(direct = [final_o, src, sv_script], transitive = [all_hdrs] if modver_mode == "genksyms" else []),
                outputs = [cmd_f],
                arguments = [sv_args],
                exec_group = "linux_host",
                mnemonic = "KernelLibSymver",
                progress_message = "SYMVER [L] " + final_o.basename,
                use_default_shell_env = False,
            )
        else:
            ctx.actions.write(
                output = cmd_f,
                content = "savedcmd_{o} := true\nsource_{o} := {s}\ndeps_{o} := {s}\n".format(o = final_o.path, s = src.path),
            )
        cmd_files.append(cmd_f)

    cc_frag = ctx.actions.declare_file(out_dir + "/compile_commands_frag.json")
    ctx.actions.write(output = cc_frag, content = json.encode(cc_entries))

    all_objs = depset(direct = obj_files, transitive = dep_obj_sets)
    return [
        DefaultInfo(files = all_objs),
        KernelLibraryInfo(
            kernel_label = sdk.kernel_label,
            objs = all_objs,
            srcs = depset(transitive = dep_src_sets),
            symver_cmds = depset(direct = cmd_files, transitive = dep_cmd_sets),
            hdrs = depset(transitive = dep_pub_hdrs),
            includes = depset(transitive = dep_inc_sets),
            local_defines = depset(transitive = dep_def_sets),
        ),
        KernelCompileCommandsInfo(
            fragments = depset(direct = [cc_frag], transitive = dep_cc_frags),
        ),
    ]

linux_cc_library = rule(
    implementation = _linux_cc_library_impl,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo], mandatory = True),
        "srcs": attr.label_list(allow_files = [".c", ".S", ".s"], mandatory = True),
        "hdrs": attr.label_list(allow_files = True, default = []),
        "includes": attr.string_list(default = []),
        "copts": attr.string_list(default = []),
        "local_defines": attr.string_list(default = []),
        "deps": attr.label_list(default = []),
        "_cc_runner": attr.label(
            default = Label("//linux/tools:kbuild_cc_runner"),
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
    doc = "Compiles reusable kernel .o object files (KernelLibraryInfo) that link directly into linux_cc_module without creating separate .ko modules.",
)
