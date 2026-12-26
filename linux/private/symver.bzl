"""Zero-shell per-object CONFIG_MODVERSIONS CRC (.cmd #SYMVER) rule for genksyms & 6.18 gendwarfksyms."""

load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_target_cc_wrapper_body",
    "resolve_target_cc",
)
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

def _kernel_symver_impl(ctx):
    mode = ctx.attr.mode
    use_linux_host = (mode == "gendwarfksyms")
    if use_linux_host:
        host_tools = ctx.exec_groups["linux_host"].toolchains["//linux/toolchains:host_tools_toolchain_type"].host_tools
        recipe_runner = ctx.executable._linux_recipe_runner
    else:
        host_tools = ctx.toolchains["//linux/toolchains:host_tools_toolchain_type"].host_tools
        recipe_runner = ctx.executable._recipe_runner

    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    obj_prefix = ctx.attr.obj_prefix.rstrip("/")
    obj_rel = ctx.attr.obj_rel
    if "/" in obj_rel:
        dpart, bpart = obj_rel.rsplit("/", 1)
        cmd_rel = dpart + "/." + bpart + ".cmd"
    else:
        cmd_rel = "." + obj_rel + ".cmd"

    out_cmd = ctx.actions.declare_file(obj_prefix + "/" + cmd_rel)
    suffix = "/" + cmd_rel
    objtree_root = out_cmd.path[:-len(suffix)]
    srctree_root = ctx.file.srctree_anchor.dirname if ctx.file.srctree_anchor else objtree_root
    rel_srctree = relative_path(objtree_root, srctree_root)
    rel_tool = relative_path(objtree_root, ctx.file.symver_tool.path)

    recipe_lines = [
        "set -euo pipefail",
        'printf \'savedcmd_%s := true\\n\' "' + obj_rel + '" > "' + cmd_rel + '"',
    ]

    if ctx.attr.custom_cmd:
        ccmd = (
            ctx.attr.custom_cmd
            .replace("{{SRCTREE}}", rel_srctree)
            .replace("{{OBJTREE}}", ".")
            .replace("{{CC}}", "kbuild-cc")
            .replace("{{NM}}", "kbuild-nm")
        )
        # Upstream Kbuild recipes use `set -e` (not pipefail) so `nm | grep -q` never hits SIGPIPE.
        recipe_lines.extend([
            "set +o pipefail",
            ccmd,
            "set -o pipefail",
        ])
    elif mode == "gendwarfksyms":
        recipe_lines.extend([
            'kbuild-nm "' + obj_rel + '" 2>/dev/null > ._nm.tmp || true',
            "if grep -q ' __export_symbol_' ._nm.tmp; then",
            "  sed -n 's/.* __export_symbol_\\(.*\\)/\\1/p' ._nm.tmp | \"" + rel_tool + '" "' + obj_rel + '" >> "' + cmd_rel + '"',
            "fi",
        ])
    else:
        src_file = ctx.file.src
        rel_src = relative_path(objtree_root, src_file.path)
        exp_flags = [fl.replace("{{SRCTREE}}", rel_srctree).replace("{{OBJTREE}}", ".") for fl in ctx.attr.copts]
        q_flags = " ".join(["'" + fl.replace("'", "'\"'\"'") + "'" for fl in exp_flags])
        recipe_lines.extend([
            'kbuild-nm "' + obj_rel + '" 2>/dev/null > ._nm.tmp || true',
            "if grep -q ' __export_symbol_' ._nm.tmp; then",
            '  kbuild-cc -E -D__GENKSYMS__ ' + q_flags + ' "' + rel_src + '" | "' + rel_tool + '" -r /dev/null >> "' + cmd_rel + '"',
            "fi",
        ])

    recipe_file = ctx.actions.declare_file(ctx.label.name + "_symver.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(recipe_lines) + "\n")

    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    args.add("--chdir", objtree_root)
    add_host_tool_shims(args, host_tools)
    args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
    if target_cc.nm:
        args.add("--wrapper", 'kbuild-nm=exec "$RL_EXECROOT/' + target_cc.nm + '" "$@"')
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    direct_in = [ctx.file.obj, recipe_file]
    if ctx.file.srctree_anchor:
        direct_in.append(ctx.file.srctree_anchor)
    if ctx.file.src and (mode != "gendwarfksyms" or ctx.attr.custom_cmd):
        direct_in.append(ctx.file.src)
    trans_in = []
    if mode != "gendwarfksyms" or ctx.attr.custom_cmd:
        trans_in = [t[DefaultInfo].files for t in ctx.attr.hdrs] + [t[DefaultInfo].files for t in ctx.attr.gen_deps]

    run_kwargs = dict(
        executable = recipe_runner,
        tools = depset(direct = [ctx.file.symver_tool], transitive = [host_tools.all_files, target_cc.all_files]),
        inputs = depset(direct = direct_in, transitive = trans_in),
        outputs = [out_cmd],
        arguments = [args],
        mnemonic = "KernelSymver",
        progress_message = "SYMVER {} ({})".format(obj_rel, mode),
        use_default_shell_env = False,
    )
    if use_linux_host:
        run_kwargs["exec_group"] = "linux_host"

    ctx.actions.run(**run_kwargs)
    return [DefaultInfo(files = depset([out_cmd]))]

kernel_symver = rule(
    implementation = _kernel_symver_impl,
    attrs = {
        "obj": attr.label(allow_single_file = True, mandatory = True),
        "obj_rel": attr.string(mandatory = True),
        "obj_prefix": attr.string(default = "obj"),
        "mode": attr.string(mandatory = True, values = ["genksyms", "gendwarfksyms"]),
        "symver_tool": attr.label(allow_single_file = True, mandatory = True),
        "src": attr.label(allow_single_file = True),
        "srctree_anchor": attr.label(allow_single_file = True),
        "copts": attr.string_list(default = []),
        "hdrs": attr.label_list(allow_files = True, default = []),
        "gen_deps": attr.label_list(allow_files = True, default = []),
        "custom_cmd": attr.string(default = ""),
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
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        "//linux/toolchains:host_tools_toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
)
