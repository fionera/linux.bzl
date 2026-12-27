"""Zero-shell QEMU boot, insmod & KUnit (KTAP -> JUnit XML) test rules (pure-C99 qemu_boot_runner)."""

load("//linux:providers.bzl", "LinuxKernelInfo")

def _default_cmdline(arch, kunit = False):
    base = "console=ttyAMA0 panic=-1 rdinit=/init" if arch in ("arm64", "aarch64", "arm") else "console=ttyS0 panic=-1 rdinit=/init"
    return (base + " kunit.enable=1") if kunit else base

def _build_boot_test(ctx, kunit_mode):
    kinfo = ctx.attr.kernel[LinuxKernelInfo]
    qemu_tc = ctx.toolchains["//linux/toolchains:qemu_toolchain_type"]

    qemu_exe = ctx.executable.qemu
    bios_anchor = ctx.file.bios_data_anchor
    extra_qemu_files = [t[DefaultInfo].files for t in ctx.attr.qemu_data]
    extra_args = list(ctx.attr.extra_qemu_args)
    if qemu_exe == None:
        if qemu_tc == None:
            fail("linux_{} '{}': register a //linux/toolchains:qemu_toolchain_type toolchain or set qemu = <executable>".format(
                "kunit_test" if kunit_mode else "boot_test",
                ctx.label,
            ))
        qinfo = qemu_tc.qemu_info
        qemu_exe = qinfo.qemu_system
        if bios_anchor == None and hasattr(qinfo, "data_anchor"):
            bios_anchor = qinfo.data_anchor
        extra_qemu_files.append(qinfo.all_files)
        extra_args = list(qinfo.extra_args) + extra_args
    else:
        extra_qemu_files.append(ctx.attr.qemu[DefaultInfo].default_runfiles.files)

    cmdline = ctx.attr.kernel_cmdline if ctx.attr.kernel_cmdline else _default_cmdline(kinfo.arch, kunit = kunit_mode)

    manifest_lines = [
        "QEMU=" + qemu_exe.short_path,
        "KERNEL=" + kinfo.image.short_path,
        "ARCH=" + kinfo.arch,
        "MEMORY=" + str(ctx.attr.memory_mb) + "M",
        "TIMEOUT=" + str(ctx.attr.timeout_seconds),
        "APPEND=" + cmdline,
    ]
    if kunit_mode:
        manifest_lines.append("KTAP=1")
    if kunit_mode or ctx.attr.fail_on_oops:
        manifest_lines.append("FAIL_ON_OOPS=1")

    rf_direct = [qemu_exe, kinfo.image]
    if bios_anchor != None:
        manifest_lines.append("BIOS_DIR_ANCHOR=" + bios_anchor.short_path)
        rf_direct.append(bios_anchor)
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

def _linux_boot_test_impl(ctx):
    return _build_boot_test(ctx, kunit_mode = False)

def _linux_kunit_test_impl(ctx):
    return _build_boot_test(ctx, kunit_mode = True)

_COMMON_BOOT_ATTRS = {
    "kernel": attr.label(providers = [LinuxKernelInfo], mandatory = True),
    "initramfs": attr.label(allow_single_file = True),
    "dtb": attr.label(allow_single_file = True),
    "qemu": attr.label(executable = True, cfg = "exec"),
    "bios_data_anchor": attr.label(allow_single_file = True, cfg = "exec"),
    "qemu_data": attr.label_list(allow_files = True, cfg = "exec", default = []),
    "kernel_cmdline": attr.string(default = ""),
    "memory_mb": attr.int(default = 256),
    "timeout_seconds": attr.int(default = 60),
    "fail_on_oops": attr.bool(default = True),
    "extra_qemu_args": attr.string_list(default = []),
    "_boot_runner": attr.label(
        default = Label("//linux/tools:qemu_boot_runner"),
        executable = True,
        cfg = "exec",
    ),
}

linux_boot_test = rule(
    implementation = _linux_boot_test_impl,
    test = True,
    attrs = dict(_COMMON_BOOT_ATTRS, expect_patterns = attr.string_list(default = ["Linux version"])),
    toolchains = [
        config_common.toolchain_type("//linux/toolchains:qemu_toolchain_type", mandatory = False),
    ],
    doc = "Zero-shell QEMU boot & insmod verification test rule using pure-C99 qemu_boot_runner.",
)

linux_kunit_test = rule(
    implementation = _linux_kunit_test_impl,
    test = True,
    attrs = dict(_COMMON_BOOT_ATTRS, expect_patterns = attr.string_list(default = [])),
    toolchains = [
        config_common.toolchain_type("//linux/toolchains:qemu_toolchain_type", mandatory = False),
    ],
    doc = "Zero-shell QEMU KUnit test rule parsing KTAP v1/v2 serial output into Bazel JUnit XML ($XML_OUTPUT_FILE) with kernel Oops/KASAN failure detection.",
)
