"""Single-transition platform & variant gateway rule for zero-CLI-flag builds and shared cache_group proxies."""

load("//linux:providers.bzl", "KernelCompileCommandsInfo", "KernelSdkInfo", "LinuxKernelInfo")

def _kernel_gateway_transition_impl(settings, attr):
    plat = [str(attr.platform)] if attr.platform != None else settings["//command_line_option:platforms"]
    return {
        "//command_line_option:platforms": plat,
        "//config:variant": attr.variant,
    }

_kernel_gateway_transition = transition(
    implementation = _kernel_gateway_transition_impl,
    inputs = ["//command_line_option:platforms"],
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
    out_groups = {
        "vmlinux": depset([kinfo.vmlinux]),
        "image": depset([kinfo.image]),
        "config": depset([kinfo.config]),
        "system_map": depset([kinfo.system_map]),
        "kernel_release": depset([kinfo.kernel_release]),
        "modules": kinfo.modules,
        "dtbs": kinfo.dtbs,
    }
    if kinfo.module_symvers != None:
        out_groups["module_symvers"] = depset([kinfo.module_symvers])
    if kinfo.modules_order != None:
        out_groups["modules_order"] = depset([kinfo.modules_order])
    if kinfo.modules_builtin != None:
        out_groups["modules_builtin"] = depset([kinfo.modules_builtin])
    if kinfo.modules_builtin_modinfo != None:
        out_groups["modules_builtin_modinfo"] = depset([kinfo.modules_builtin_modinfo])
    if kinfo.modules_builtin_ranges != None:
        out_groups["modules_builtin_ranges"] = depset([kinfo.modules_builtin_ranges])

    providers = [
        DefaultInfo(files = k_tgt[DefaultInfo].files),
        kinfo,
        sdk,
        OutputGroupInfo(**out_groups),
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
            doc = "Optional target Bazel platform (e.g. //platforms:linux_arm64_clang). When omitted, inherits caller --platforms and transitions only //config:variant.",
        ),
        "variant": attr.string(
            default = "base",
            doc = "Kernel variant passed to //config:variant (e.g. 'base', 'debug').",
        ),
    },
    doc = "Applies a single outgoing platform & variant transition at the public kernel boundary so consumers can build multi-arch/multi-compiler kernels with zero --config/--platforms CLI flags and share cache_group action caches.",
)
