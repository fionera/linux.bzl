"""Public kernel facade rule exporting LinuxKernelInfo and KernelSdkInfo."""

load("//linux:providers.bzl", "KernelConfigInfo", "KernelSdkInfo", "LinuxKernelInfo")

def _kernel_sdk_impl(ctx):
    cfg = ctx.attr.kconfig[KernelConfigInfo]
    vmlinux = ctx.file.vmlinux
    image = ctx.file.image if ctx.file.image else vmlinux

    objtree_root = cfg.auto_conf.path[:-len("/include/config/auto.conf")]
    srctree_root = ctx.file.srctree_anchor.dirname

    k_info = LinuxKernelInfo(
        arch = ctx.attr.arch,
        srcarch = ctx.attr.srcarch,
        version = ctx.attr.kernel_version,
        image = image,
        vmlinux = vmlinux,
        config = cfg.config,
        auto_conf = cfg.auto_conf,
        system_map = ctx.file.system_map,
        kernel_release = ctx.file.kernel_release,
        modules = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.modules]),
        module_symvers = ctx.file.module_symvers,
        modules_order = ctx.file.modules_order,
        modules_builtin = ctx.file.modules_builtin,
        modules_builtin_modinfo = ctx.file.modules_builtin_modinfo,
        dtbs = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.dtbs]),
    )

    sdk_info = KernelSdkInfo(
        kernel_label = ctx.label,
        arch = ctx.attr.arch,
        srcarch = ctx.attr.srcarch,
        kernel_release = ctx.file.kernel_release,
        vmlinux = vmlinux,
        auto_conf = cfg.auto_conf,
        autoconf_h = cfg.autoconf_h,
        source_headers = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.source_headers]),
        generated_headers = depset(
            direct = [cfg.autoconf_h, cfg.auto_conf],
            transitive = [t[DefaultInfo].files for t in ctx.attr.generated_headers],
        ),
        srctree_root = srctree_root,
        objtree_root = objtree_root,
        case_rename_map = dict(ctx.attr.case_rename_map),
        module_symvers = ctx.file.module_symvers,
        module_lds = ctx.file.module_lds,
        module_common_o = ctx.file.module_common_o,
        module_c_flags = list(ctx.attr.module_c_flags),
        module_a_flags = list(ctx.attr.module_a_flags),
        module_ld_flags = list(ctx.attr.module_ld_flags),
        module_objtool_flags = list(ctx.attr.module_objtool_flags) if ctx.attr.module_objtool_flags else None,
        modpost = ctx.file.modpost,
        objtool = ctx.file.objtool,
        resolve_btfids = ctx.file.resolve_btfids,
        sign_file = ctx.file.sign_file,
        rust_sdk = None,
        kdir_files = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.generated_headers]),
    )

    return [
        DefaultInfo(files = depset([image])),
        k_info,
        sdk_info,
    ]

kernel_sdk = rule(
    implementation = _kernel_sdk_impl,
    attrs = {
        "arch": attr.string(mandatory = True),
        "srcarch": attr.string(mandatory = True),
        "kernel_version": attr.string(mandatory = True),
        "kconfig": attr.label(providers = [KernelConfigInfo], mandatory = True),
        "srctree_anchor": attr.label(allow_single_file = True, mandatory = True),
        "vmlinux": attr.label(allow_single_file = True, mandatory = True),
        "image": attr.label(allow_single_file = True),
        "system_map": attr.label(allow_single_file = True, mandatory = True),
        "kernel_release": attr.label(allow_single_file = True, mandatory = True),
        "modules": attr.label_list(allow_files = True, default = []),
        "module_symvers": attr.label(allow_single_file = True, mandatory = True),
        "modules_order": attr.label(allow_single_file = True),
        "modules_builtin": attr.label(allow_single_file = True),
        "modules_builtin_modinfo": attr.label(allow_single_file = True),
        "dtbs": attr.label_list(allow_files = True, default = []),
        "source_headers": attr.label_list(allow_files = True, default = []),
        "generated_headers": attr.label_list(allow_files = True, default = []),
        "case_rename_map": attr.string_dict(default = {}),
        "module_lds": attr.label(allow_single_file = True, mandatory = True),
        "module_common_o": attr.label(allow_single_file = True),
        "module_c_flags": attr.string_list(default = []),
        "module_a_flags": attr.string_list(default = []),
        "module_ld_flags": attr.string_list(default = []),
        "module_objtool_flags": attr.string_list(default = []),
        "modpost": attr.label(allow_single_file = True, mandatory = True),
        "objtool": attr.label(allow_single_file = True),
        "resolve_btfids": attr.label(allow_single_file = True),
        "sign_file": attr.label(allow_single_file = True),
    },
)
