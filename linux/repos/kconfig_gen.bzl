"""Zero-shell Flex/Bison action rules using @rules_flex and @rules_bison toolchains."""

def _linux_bison_impl(ctx):
    tc = ctx.toolchains["@rules_bison//bison:toolchain_type"]
    bison_tool = tc.bison_toolchain.bison_tool
    m4_tc = ctx.toolchains["@rules_m4//m4:toolchain_type"]
    m4_tool = m4_tc.m4_toolchain.m4_tool
    env = dict(tc.bison_toolchain.bison_env)
    env["M4"] = m4_tool.executable.path
    args = ctx.actions.args()
    args.add_all(ctx.attr.options)
    args.add("--defines=" + ctx.outputs.header_out.path)
    args.add("-o", ctx.outputs.source_out.path)
    args.add(ctx.file.src.path)
    ctx.actions.run(
        executable = bison_tool,
        inputs = [ctx.file.src],
        tools = [bison_tool, m4_tool, tc.bison_toolchain.all_files, m4_tc.m4_toolchain.all_files],
        outputs = [ctx.outputs.source_out, ctx.outputs.header_out],
        arguments = [args],
        env = env,
        mnemonic = "LinuxBison",
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset([ctx.outputs.source_out, ctx.outputs.header_out]))]

linux_bison = rule(
    implementation = _linux_bison_impl,
    attrs = {
        "src": attr.label(allow_single_file = True, mandatory = True),
        "source_out": attr.output(mandatory = True),
        "header_out": attr.output(mandatory = True),
        "options": attr.string_list(default = ["-t", "-l"]),
    },
    toolchains = [
        "@rules_bison//bison:toolchain_type",
        "@rules_m4//m4:toolchain_type",
    ],
)

def _linux_flex_impl(ctx):
    tc = ctx.toolchains["@rules_flex//flex:toolchain_type"]
    flex_tool = tc.flex_toolchain.flex_tool
    m4_tc = ctx.toolchains["@rules_m4//m4:toolchain_type"]
    m4_tool = m4_tc.m4_toolchain.m4_tool
    env = dict(tc.flex_toolchain.flex_env)
    env["M4"] = m4_tool.executable.path
    args = ctx.actions.args()
    args.add_all(ctx.attr.options)
    args.add("-o", ctx.outputs.out.path)
    args.add(ctx.file.src.path)
    ctx.actions.run(
        executable = flex_tool,
        inputs = [ctx.file.src],
        tools = [flex_tool, m4_tool, tc.flex_toolchain.all_files, m4_tc.m4_toolchain.all_files],
        outputs = [ctx.outputs.out],
        arguments = [args],
        env = env,
        mnemonic = "LinuxFlex",
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset([ctx.outputs.out]))]

linux_flex = rule(
    implementation = _linux_flex_impl,
    attrs = {
        "src": attr.label(allow_single_file = True, mandatory = True),
        "out": attr.output(mandatory = True),
        "options": attr.string_list(default = ["-L"]),
    },
    toolchains = [
        "@rules_flex//flex:toolchain_type",
        "@rules_m4//m4:toolchain_type",
    ],
)
