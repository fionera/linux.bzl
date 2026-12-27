"""Bridges BCR @rules_qemu//qemu:exec_toolchain_type into rules_linux's zero-shell linux_boot_test."""

load("@rules_linux//:linux.bzl", "LinuxKernelInfo")

_QEMU_TC = "@rules_qemu//qemu:exec_toolchain_type"

def _qemu_target_flag_impl(_ctx):
    return []

qemu_target_flag = rule(
    implementation = _qemu_target_flag_impl,
    build_setting = config.string(flag = True),
)

def _qemu_target_transition_impl(_settings, attr):
    return {"//:qemu_system_target": attr.system_target}

_qemu_target_transition = transition(
    implementation = _qemu_target_transition_impl,
    inputs = [],
    outputs = ["//:qemu_system_target"],
)

def _reset_qemu_target_transition_impl(_settings, _attr):
    return {"//:qemu_system_target": "x86_64"}

_reset_qemu_target_transition = transition(
    implementation = _reset_qemu_target_transition_impl,
    inputs = [],
    outputs = ["//:qemu_system_target"],
)

def _rules_qemu_boot_test_impl(ctx):
    kinfo = ctx.attr.kernel[0][LinuxKernelInfo]
    qtc = ctx.toolchains[_QEMU_TC]

    cmdline = ctx.attr.kernel_cmdline if ctx.attr.kernel_cmdline else (
        "console=ttyAMA0 panic=-1 rdinit=/init" if kinfo.arch in ("arm64", "aarch64", "arm") else "console=ttyS0 panic=-1 rdinit=/init"
    )
    manifest_lines = [
        "QEMU=" + qtc.qemu_system.short_path,
        "BIOS_DIR_ANCHOR=" + qtc.system_data_anchor.short_path,
        "KERNEL=" + kinfo.image.short_path,
        "ARCH=" + kinfo.arch,
        "MEMORY=" + str(ctx.attr.memory_mb) + "M",
        "TIMEOUT=" + str(ctx.attr.timeout_seconds),
        "APPEND=" + cmdline,
        "FAIL_ON_OOPS=1",
    ]
    rf_files = [qtc.qemu_system, qtc.system_data_anchor, kinfo.image]
    initramfs_file = ctx.files.initramfs[0] if ctx.files.initramfs else None
    if initramfs_file != None:
        manifest_lines.append("INITRAMFS=" + initramfs_file.short_path)
        rf_files.append(initramfs_file)
    for pat in ctx.attr.expect_patterns:
        manifest_lines.append("EXPECT=" + pat)

    exe = ctx.actions.declare_file(ctx.label.name)
    ctx.actions.symlink(output = exe, target_file = ctx.executable._boot_runner, is_executable = True)
    manifest = ctx.actions.declare_file(ctx.label.name + ".manifest")
    ctx.actions.write(output = manifest, content = "\n".join(manifest_lines) + "\n")
    rf_files.append(manifest)

    rf = ctx.runfiles(files = rf_files, transitive_files = qtc.system_data_files)
    return [DefaultInfo(executable = exe, files = depset([exe, manifest]), runfiles = rf)]

rules_qemu_boot_test = rule(
    implementation = _rules_qemu_boot_test_impl,
    test = True,
    cfg = _qemu_target_transition,
    attrs = {
        "kernel": attr.label(providers = [LinuxKernelInfo], cfg = _reset_qemu_target_transition, mandatory = True),
        "initramfs": attr.label(allow_single_file = True, cfg = _reset_qemu_target_transition),
        "system_target": attr.string(default = "x86_64"),
        "expect_patterns": attr.string_list(default = ["RULES_LINUX_QEMU_INSMOD_OK"]),
        "kernel_cmdline": attr.string(default = ""),
        "memory_mb": attr.int(default = 256),
        "timeout_seconds": attr.int(default = 60),
        "_boot_runner": attr.label(
            default = Label("@rules_linux//linux/tools:qemu_boot_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
    toolchains = [_QEMU_TC],
)

def _musl_transition_impl(_settings, attr):
    return {"//command_line_option:platforms": [str(attr.platform)]}

_musl_transition = transition(
    implementation = _musl_transition_impl,
    inputs = [],
    outputs = ["//command_line_option:platforms"],
)

def _musl_binary_impl(ctx):
    f = ctx.attr.bin[0][DefaultInfo].files_to_run.executable
    return [DefaultInfo(files = depset([f]))]

musl_binary = rule(
    implementation = _musl_binary_impl,
    attrs = {
        "bin": attr.label(executable = True, cfg = _musl_transition, mandatory = True),
        "platform": attr.label(mandatory = True),
    },
)

def _zero_shell_build_test_impl(ctx):
    all_files = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.targets])
    exe = ctx.actions.declare_file(ctx.label.name)
    ctx.actions.symlink(output = exe, target_file = ctx.executable._pass_bin, is_executable = True)
    return [DefaultInfo(
        executable = exe,
        files = depset([exe], transitive = [all_files]),
        runfiles = ctx.runfiles(files = [exe], transitive_files = all_files),
    )]

zero_shell_build_test = rule(
    implementation = _zero_shell_build_test_impl,
    test = True,
    attrs = {
        "targets": attr.label_list(allow_files = True, mandatory = True),
        "_pass_bin": attr.label(
            default = Label("//:true_test_bin"),
            executable = True,
            cfg = "exec",
        ),
    },
    doc = "Zero-shell replacement for bazel_skylib build_test (avoids genrule /bin/bash dependency under --shell_executable=/none).",
)
