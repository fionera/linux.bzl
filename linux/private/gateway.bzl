"""Single-transition platform gateway rule allowing zero-CLI-flag multi-arch / multi-compiler kernel builds."""

load("//linux:providers.bzl", "KernelCompileCommandsInfo", "KernelSdkInfo", "LinuxKernelInfo")

def _kernel_gateway_transition_impl(_settings, attr):
    return {
        "//command_line_option:platforms": [str(attr.platform)],
        "//config:variant": attr.variant,
    }

_kernel_gateway_transition = transition(
    implementation = _kernel_gateway_transition_impl,
    inputs = [],
    outputs = [
        "//command_line_option:platforms",
        "//config:variant",
    ],
)

def _linux_kernel_gateway_impl(ctx):
    # Outgoing Starlark transitions return a 1-element list on ctx.attr.kernel
    k_tgt = ctx.attr.kernel[0]
    kinfo = k_tgt[LinuxKernelInfo]
    sdk = k_tgt[KernelSdkInfo]
    providers = [
        DefaultInfo(files = k_tgt[DefaultInfo].files),
        kinfo,
        sdk,
        OutputGroupInfo(
            vmlinux = depset([kinfo.vmlinux]),
            image = depset([kinfo.image]),
            config = depset([kinfo.config]),
            system_map = depset([kinfo.system_map]),
            modules = kinfo.modules,
            dtbs = kinfo.dtbs,
        ),
    ]
    if KernelCompileCommandsInfo in k_tgt:
        providers.append(k_tgt[KernelCompileCommandsInfo])
    return providers

linux_kernel_gateway = rule(
    implementation = _linux_kernel_gateway_impl,
    attrs = {
        "kernel": attr.label(
            providers = [LinuxKernelInfo, KernelSdkInfo],
            cfg = _kernel_gateway_transition,
            mandatory = True,
        ),
        "platform": attr.label(
            mandatory = True,
            doc = "Target Bazel platform (e.g. //platforms:linux_arm64_clang or //platforms:linux_x86_64_gcc).",
        ),
        "variant": attr.string(
            default = "base",
            doc = "Kernel variant passed to //config:variant (e.g. 'base', 'debug').",
        ),
    },
    doc = "Applies a single outgoing platform & variant transition at the public kernel boundary so consumers can build multi-arch/multi-compiler kernels with zero --config/--platforms CLI flags.",
)
