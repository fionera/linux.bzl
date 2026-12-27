"""Public kernel facade rule exporting LinuxKernelInfo and KernelSdkInfo."""

load("//linux:providers.bzl", "KernelCompileCommandsInfo", "KernelConfigInfo", "KernelSdkInfo", "LinuxKernelInfo")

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
        modules_builtin_ranges = ctx.file.modules_builtin_ranges,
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
        dtb_headers = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.dtb_headers]),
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
        bpftool = ctx.file.bpftool,
        sign_file = ctx.file.sign_file,
        genksyms = ctx.file.genksyms,
        gendwarfksyms = ctx.file.gendwarfksyms,
        modversions_mode = ctx.attr.modversions_mode,
        modpost_flags = list(ctx.attr.modpost_flags) if ctx.attr.modpost_flags else ["-M"],
        module_btf_enabled = ctx.attr.module_btf_enabled,
        module_btf_flags = list(ctx.attr.module_btf_flags),
        source_files = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.source_files]),
        rust_sdk = struct(
            target_json = ctx.file.rust_target_json,
            rustc_cfg = cfg.rustc_cfg,
            rmetas = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.rust_rmetas]),
            proc_macros = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.rust_proc_macros]),
            generated_rs = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.rust_generated_rs]),
            rust_module_flags = list(ctx.attr.rust_module_flags),
        ) if (ctx.attr.rust_rmetas or ctx.attr.rust_module_flags) else None,
        kdir_files = depset(
            direct = [cfg.config, cfg.auto_conf, cfg.autoconf_h, ctx.file.kernel_release, ctx.file.module_symvers, ctx.file.module_lds, ctx.file.modpost],
            transitive = [t[DefaultInfo].files for t in ctx.attr.generated_headers],
        ),
    )

    cc_frags = [ctx.file.compile_commands_manifest] if ctx.file.compile_commands_manifest != None else []
    return [
        DefaultInfo(files = depset([image])),
        k_info,
        sdk_info,
        KernelCompileCommandsInfo(fragments = depset(cc_frags)),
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
        "modules_builtin_ranges": attr.label(allow_single_file = True),
        "dtbs": attr.label_list(allow_files = True, default = []),
        "source_headers": attr.label_list(allow_files = True, default = []),
        "dtb_headers": attr.label_list(allow_files = True, default = []),
        "compile_commands_manifest": attr.label(allow_single_file = True),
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
        "bpftool": attr.label(allow_single_file = True),
        "sign_file": attr.label(allow_single_file = True),
        "genksyms": attr.label(allow_single_file = True),
        "gendwarfksyms": attr.label(allow_single_file = True),
        "modversions_mode": attr.string(default = ""),
        "modpost_flags": attr.string_list(default = ["-M"]),
        "module_btf_enabled": attr.bool(default = False),
        "module_btf_flags": attr.string_list(default = []),
        "source_files": attr.label_list(allow_files = True, default = []),
        "rust_target_json": attr.label(allow_single_file = True),
        "rust_rmetas": attr.label_list(allow_files = True, default = []),
        "rust_proc_macros": attr.label_list(allow_files = True, default = []),
        "rust_generated_rs": attr.label_list(allow_files = True, default = []),
        "rust_module_flags": attr.string_list(default = []),
    },
)
