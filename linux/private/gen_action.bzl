"""Zero-shell generic Kbuild action (codegen, hostprogs, modpost, .ko, vmlinux, bzImage)."""

load("//linux:providers.bzl", "KernelArchiveInfo")
load("//linux/toolchains:defs.bzl", "ExecCcInfo", "ExecPyInfo")
load(
    "//linux/private:reproducibility.bzl",
    "REPRODUCIBLE_ENV",
    "build_pkg_config_wrapper_body",
    "declare_obj_file",
    "extract_cc_info_libs_and_incs",
    "relative_path",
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
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _kernel_gen_action_impl(ctx):
    use_linux_host = ctx.attr.linux_host
    eg = "linux_host" if use_linux_host else None

    if use_linux_host:
        eg_tcs = ctx.exec_groups["linux_host"].toolchains
        host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
        make_info = eg_tcs["//linux/toolchains:make_toolchain_type"].make_info
        elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf
        m4_tc = eg_tcs["@rules_m4//m4:toolchain_type"].m4_toolchain
        flex_tc = eg_tcs["@rules_flex//flex:toolchain_type"].flex_toolchain
        bison_tc = eg_tcs["@rules_bison//bison:toolchain_type"].bison_toolchain
        py_tc = ctx.attr._linux_exec_py[ExecPyInfo]
        rust_tc = eg_tcs["//linux/toolchains:rust_toolchain_type"]
        rust_info = rust_tc.rust_info if rust_tc != None else None
        recipe_runner = ctx.executable._linux_recipe_runner
    else:
        host_tools = ctx.toolchains["//linux/toolchains:host_tools_toolchain_type"].host_tools
        make_info = ctx.toolchains["//linux/toolchains:make_toolchain_type"].make_info
        elf_btf = None
        m4_tc = ctx.toolchains["@rules_m4//m4:toolchain_type"].m4_toolchain
        flex_tc = ctx.toolchains["@rules_flex//flex:toolchain_type"].flex_toolchain
        bison_tc = ctx.toolchains["@rules_bison//bison:toolchain_type"].bison_toolchain
        py_tc = ctx.attr._exec_py[ExecPyInfo]
        rust_tc = ctx.toolchains["//linux/toolchains:rust_toolchain_type"]
        rust_info = rust_tc.rust_info if rust_tc != None else None
        recipe_runner = ctx.executable._recipe_runner

    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)
    exec_cc = ctx.attr._linux_exec_cc[ExecCcInfo].cc if use_linux_host else ctx.attr._exec_cc[ExecCcInfo].cc

    obj_prefix = ctx.attr.obj_prefix
    out_files = []
    out_groups = {}
    pm_ext = rust_info.proc_macro_ext if rust_info != None else "so"
    for raw_rel in ctx.attr.out_rels:
        rel = raw_rel.replace("{{PROC_MACRO_EXT}}", pm_ext)
        f = declare_obj_file(ctx, rel, obj_prefix)
        out_files.append(f)
        out_groups[rel] = depset([f])

    if not out_files:
        fail("kernel_gen_action: out_rels must be non-empty")

    first_rel = ctx.attr.out_rels[0].replace("{{PROC_MACRO_EXT}}", pm_ext)
    suffix = "/" + first_rel
    objtree_root = out_files[0].path[:-len(suffix)]

    # Determine srctree_root from srctree_anchor file if provided
    if ctx.file.srctree_anchor:
        srctree_root = ctx.file.srctree_anchor.dirname
    else:
        srctree_root = objtree_root
    rel_srctree = relative_path(objtree_root, srctree_root)

    # Substitute quote-proof relative tokens in recipe commands and env
    def subst(s):
        return (
            s.replace("{{SRCTREE}}", rel_srctree)
            .replace("{{OBJTREE}}", ".")
            .replace("{{CC}}", "kbuild-cc")
            .replace("{{LD}}", "kbuild-ld")
            .replace("{{AR}}", "kbuild-ar")
            .replace("{{NM}}", "kbuild-nm")
            .replace("{{OBJCOPY}}", "kbuild-objcopy")
            .replace("{{OBJDUMP}}", "kbuild-objdump")
            .replace("{{READELF}}", "kbuild-readelf")
            .replace("{{STRIP}}", "kbuild-strip")
            .replace("{{HOSTCC}}", "kbuild-hostcc")
            .replace("{{HOSTCXX}}", "kbuild-hostcxx")
            .replace("{{HOSTAR}}", "kbuild-hostar")
            .replace("{{HOSTLD}}", "kbuild-hostld")
            .replace("{{HOSTPKG_CONFIG}}", "kbuild-pkg-config")
            .replace("{{MAKE}}", "make")
            .replace("{{BASH}}", "bash")
            .replace("{{AWK}}", "gawk")
            .replace("{{BC}}", "bc")
            .replace("{{FLEX}}", "flex")
            .replace("{{BISON}}", "bison")
            .replace("{{M4}}", "m4")
            .replace("{{PAHOLE}}", "pahole")
            .replace("{{DEPMOD}}", "depmod")
            .replace("{{OPENSSL}}", "openssl")
            .replace("{{PYTHON3}}", "python3")
            .replace("{{PERL}}", "perl")
            .replace("{{RUSTC}}", "kbuild-rustc")
            .replace("{{BINDGEN}}", "kbuild-bindgen")
            .replace("{{PROC_MACRO_EXT}}", pm_ext)
            .replace("{{RUST_LIB_SRC}}", relative_path(objtree_root, rust_info.rust_lib_src) if rust_info != None else "")
        )

    # Build recipe script executed directly by hermetic GNU Bash 5.3 (ZERO run_shell!)
    bison_data = bison_tc.bison_env.get("BISON_PKGDATADIR", bison_tc.bison_tool.executable.dirname.rsplit("/", 1)[0] + "/data")
    script_lines = [
        "set -e",
        'export RL_OBJTREE="$PWD"',
        'export BISON_PKGDATADIR="$RL_EXECROOT/' + bison_data + '"',
        'export M4="$RL_EXECROOT/' + m4_tc.m4_tool.executable.path + '"',
    ]
    seen_out_dirs = {}
    out_dirs = []
    for f in out_files:
        rel_dir = relative_path(objtree_root, f.dirname)
        if rel_dir != "." and rel_dir not in seen_out_dirs:
            seen_out_dirs[rel_dir] = True
            out_dirs.append(rel_dir)
    for d in ctx.attr.extra_mkdirs:
        if d != "." and d not in seen_out_dirs:
            seen_out_dirs[d] = True
            out_dirs.append(d)
    for i in range(0, len(out_dirs), 64):
        script_lines.append("mkdir -p " + " ".join(['"' + d + '"' for d in out_dirs[i:i + 64]]))
    # Create parent dirs before any relative `/../` path segment (e.g. arch/x86/boot/compressed/../voffset.h)
    seen_dotdot = {}
    for cmd in ctx.attr.cmds:
        for tok in subst(cmd).replace("'", " ").replace('"', " ").replace(";", " ").split(" "):
            if "/../" in tok and not tok.startswith("/") and not tok.startswith("..") and not tok.startswith("-"):
                pre = tok.split("/../", 1)[0]
                if pre and pre not in seen_dotdot and "$" not in pre:
                    seen_dotdot[pre] = True
                    script_lines.append('mkdir -p "' + pre + '"')
    for k, v in ctx.attr.env.items():
        script_lines.append('export ' + k + '="' + subst(v).replace('"', '\\"') + '"')
    for cmd in ctx.attr.cmds:
        script_lines.append(subst(cmd))

    recipe_file = ctx.actions.declare_file(ctx.label.name + "_recipe.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(script_lines) + "\n")

    # Gather host library includes/libs when running in linux_host (libelf, libdw, zlib, libcrypto)
    host_lib_files = depset()
    hostcc_extra_incs = []
    hostcc_extra_libs = []
    hostcc_lib_map = {}
    pkg_cfg_body = ""
    if elf_btf != None:
        elf_i, elf_l, elf_f = extract_cc_info_libs_and_incs([elf_btf.libelf_cc])
        dw_i, dw_l, dw_f = extract_cc_info_libs_and_incs([elf_btf.libdw_cc])
        z_i, z_l, z_f = extract_cc_info_libs_and_incs([elf_btf.zlib_cc])
        cr_i, cr_l, cr_f = extract_cc_info_libs_and_incs([elf_btf.libcrypto_cc])
        host_lib_files = depset(transitive = [elf_f, dw_f, z_f, cr_f, elf_btf.all_files])
        pkg_cfg_body = build_pkg_config_wrapper_body(elf_i, elf_l, dw_i, dw_l, z_i, z_l, cr_i, cr_l)
        hostcc_extra_incs = elf_i + dw_i + z_i + cr_i
        hostcc_lib_map = {
            "-lelf": elf_l + z_l,
            "-ldw": dw_l + elf_l + z_l,
            "-lz": z_l,
            "-lcrypto": cr_l,
        }
        if ctx.attr.link_host_elf_libs:
            hostcc_extra_libs = elf_l + z_l

    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    args.add("--chdir", objtree_root)
    add_host_tool_shims(
        args,
        host_tools,
        make_info = make_info,
        flex_tc = flex_tc,
        bison_tc = bison_tc,
        m4_tc = m4_tc,
        elf_btf = elf_btf,
    )
    args.add("--shim", "python3=" + py_tc.interpreter.path)
    args.add("--wrapper", "perl=" + build_perl_wrapper_body(host_tools))
    args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
    args.add("--wrapper", "kbuild-hostcc=" + build_host_cc_wrapper_body(exec_cc, hostcc_extra_incs, hostcc_extra_libs, hostcc_lib_map))
    args.add("--wrapper", "kbuild-hostcxx=" + build_host_cc_wrapper_body(exec_cc, hostcc_extra_incs, hostcc_extra_libs, hostcc_lib_map))
    if elf_btf != None:
        args.add("--wrapper", "pahole=" + build_pahole_wrapper_body(elf_btf.pahole.path))
    if exec_cc.ar:
        args.add("--wrapper", "kbuild-hostar=exec \"$RL_EXECROOT/" + exec_cc.ar + "\" \"$@\"")
        args.add("--wrapper", "llvm-ar=exec \"$RL_EXECROOT/" + exec_cc.ar + "\" \"$@\"")
    if exec_cc.ld:
        args.add("--wrapper", "kbuild-hostld=exec \"$RL_EXECROOT/" + exec_cc.ld + "\" \"$@\"")
        args.add("--wrapper", "ld.lld=exec \"$RL_EXECROOT/" + exec_cc.ld + "\" \"$@\"")
    if pkg_cfg_body:
        args.add("--wrapper", "kbuild-pkg-config=" + pkg_cfg_body)
    if target_cc.ld:
        args.add("--wrapper", "kbuild-ld=exec \"$RL_EXECROOT/" + target_cc.ld + "\" \"$@\"")
    if target_cc.ar:
        args.add("--wrapper", "kbuild-ar=exec \"$RL_EXECROOT/" + target_cc.ar + "\" \"$@\"")
    if target_cc.nm:
        args.add("--wrapper", "kbuild-nm=exec \"$RL_EXECROOT/" + target_cc.nm + "\" \"$@\"")
    if target_cc.objcopy:
        args.add(
            "--wrapper",
            'kbuild-objcopy="$RL_EXECROOT/' + target_cc.objcopy + '" "$@"; rc=$?; ' +
            'if [ "$rc" = 0 ] && [ "$#" -ge 1 ]; then last="${!#}"; [ -f "$last" ] && [ ! -L "$last" ] && chmod u+w "$last" 2>/dev/null || true; fi; ' +
            'exit "$rc"',
        )
    if target_cc.objdump:
        args.add("--wrapper", "kbuild-objdump=exec \"$RL_EXECROOT/" + target_cc.objdump + "\" \"$@\"")
    if target_cc.readelf:
        args.add("--wrapper", "kbuild-readelf=exec \"$RL_EXECROOT/" + target_cc.readelf + "\" \"$@\"")
    if target_cc.strip:
        args.add("--wrapper", "kbuild-strip=exec \"$RL_EXECROOT/" + target_cc.strip + "\" \"$@\"")
    if rust_info != None:
        args.add("--wrapper", 'kbuild-rustc=exec "$RL_EXECROOT/' + rust_info.rustc.path + '" "$@"')
        bg_body = ('export LIBCLANG_PATH="$RL_EXECROOT/' + rust_info.libclang.dirname + '"\n' if rust_info.libclang != None else '') + 'exec "$RL_EXECROOT/' + rust_info.bindgen.path + '" "$@"'
        args.add("--wrapper", "kbuild-bindgen=" + bg_body)

    # Wire bison/flex env (BISON_PKGDATADIR, M4) as absolute paths via $RL_EXECROOT in recipe_file
    # (already added below in script_lines before cmds!)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    # Collect inputs (expanding KernelArchiveInfo transitive_objs for thin archives!)
    input_sets = [depset([recipe_file])]
    archive_trans_sets = []
    if ctx.file.srctree_anchor:
        input_sets.append(depset([ctx.file.srctree_anchor]))
    for dep in ctx.attr.deps:
        if KernelArchiveInfo in dep:
            ai = dep[KernelArchiveInfo]
            ds = depset([ai.archive], transitive = [ai.transitive_objs])
            input_sets.append(ds)
            archive_trans_sets.append(ds)
        else:
            df = dep[DefaultInfo].files
            input_sets.append(df)
            archive_trans_sets.append(df)

    tools = depset(
        transitive = [
            host_tools.all_files,
            make_info.all_files,
            m4_tc.all_files,
            flex_tc.all_files,
            bison_tc.all_files,
            depset([py_tc.interpreter], transitive = [py_tc.files]),
            target_cc.all_files,
            exec_cc.all_files,
            host_lib_files,
        ] + ([rust_info.all_files] if (rust_info != None and any([("{{RUSTC}}" in c or "{{BINDGEN}}" in c) for c in ctx.attr.cmds])) else []) + [t[DefaultInfo].files for t in ctx.attr.extra_tools],
    )

    run_kwargs = dict(
        executable = recipe_runner,
        tools = [tools, bison_tc.bison_tool, flex_tc.flex_tool, m4_tc.m4_tool],
        inputs = depset(transitive = input_sets),
        outputs = out_files,
        arguments = [args],
        mnemonic = ctx.attr.mnemonic,
        progress_message = "{} {}".format(ctx.attr.mnemonic, first_rel),
        use_default_shell_env = False,
    )
    if use_linux_host:
        run_kwargs["exec_group"] = "linux_host"

    ctx.actions.run(**run_kwargs)

    primary = out_files[0]
    providers = [
        DefaultInfo(files = depset([primary] if ctx.attr.primary_only else out_files)),
        OutputGroupInfo(**out_groups),
    ]
    if primary.extension == "a":
        providers.append(KernelArchiveInfo(
            archive = primary,
            transitive_objs = depset(direct = [primary], transitive = archive_trans_sets),
        ))
    return providers

kernel_gen_action = rule(
    implementation = _kernel_gen_action_impl,
    attrs = {
        "out_rels": attr.string_list(mandatory = True),
        "obj_prefix": attr.string(default = "obj"),
        "cmds": attr.string_list(mandatory = True),
        "env": attr.string_dict(default = {}),
        "deps": attr.label_list(allow_files = True, default = []),
        "extra_tools": attr.label_list(allow_files = True, default = []),
        "srctree_anchor": attr.label(allow_single_file = True),
        "extra_mkdirs": attr.string_list(default = []),
        "linux_host": attr.bool(default = False),
        "link_host_elf_libs": attr.bool(default = False),
        "primary_only": attr.bool(default = True),
        "mnemonic": attr.string(default = "KernelGen"),
        "_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = "exec",
        ),
        "_linux_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
        "_exec_cc": attr.label(
            default = Label("//linux/toolchains:exec_cc"),
            providers = [ExecCcInfo],
            cfg = "exec",
        ),
        "_linux_exec_cc": attr.label(
            default = Label("//linux/toolchains:exec_cc"),
            providers = [ExecCcInfo],
            cfg = config.exec("linux_host"),
        ),
        "_exec_py": attr.label(
            default = Label("//linux/toolchains:exec_py"),
            providers = [ExecPyInfo],
            cfg = "exec",
        ),
        "_linux_exec_py": attr.label(
            default = Label("//linux/toolchains:exec_py"),
            providers = [ExecPyInfo],
            cfg = config.exec("linux_host"),
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        "//linux/toolchains:host_tools_toolchain_type",
        "//linux/toolchains:make_toolchain_type",
        "@rules_m4//m4:toolchain_type",
        "@rules_flex//flex:toolchain_type",
        "@rules_bison//bison:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
        config_common.toolchain_type("//linux/toolchains:rust_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
)
