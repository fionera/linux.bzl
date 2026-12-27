"""Top-level public entry point for rules_linux."""

load(
    "//linux:defs.bzl",
    _KernelBackendInfo = "KernelBackendInfo",
    _kernel_archive = "kernel_archive",
    _kernel_cc_object = "kernel_cc_object",
    _kernel_gen_action = "kernel_gen_action",
    _kernel_kconfig = "kernel_kconfig",
    _kernel_kconfig_split = "kernel_kconfig_split",
    _kernel_objtool = "kernel_objtool",
    _kernel_rust_crate = "kernel_rust_crate",
    _kernel_sdk = "kernel_sdk",
    _kernel_symver = "kernel_symver",
    _linux_boot_test = "linux_boot_test",
    _linux_kunit_test = "linux_kunit_test",
    _linux_bpf_object = "linux_bpf_object",
    _linux_bpf_skeleton = "linux_bpf_skeleton",
    _linux_cc_headers = "linux_cc_headers",
    _linux_cc_library = "linux_cc_library",
    _linux_cc_module = "linux_cc_module",
    _linux_compile_commands = "linux_compile_commands",
    _linux_dynamic_kernel = "linux_dynamic_kernel",
    _linux_initramfs = "linux_initramfs",
    _linux_kbuild_module = "linux_kbuild_module",
    _linux_kernel_gateway = "linux_kernel_gateway",
    _linux_kernel_sync = "linux_kernel_sync",
    _linux_modules_install = "linux_modules_install",
    _linux_qemu_toolchain = "linux_qemu_toolchain",
    _linux_rust_module = "linux_rust_module",
    _linux_rust_project = "linux_rust_project",
    _linux_rust_src_repository = "linux_rust_src_repository",
    _linux_rust_toolchain = "linux_rust_toolchain",
    _linux_savedefconfig = "linux_savedefconfig",
    _linux_sign_module = "linux_sign_module",
    _linux_source_repository = "linux_source_repository",
    _linux_uapi_headers = "linux_uapi_headers",
    _linux_vmlinux_h = "linux_vmlinux_h",
    _supports_map_directory = "supports_map_directory",
)
load(
    "//linux:providers.bzl",
    _KernelArchiveInfo = "KernelArchiveInfo",
    _KernelCompileCommandsInfo = "KernelCompileCommandsInfo",
    _KernelConfigInfo = "KernelConfigInfo",
    _KernelHeadersInfo = "KernelHeadersInfo",
    _KernelLibraryInfo = "KernelLibraryInfo",
    _KernelModuleInfo = "KernelModuleInfo",
    _KernelSdkInfo = "KernelSdkInfo",
    _LinuxKernelInfo = "LinuxKernelInfo",
    _LinuxModulesTreeInfo = "LinuxModulesTreeInfo",
    _LinuxUapiHeadersInfo = "LinuxUapiHeadersInfo",
)
load("//linux/private:ext_rust_module.bzl", _KernelRustModuleInfo = "KernelRustModuleInfo")

linux_source_repository = _linux_source_repository
linux_rust_src_repository = _linux_rust_src_repository
linux_rust_toolchain = _linux_rust_toolchain
linux_qemu_toolchain = _linux_qemu_toolchain
linux_kernel_sync = _linux_kernel_sync
linux_kernel_gateway = _linux_kernel_gateway
linux_dynamic_kernel = _linux_dynamic_kernel
linux_boot_test = _linux_boot_test
linux_kunit_test = _linux_kunit_test
linux_cc_headers = _linux_cc_headers
linux_cc_library = _linux_cc_library
linux_cc_module = _linux_cc_module
linux_rust_module = _linux_rust_module
linux_kbuild_module = _linux_kbuild_module
linux_vmlinux_h = _linux_vmlinux_h
linux_bpf_object = _linux_bpf_object
linux_bpf_skeleton = _linux_bpf_skeleton
linux_compile_commands = _linux_compile_commands
linux_uapi_headers = _linux_uapi_headers
linux_modules_install = _linux_modules_install
linux_initramfs = _linux_initramfs
initramfs = _linux_initramfs
linux_sign_module = _linux_sign_module
linux_rust_project = _linux_rust_project
linux_savedefconfig = _linux_savedefconfig
kernel_kconfig = _kernel_kconfig
kernel_kconfig_split = _kernel_kconfig_split
kernel_cc_object = _kernel_cc_object
kernel_rust_crate = _kernel_rust_crate
kernel_objtool = _kernel_objtool
kernel_symver = _kernel_symver
kernel_archive = _kernel_archive
kernel_gen_action = _kernel_gen_action
kernel_sdk = _kernel_sdk
supports_map_directory = _supports_map_directory

LinuxKernelInfo = _LinuxKernelInfo
KernelSdkInfo = _KernelSdkInfo
KernelHeadersInfo = _KernelHeadersInfo
KernelLibraryInfo = _KernelLibraryInfo
KernelCompileCommandsInfo = _KernelCompileCommandsInfo
KernelModuleInfo = _KernelModuleInfo
KernelRustModuleInfo = _KernelRustModuleInfo
KernelConfigInfo = _KernelConfigInfo
KernelArchiveInfo = _KernelArchiveInfo
KernelBackendInfo = _KernelBackendInfo
LinuxModulesTreeInfo = _LinuxModulesTreeInfo
LinuxUapiHeadersInfo = _LinuxUapiHeadersInfo
