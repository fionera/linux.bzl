"""Public and internal Bazel providers for rules_linux."""

LinuxKernelInfo = provider(
    doc = "Metadata and primary outputs of a built Linux kernel.",
    fields = {
        "arch": "Target architecture string (e.g. 'x86_64', 'arm64', 'arm', 'riscv').",
        "srcarch": "Linux Kbuild SRCARCH (e.g. 'x86', 'arm64', 'arm', 'riscv').",
        "version": "Upstream Linux version string (e.g. '6.12.123').",
        "image": "File: architecture-native boot image (bzImage, Image, Image.gz, zImage, ...).",
        "vmlinux": "File: linked ELF vmlinux binary.",
        "config": "File: resolved .config.",
        "auto_conf": "File: include/config/auto.conf.",
        "system_map": "File: System.map.",
        "kernel_release": "File: include/config/kernel.release.",
        "modules": "depset[File]: configured in-tree loadable .ko modules.",
        "module_symvers": "File: Module.symvers for vmlinux and in-tree modules.",
        "modules_order": "File: modules.order.",
        "modules_builtin": "File: modules.builtin.",
        "modules_builtin_modinfo": "File: modules.builtin.modinfo (or None).",
        "modules_builtin_ranges": "File: modules.builtin.ranges (or None, Linux 6.12+).",
        "dtbs": "depset[File]: compiled Device Tree Blobs (empty on x86_64).",
    },
)

KernelConfigInfo = provider(
    doc = "Outputs of native Kconfig resolution (scripts/kconfig/conf).",
    fields = {
        "config": "File: resolved .config.",
        "auto_conf": "File: include/config/auto.conf.",
        "autoconf_h": "File: include/generated/autoconf.h.",
        "rustc_cfg": "File or None: include/generated/rustc_cfg.",
        "config_sha256": "str: expected canonical SHA-256 of auto.conf.",
    },
)

KernelArchiveInfo = provider(
    doc = "Thin archive (ar cDPrST) plus all transitive member .o files for sandbox visibility.",
    fields = {
        "archive": "File: thin archive (.a).",
        "transitive_objs": "depset[File]: all transitive .o files referenced by the thin archive.",
    },
)

KernelSdkInfo = provider(
    doc = "Everything required to build zero-sync out-of-tree C/Rust/Kbuild modules, eBPF CO-RE, and IDE integration.",
    fields = {
        "kernel_label": "Label: owning kernel target label (rejects cross-kernel module deps).",
        "arch": "str: target architecture.",
        "srcarch": "str: Linux Kbuild SRCARCH.",
        "kernel_release": "File: include/config/kernel.release.",
        "vmlinux": "File: linked ELF vmlinux (for module BTF and bpftool vmlinux.h).",
        "auto_conf": "File: include/config/auto.conf.",
        "autoconf_h": "File: include/generated/autoconf.h.",
        "source_headers": "depset[File]: kernel source header files.",
        "generated_headers": "depset[File]: kernel generated header files.",
        "dtb_headers": "depset[File]: kernel dt-bindings and dts headers for out-of-tree DTB/DTBO rules.",
        "srctree_root": "str: execpath prefix of the kernel source repository root.",
        "objtree_root": "str: execpath prefix of the kernel objtree root.",
        "case_rename_map": "dict[str, str]: APFS renamed_rel -> canonical_rel map.",
        "module_symvers": "File: kernel Module.symvers.",
        "module_lds": "File: scripts/module.lds.",
        "module_common_o": "File or None: scripts/module-common.o.",
        "module_c_flags": "list[str]: tokenized Kbuild C flags for external modules.",
        "module_a_flags": "list[str]: tokenized Kbuild assembly flags for external modules.",
        "module_ld_flags": "list[str]: tokenized Kbuild LD flags for external modules.",
        "module_objtool_flags": "list[str] or None: objtool flags for module objects.",
        "modpost": "File: built hostprog scripts/mod/modpost.",
        "objtool": "File or None: built hostprog tools/objtool/objtool.",
        "resolve_btfids": "File or None: built hostprog tools/bpf/resolve_btfids/resolve_btfids.",
        "bpftool": "File or None: built hostprog bpftool (btf dump / gen skeleton).",
        "sign_file": "File or None: built hostprog scripts/sign-file.",
        "genksyms": "File or None: built hostprog scripts/genksyms/genksyms.",
        "gendwarfksyms": "File or None: built hostprog scripts/gendwarfksyms/gendwarfksyms (6.18+).",
        "modversions_mode": "str: '', 'genksyms', or 'gendwarfksyms'.",
        "modpost_flags": "list[str]: exact Kbuild modpost flags (e.g. -M, -m, -b, -x).",
        "module_btf_enabled": "bool: True when CONFIG_DEBUG_INFO_BTF_MODULES=y.",
        "module_btf_flags": "list[str]: pahole --btf_features flags for external modules.",
        "source_files": "depset[File]: full kernel source files for legacy linux_kbuild_module KDIR.",
        "rust_sdk": "struct or None: Rust-for-Linux SDK artifacts (target_json, rmetas, proc_macros, flags).",
        "kdir_files": "depset[File]: minimal KDIR closure for legacy M=... drivers.",
    },
)

KernelHeadersInfo = provider(
    doc = "Standalone DDK header library exported by linux_cc_headers (consumed by linux_cc_module / linux_cc_library).",
    fields = {
        "hdrs": "depset[File]: transitive header files.",
        "textual_hdrs": "depset[File]: transitive textual headers.",
        "includes": "depset[str]: execroot-relative include directories.",
        "local_defines": "depset[str]: transitive preprocessor defines.",
    },
)

KernelLibraryInfo = provider(
    doc = "Reusable compiled kernel object library exported by linux_cc_library (links directly into linux_cc_module).",
    fields = {
        "kernel_label": "Label: owning kernel target label.",
        "objs": "depset[File]: compiled relocatable .o files.",
        "srcs": "depset[File]: source files for modpost srcversion hashing.",
        "symver_cmds": "depset[File]: .o.cmd files (CRCs and srcversion source lists) for modpost.",
        "hdrs": "depset[File]: transitive public header files.",
        "includes": "depset[str]: transitive include directories.",
        "local_defines": "depset[str]: transitive preprocessor defines.",
    },
)

KernelCompileCommandsInfo = provider(
    doc = "Zero-rebuild compile_commands.json fragment manifests for clangd IDE integration.",
    fields = {
        "fragments": "depset[File]: JSON fragment files containing compile_commands entries.",
    },
)

KernelModuleInfo = provider(
    doc = "Outputs and symbol/header metadata of an out-of-tree kernel module.",
    fields = {
        "kernel_label": "Label: owning kernel target label (rejects cross-kernel deps).",
        "modname": "str: kernel module name (without .ko).",
        "ko": "File: built loadable .ko module.",
        "symvers": "File: Module.symvers exported by this module.",
        "transitive_symvers": "depset[File]: Module.symvers of this module and its module deps.",
        "hdrs": "depset[File]: public headers exported by this module.",
        "includes": "depset[str]: include directories exported by this module.",
    },
)

LinuxModulesTreeInfo = provider(
    doc = "Hermetic /lib/modules/<release>/ TreeArtifact produced by linux_modules_install.",
    fields = {
        "tree": "File: TreeArtifact root containing lib/modules/<release>/...",
        "kernel_release": "File: include/config/kernel.release.",
        "compress": "str: module compression mode ('none', 'gzip', 'xz', 'zstd').",
    },
)

LinuxUapiHeadersInfo = provider(
    doc = "Sanitized Linux UAPI headers (usr/include) produced by linux_uapi_headers (also exports CcInfo).",
    fields = {
        "include_dir": "File: TreeArtifact usr/include directory.",
        "arch": "str: target Kbuild ARCH.",
        "srcarch": "str: target Kbuild SRCARCH.",
    },
)
