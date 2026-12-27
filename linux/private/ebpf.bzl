"""Zero-shell eBPF CO-RE rules built 100% from source: linux_vmlinux_h, linux_bpf_object, linux_bpf_skeleton."""

load("@rules_cc//cc/common:cc_common.bzl", "cc_common")
load("@rules_cc//cc/common:cc_info.bzl", "CcInfo")
load("//linux:providers.bzl", "KernelSdkInfo", "LinuxKernelInfo")
load("//linux/private:reproducibility.bzl", "REPRODUCIBLE_ENV", "relative_path")
load("//linux/toolchains:cc_adapter.bzl", "resolve_target_cc")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

_BPF_ARCH_DEFINE = {
    "x86_64": "x86",
    "x86": "x86",
    "arm64": "arm64",
    "aarch64": "arm64",
    "arm": "arm",
    "riscv": "riscv",
    "riscv64": "riscv",
}

def _linux_vmlinux_h_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    bpftool = ctx.executable.bpftool if ctx.executable.bpftool != None else sdk.bpftool
    if bpftool == None:
        fail("linux_vmlinux_h '{}': kernel '{}' has no bpftool and bpftool attr was not set".format(
            ctx.label,
            ctx.attr.kernel.label,
        ))

    out_h = ctx.actions.declare_file(ctx.label.name + "/vmlinux.h")
    args = ctx.actions.args()
    args.add("--stdout", out_h.path)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)
    args.add("--")
    args.add(bpftool.path)
    args.add_all(["btf", "dump", "file", sdk.vmlinux.path, "format", "c"])

    ctx.actions.run(
        executable = ctx.executable._linux_exec_runner,
        tools = [bpftool],
        inputs = [sdk.vmlinux],
        outputs = [out_h],
        arguments = [args],
        exec_group = "linux_host",
        mnemonic = "KernelVmlinuxH",
        progress_message = "Generating vmlinux.h via source-built bpftool",
        use_default_shell_env = False,
    )

    cc_info = CcInfo(
        compilation_context = cc_common.create_compilation_context(
            headers = depset([out_h]),
            includes = depset([out_h.dirname]),
        ),
    )
    return [
        DefaultInfo(files = depset([out_h])),
        cc_info,
    ]

linux_vmlinux_h = rule(
    implementation = _linux_vmlinux_h_impl,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo, LinuxKernelInfo], mandatory = True),
        "bpftool": attr.label(executable = True, cfg = config.exec("linux_host")),
        "_linux_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
    },
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    doc = "Generates CO-RE vmlinux.h from a BTF-enabled kernel's vmlinux via source-built bpftool (exports CcInfo).",
)

def _linux_bpf_object_impl(ctx):
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)
    if not target_cc.is_clang:
        fail("linux_bpf_object '{}' requires an LLVM/Clang target toolchain (clang --target=bpf)".format(ctx.label))

    src = ctx.file.src
    out_o = ctx.actions.declare_file(ctx.label.name + ".bpf.o")
    depfile = ctx.actions.declare_file(ctx.label.name + ".bpf.o.d")
    unused_file = ctx.actions.declare_file(ctx.label.name + ".bpf.o.unused")

    hdr_sets = [depset(ctx.files.hdrs)]
    inc_dirs = []
    sys_inc_dirs = []
    for d in ctx.attr.includes:
        full = (ctx.label.package + "/" + d) if ctx.label.package else d
        inc_dirs.append(relative_path(".", full))
    if ctx.label.package:
        inc_dirs.append(ctx.label.package)
    for dep in ctx.attr.deps:
        cc_ctx = dep[CcInfo].compilation_context
        hdr_sets.append(cc_ctx.headers)
        for d in cc_ctx.includes.to_list() + cc_ctx.quote_includes.to_list():
            if d and d not in inc_dirs:
                inc_dirs.append(d)
        for d in cc_ctx.system_includes.to_list():
            if d and d not in sys_inc_dirs:
                sys_inc_dirs.append(d)

    all_hdrs = depset(transitive = hdr_sets)
    bpf_arch = _BPF_ARCH_DEFINE.get(ctx.attr.arch, ctx.attr.arch)

    cand_args = ctx.actions.args()
    cand_args.use_param_file("--candidates-file=%s", use_always = True)
    cand_args.set_param_file_format("multiline")
    cand_args.add_all(all_hdrs)

    args = ctx.actions.args()
    args.add("--cc", target_cc.cc)
    args.add("--out", out_o)
    args.add("--depfile", depfile)
    args.add("--unused-out", unused_file)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    cc_args = ctx.actions.args()
    cc_args.add("--")
    cc_args.add_all(target_cc.cc_prefix_flags)
    cc_args.add("-target", "bpf")
    cc_args.add_all(["-O2", "-g", "-fno-stack-protector"])
    cc_args.add("-D__TARGET_ARCH_" + bpf_arch)
    for d in inc_dirs:
        cc_args.add("-I" + d)
    for d in sys_inc_dirs:
        cc_args.add("-isystem", d)
    cc_args.add_all(ctx.attr.copts)
    cc_args.add(depfile, format = "-Wp,-MMD,%s")
    cc_args.add("-c", src)
    cc_args.add("-o", out_o)

    ctx.actions.run(
        executable = ctx.executable._cc_runner,
        tools = target_cc.all_files,
        inputs = depset(direct = [src], transitive = [all_hdrs]),
        outputs = [out_o, depfile, unused_file],
        unused_inputs_list = unused_file,
        arguments = [args, cand_args, cc_args],
        mnemonic = "KernelBpfCompile",
        progress_message = "BPF " + src.short_path,
        use_default_shell_env = False,
    )

    return [DefaultInfo(files = depset([out_o]))]

linux_bpf_object = rule(
    implementation = _linux_bpf_object_impl,
    attrs = {
        "src": attr.label(allow_single_file = [".c"], mandatory = True),
        "hdrs": attr.label_list(allow_files = True, default = []),
        "includes": attr.string_list(default = []),
        "deps": attr.label_list(providers = [CcInfo], default = []),
        "arch": attr.string(default = "x86_64"),
        "copts": attr.string_list(default = []),
        "_cc_runner": attr.label(
            default = Label("//linux/tools:kbuild_cc_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    fragments = ["cpp"],
    doc = "Compiles a CO-RE eBPF C source file into a .bpf.o ELF object using clang -target bpf with unused_inputs_list.",
)

def _linux_bpf_skeleton_impl(ctx):
    bpftool = ctx.executable.bpftool
    if bpftool == None and ctx.attr.kernel != None:
        bpftool = ctx.attr.kernel[KernelSdkInfo].bpftool
    if bpftool == None:
        fail("linux_bpf_skeleton '{}': provide bpftool or kernel with bpftool".format(ctx.label))

    skel_name = ctx.attr.skeleton_name if ctx.attr.skeleton_name else ctx.label.name
    out_h = ctx.actions.declare_file(ctx.label.name + "/" + skel_name + ".skel.h")

    args = ctx.actions.args()
    args.add("--stdout", out_h.path)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)
    args.add("--")
    args.add(bpftool.path)
    args.add_all(["gen", "skeleton", ctx.file.bpf_obj.path, "name", skel_name])

    ctx.actions.run(
        executable = ctx.executable._linux_exec_runner,
        tools = [bpftool],
        inputs = [ctx.file.bpf_obj],
        outputs = [out_h],
        arguments = [args],
        exec_group = "linux_host",
        mnemonic = "KernelBpfSkeleton",
        progress_message = "Generating BPF skeleton " + out_h.basename,
        use_default_shell_env = False,
    )

    cc_info = CcInfo(
        compilation_context = cc_common.create_compilation_context(
            headers = depset([out_h]),
            includes = depset([out_h.dirname]),
        ),
    )
    return [
        DefaultInfo(files = depset([out_h])),
        cc_info,
    ]

linux_bpf_skeleton = rule(
    implementation = _linux_bpf_skeleton_impl,
    attrs = {
        "bpf_obj": attr.label(allow_single_file = [".o"], mandatory = True),
        "kernel": attr.label(providers = [KernelSdkInfo]),
        "bpftool": attr.label(executable = True, cfg = config.exec("linux_host")),
        "skeleton_name": attr.string(default = ""),
        "_linux_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
    },
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    doc = "Generates a libbpf C skeleton header (<name>.skel.h) via source-built bpftool (exports CcInfo).",
)
