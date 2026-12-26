"""Test shim augmenting a real KernelSdkInfo with rust_sdk for live Rust-for-Linux rule execution."""

load("//linux:providers.bzl", "KernelSdkInfo")

def _rust_sdk_shim_impl(ctx):
    base = ctx.attr.kernel[KernelSdkInfo]
    rustc_cfg = ctx.actions.declare_file(ctx.label.name + "_rustc_cfg")
    ctx.actions.write(output = rustc_cfg, content = "--cfg=CONFIG_64BIT\n--cfg=CONFIG_RUST\n")

    pm = ctx.actions.declare_file(ctx.label.name + "/libmacros.so")
    ctx.actions.write(output = pm, content = "MOCK_PROC_MACRO\n")

    sdk = KernelSdkInfo(
        kernel_label = base.kernel_label,
        arch = base.arch,
        srcarch = base.srcarch,
        kernel_release = base.kernel_release,
        vmlinux = base.vmlinux,
        auto_conf = base.auto_conf,
        autoconf_h = base.autoconf_h,
        source_headers = base.source_headers,
        generated_headers = base.generated_headers,
        srctree_root = base.srctree_root,
        objtree_root = base.objtree_root,
        case_rename_map = base.case_rename_map,
        module_symvers = base.module_symvers,
        module_lds = base.module_lds,
        module_common_o = base.module_common_o,
        module_c_flags = base.module_c_flags,
        module_a_flags = base.module_a_flags,
        module_ld_flags = base.module_ld_flags,
        module_objtool_flags = None,
        modpost = base.modpost,
        objtool = None,
        resolve_btfids = base.resolve_btfids,
        sign_file = base.sign_file,
        genksyms = base.genksyms,
        gendwarfksyms = base.gendwarfksyms,
        modversions_mode = base.modversions_mode,
        modpost_flags = base.modpost_flags,
        module_btf_enabled = base.module_btf_enabled,
        module_btf_flags = base.module_btf_flags,
        source_files = base.source_files,
        rust_sdk = struct(
            target_json = None,
            rustc_cfg = rustc_cfg,
            rmetas = depset(ctx.files.rmetas),
            proc_macros = depset([pm]),
            generated_rs = depset([]),
            rust_module_flags = ["--edition=2021", "-Copt-level=2"],
        ),
        kdir_files = base.kdir_files,
    )
    return [DefaultInfo(files = depset([rustc_cfg, pm])), sdk]

rust_sdk_shim = rule(
    implementation = _rust_sdk_shim_impl,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo], mandatory = True),
        "rmetas": attr.label_list(allow_files = True, default = []),
    },
)
