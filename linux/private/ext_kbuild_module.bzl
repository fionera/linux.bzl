"""Zero-shell legacy third-party M=... Kbuild module fallback against a prepared sandbox KDIR."""

load("//linux:providers.bzl", "KernelModuleInfo", "KernelSdkInfo", "LinuxKernelInfo")
load(
    "//linux/private:reproducibility.bzl",
    "REPRODUCIBLE_ENV",
    "build_pkg_config_wrapper_body",
    "extract_cc_info_libs_and_incs",
    "strip_obj_prefix",
)
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_host_cc_wrapper_body",
    "build_pahole_wrapper_body",
    "build_perl_wrapper_body",
    "build_target_cc_wrapper_body",
    "resolve_target_cc",
)
load("//linux/toolchains:defs.bzl", "ExecCcInfo")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _linux_kbuild_module_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    kinfo = ctx.attr.kernel[LinuxKernelInfo]

    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    make_info = eg_tcs["//linux/toolchains:make_toolchain_type"].make_info
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf
    m4_tc = eg_tcs["@rules_m4//m4:toolchain_type"].m4_toolchain
    flex_tc = eg_tcs["@rules_flex//flex:toolchain_type"].flex_toolchain
    bison_tc = eg_tcs["@rules_bison//bison:toolchain_type"].bison_toolchain

    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)
    exec_cc = ctx.attr._linux_exec_cc[ExecCcInfo].cc

    # Collect chained extra symbol tables from deps
    extra_symvers = []
    dep_hdrs = []
    dep_incs = []
    for dep in ctx.attr.deps:
        mi = dep[KernelModuleInfo]
        if mi.kernel_label != sdk.kernel_label:
            fail("linux_kbuild_module '{}': dep '{}' was built for kernel '{}', not '{}'".format(
                ctx.label,
                dep.label,
                mi.kernel_label,
                sdk.kernel_label,
            ))
        extra_symvers.append(mi.transitive_symvers)
        dep_hdrs.append(mi.hdrs)
        dep_incs.append(mi.includes)

    extra_symver_list = depset(transitive = extra_symvers).to_list()
    extra_inc_list = depset(transitive = dep_incs).to_list()

    out_dir = ctx.label.name
    ko_outs = [ctx.actions.declare_file(out_dir + "/" + o) for o in ctx.attr.outs]
    out_symvers = ctx.actions.declare_file(out_dir + "/Module.symvers")
    if not ko_outs:
        fail("linux_kbuild_module: 'outs' must contain at least one .ko filename")

    # Stage prepared KDIR in sandbox: symlink every kdir_file + objtool + resolve_btfids + vmlinux + module_common_o
    kdir_stage_files = [
        kinfo.config,
        kinfo.auto_conf,
        sdk.autoconf_h,
        kinfo.kernel_release,
        sdk.module_symvers,
        sdk.module_lds,
        sdk.modpost,
        sdk.vmlinux,
    ]
    for opt in (sdk.module_common_o, sdk.objtool, sdk.resolve_btfids, sdk.genksyms, sdk.gendwarfksyms):
        if opt != None:
            kdir_stage_files.append(opt)

    all_kdir_files = depset(direct = kdir_stage_files, transitive = [sdk.kdir_files, sdk.generated_headers]).to_list()

    bison_data = bison_tc.bison_env.get("BISON_PKGDATADIR", bison_tc.bison_tool.executable.dirname.rsplit("/", 1)[0] + "/data")
    src_pkg_dir = (ctx.label.package + "/" + ctx.attr.kbuild_dir).strip("/") if ctx.attr.kbuild_dir else ctx.label.package

    recipe_lines = [
        "set -euo pipefail",
        'export BISON_PKGDATADIR="$RL_EXECROOT/' + bison_data + '"',
        'export M4="$RL_EXECROOT/' + m4_tc.m4_tool.executable.path + '"',
        'SRC_ABS="$RL_EXECROOT/' + sdk.srctree_root + '"',
        'KDIR="$PWD/_kdir"',
        'MDIR="$PWD/_extmod"',
        'mkdir -p "$KDIR" "$MDIR"',
    ]

    # Populate prepared KDIR via symlinks to Bazel-built kernel artifacts
    seen_krel = {}
    for f in sorted(all_kdir_files, key = lambda x: x.path):
        if f.is_directory:
            recipe_lines.append('cp -rsf "$RL_EXECROOT/' + f.path + '/." "$KDIR/" 2>/dev/null || cp -a "$RL_EXECROOT/' + f.path + '/." "$KDIR/"')
            continue
        rel = strip_obj_prefix(f.path, sdk.objtree_root)
        if rel.startswith("..") or rel in seen_krel:
            continue
        seen_krel[rel] = True
        if "/" in rel:
            dpart = rel.rsplit("/", 1)[0]
            recipe_lines.append('mkdir -p "$KDIR/' + dpart + '"')
        recipe_lines.append('ln -sfn "$RL_EXECROOT/' + f.path + '" "$KDIR/' + rel + '"')

    # Ensure auto.conf.cmd exists and copy writable driver sources into $MDIR
    recipe_lines.append('mkdir -p "$KDIR/include/config" && [ -e "$KDIR/include/config/auto.conf.cmd" ] || : > "$KDIR/include/config/auto.conf.cmd"')
    recipe_lines.append('mkdir -p "$KDIR/scripts/basic" && kbuild-hostcc -O2 -I"$SRC_ABS/scripts/include" "$SRC_ABS/scripts/basic/fixdep.c" -o "$KDIR/scripts/basic/fixdep"')
    for sf in sorted(ctx.files.srcs, key = lambda x: x.path):
        if src_pkg_dir and sf.path.startswith(src_pkg_dir + "/"):
            srel = sf.path[len(src_pkg_dir) + 1:]
        else:
            srel = sf.basename
        if "/" in srel:
            recipe_lines.append('mkdir -p "$MDIR/' + srel.rsplit("/", 1)[0] + '"')
        recipe_lines.append('cp "$RL_EXECROOT/' + sf.path + '" "$MDIR/' + srel + '"')
        recipe_lines.append('chmod u+w "$MDIR/' + srel + '"')

    extra_sym_arg = " ".join(['$RL_EXECROOT/' + s.path for s in extra_symver_list])
    extra_cflags = " ".join(["-I$RL_EXECROOT/" + d for d in extra_inc_list])

    mk_parts = [
        'make -j4',
        '-C "$SRC_ABS"',
        'O="$KDIR"',
        'M="$MDIR"',
        'ARCH="' + sdk.arch + '"',
        'SHELL="$RL_SHIM_DIR/bash"',
        'CONFIG_SHELL="$RL_SHIM_DIR/bash"',
        'CC=kbuild-cc LD=kbuild-ld AS=kbuild-cc AR=kbuild-ar NM=kbuild-nm',
        'OBJCOPY=kbuild-objcopy OBJDUMP=kbuild-objdump READELF=kbuild-readelf STRIP=kbuild-strip',
        'HOSTCC=kbuild-hostcc HOSTCXX=kbuild-hostcxx HOSTAR=kbuild-hostar HOSTLD=kbuild-hostld',
        'HOSTPKG_CONFIG=kbuild-pkg-config LEX=flex YACC=bison AWK=gawk BC=bc PAHOLE=pahole',
    ]
    if target_cc.is_clang:
        mk_parts.append("LLVM=1")
    if extra_sym_arg:
        mk_parts.append('KBUILD_EXTRA_SYMBOLS="' + extra_sym_arg + '"')
    if extra_cflags:
        mk_parts.append('EXTRA_CFLAGS="' + extra_cflags + '"')
    for ma in ctx.attr.make_args:
        mk_parts.append(ma)
    mk_parts.append("modules")
    recipe_lines.append(" ".join(mk_parts))

    # Copy produced .ko files and Module.symvers to declared Bazel outputs
    for rel_out, out_f in zip(ctx.attr.outs, ko_outs):
        recipe_lines.append('mkdir -p "$(dirname "$RL_EXECROOT/' + out_f.path + '")"')
        recipe_lines.append('cp "$MDIR/' + rel_out + '" "$RL_EXECROOT/' + out_f.path + '"')
    recipe_lines.append('if [ -f "$MDIR/Module.symvers" ]; then cp "$MDIR/Module.symvers" "$RL_EXECROOT/' + out_symvers.path + '"; else : > "$RL_EXECROOT/' + out_symvers.path + '"; fi')

    recipe_file = ctx.actions.declare_file(out_dir + "_kbuild_recipe.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(recipe_lines) + "\n")

    elf_i, elf_l, elf_f = extract_cc_info_libs_and_incs([elf_btf.libelf_cc])
    dw_i, dw_l, dw_f = extract_cc_info_libs_and_incs([elf_btf.libdw_cc])
    z_i, z_l, z_f = extract_cc_info_libs_and_incs([elf_btf.zlib_cc])
    cr_i, cr_l, cr_f = extract_cc_info_libs_and_incs([elf_btf.libcrypto_cc])
    pkg_cfg_body = build_pkg_config_wrapper_body(elf_i, elf_l, dw_i, dw_l, z_i, z_l, cr_i, cr_l)
    hostcc_lib_map = {"-lelf": elf_l + z_l, "-ldw": dw_l + elf_l + z_l, "-lz": z_l, "-lcrypto": cr_l}

    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    add_host_tool_shims(args, host_tools, make_info = make_info, flex_tc = flex_tc, bison_tc = bison_tc, m4_tc = m4_tc, elf_btf = elf_btf)
    args.add("--wrapper", "perl=" + build_perl_wrapper_body(host_tools))
    args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
    args.add("--wrapper", "kbuild-hostcc=" + build_host_cc_wrapper_body(exec_cc, elf_i + dw_i + z_i + cr_i, [], hostcc_lib_map))
    args.add("--wrapper", "kbuild-hostcxx=" + build_host_cc_wrapper_body(exec_cc, elf_i + dw_i + z_i + cr_i, [], hostcc_lib_map))
    args.add("--wrapper", "pahole=" + build_pahole_wrapper_body(elf_btf.pahole.path))
    args.add("--wrapper", "kbuild-pkg-config=" + pkg_cfg_body)
    if exec_cc.ar:
        args.add("--wrapper", 'kbuild-hostar=exec "$RL_EXECROOT/' + exec_cc.ar + '" "$@"')
    if exec_cc.ld:
        args.add("--wrapper", 'kbuild-hostld=exec "$RL_EXECROOT/' + exec_cc.ld + '" "$@"')
    if target_cc.ld:
        args.add("--wrapper", 'kbuild-ld=exec "$RL_EXECROOT/' + target_cc.ld + '" "$@"')
    if target_cc.ar:
        args.add("--wrapper", 'kbuild-ar=exec "$RL_EXECROOT/' + target_cc.ar + '" "$@"')
    if target_cc.nm:
        args.add("--wrapper", 'kbuild-nm=exec "$RL_EXECROOT/' + target_cc.nm + '" "$@"')
    if target_cc.objcopy:
        args.add("--wrapper", 'kbuild-objcopy=exec "$RL_EXECROOT/' + target_cc.objcopy + '" "$@"')
    if target_cc.objdump:
        args.add("--wrapper", 'kbuild-objdump=exec "$RL_EXECROOT/' + target_cc.objdump + '" "$@"')
    if target_cc.readelf:
        args.add("--wrapper", 'kbuild-readelf=exec "$RL_EXECROOT/' + target_cc.readelf + '" "$@"')
    if target_cc.strip:
        args.add("--wrapper", 'kbuild-strip=exec "$RL_EXECROOT/' + target_cc.strip + '" "$@"')
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    all_inputs = depset(
        direct = [recipe_file] + list(ctx.files.srcs) + all_kdir_files + extra_symver_list,
        transitive = [sdk.source_files, sdk.source_headers] + dep_hdrs,
    )
    all_tools = depset(
        transitive = [
            host_tools.all_files,
            make_info.all_files,
            elf_btf.all_files,
            m4_tc.all_files,
            flex_tc.all_files,
            bison_tc.all_files,
            target_cc.all_files,
            exec_cc.all_files,
            elf_f,
            dw_f,
            z_f,
            cr_f,
        ],
    )

    ctx.actions.run(
        executable = ctx.executable._linux_recipe_runner,
        tools = [all_tools, bison_tc.bison_tool, flex_tc.flex_tool, m4_tc.m4_tool],
        inputs = all_inputs,
        outputs = ko_outs + [out_symvers],
        arguments = [args],
        exec_group = "linux_host",
        mnemonic = "KernelLegacyKbuildMod",
        progress_message = "KBUILD [M] " + ctx.label.name,
        use_default_shell_env = False,
    )

    primary_ko = ko_outs[0]
    modname = primary_ko.basename[:-3] if primary_ko.basename.endswith(".ko") else ctx.label.name

    return [
        DefaultInfo(files = depset(ko_outs)),
        OutputGroupInfo(
            ko = depset(ko_outs),
            symvers = depset([out_symvers]),
        ),
        KernelModuleInfo(
            kernel_label = sdk.kernel_label,
            modname = modname,
            ko = primary_ko,
            symvers = out_symvers,
            transitive_symvers = depset(direct = [out_symvers], transitive = extra_symvers),
            hdrs = depset(direct = ctx.files.hdrs, transitive = dep_hdrs),
            includes = depset(transitive = dep_incs),
        ),
    ]

linux_kbuild_module = rule(
    implementation = _linux_kbuild_module_impl,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo, LinuxKernelInfo], mandatory = True),
        "srcs": attr.label_list(allow_files = True, mandatory = True),
        "hdrs": attr.label_list(allow_files = [".h"], default = []),
        "kbuild_dir": attr.string(default = ""),
        "outs": attr.string_list(mandatory = True),
        "deps": attr.label_list(providers = [KernelModuleInfo], default = []),
        "make_args": attr.string_list(default = []),
        "_linux_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
        "_linux_exec_cc": attr.label(
            default = Label("//linux/toolchains:exec_cc"),
            providers = [ExecCcInfo],
            cfg = config.exec("linux_host"),
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
    doc = "Builds a legacy third-party M=... Kbuild external driver hermetically against a prepared KDIR.",
)
