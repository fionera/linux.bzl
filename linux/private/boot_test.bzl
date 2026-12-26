"""Zero-shell QEMU boot & insmod test rule (pure-C99 qemu_boot_runner, zero sh_test)."""

load("//linux:providers.bzl", "LinuxKernelInfo")

def _default_cmdline(arch):
    if arch in ("arm64", "aarch64", "arm"):
        return "console=ttyAMA0 panic=-1 rdinit=/init"
    return "console=ttyS0 panic=-1 rdinit=/init"

def _linux_boot_test_impl(ctx):
    kinfo = ctx.attr.kernel[LinuxKernelInfo]
    qemu_tc = ctx.toolchains["//linux/toolchains:qemu_toolchain_type"]

    qemu_exe = ctx.executable.qemu
    extra_qemu_files = []
    extra_args = list(ctx.attr.extra_qemu_args)
    if qemu_exe == None:
        if qemu_tc == None:
            fail("linux_boot_test '{}': register a //linux/toolchains:qemu_toolchain_type toolchain or set qemu = <executable>".format(ctx.label))
        qinfo = qemu_tc.qemu_info
        qemu_exe = qinfo.qemu_system
        extra_qemu_files.append(qinfo.all_files)
        extra_args = list(qinfo.extra_args) + extra_args
    else:
        extra_qemu_files.append(ctx.attr.qemu[DefaultInfo].default_runfiles.files)

    cmdline = ctx.attr.kernel_cmdline if ctx.attr.kernel_cmdline else _default_cmdline(kinfo.arch)

    manifest_lines = [
        "QEMU=" + qemu_exe.short_path,
        "KERNEL=" + kinfo.image.short_path,
        "ARCH=" + kinfo.arch,
        "MEMORY=" + str(ctx.attr.memory_mb) + "M",
        "TIMEOUT=" + str(ctx.attr.timeout_seconds),
        "APPEND=" + cmdline,
    ]
    rf_direct = [qemu_exe, kinfo.image]
    if ctx.file.initramfs != None:
        manifest_lines.append("INITRAMFS=" + ctx.file.initramfs.short_path)
        rf_direct.append(ctx.file.initramfs)
    if ctx.file.dtb != None:
        manifest_lines.append("DTB=" + ctx.file.dtb.short_path)
        rf_direct.append(ctx.file.dtb)
    for pat in ctx.attr.expect_patterns:
        manifest_lines.append("EXPECT=" + pat)
    for ea in extra_args:
        manifest_lines.append("EXTRA_ARG=" + ea)

    exe = ctx.actions.declare_file(ctx.label.name)
    ctx.actions.symlink(
        output = exe,
        target_file = ctx.executable._boot_runner,
        is_executable = True,
    )
    manifest = ctx.actions.declare_file(ctx.label.name + ".manifest")
    ctx.actions.write(output = manifest, content = "\n".join(manifest_lines) + "\n")
    rf_direct.append(manifest)

    rf = ctx.runfiles(
        files = rf_direct,
        transitive_files = depset(transitive = extra_qemu_files),
    )
    return [DefaultInfo(executable = exe, files = depset([exe, manifest]), runfiles = rf)]

linux_boot_test = rule(
    implementation = _linux_boot_test_impl,
    test = True,
    attrs = {
        "kernel": attr.label(providers = [LinuxKernelInfo], mandatory = True),
        "initramfs": attr.label(allow_single_file = True),
        "dtb": attr.label(allow_single_file = True),
        "qemu": attr.label(executable = True, cfg = "exec"),
        "expect_patterns": attr.string_list(default = ["Linux version"]),
        "kernel_cmdline": attr.string(default = ""),
        "memory_mb": attr.int(default = 256),
        "timeout_seconds": attr.int(default = 60),
        "extra_qemu_args": attr.string_list(default = []),
        "_boot_runner": attr.label(
            default = Label("//linux/tools:qemu_boot_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
    toolchains = [
        config_common.toolchain_type("//linux/toolchains:qemu_toolchain_type", mandatory = False),
    ],
    doc = "Zero-shell QEMU boot and insmod verification test rule using pure-C99 qemu_boot_runner.",
)
