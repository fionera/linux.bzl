"""Public build rules and macros for rules_linux."""

load("//linux/exporter:sync_rule.bzl", _linux_kernel_sync = "linux_kernel_sync")
load("//linux/private:archive.bzl", _kernel_archive = "kernel_archive")
load("//linux/private:boot_test.bzl", _linux_boot_test = "linux_boot_test", _linux_kunit_test = "linux_kunit_test")
load("//linux/private:cc_object.bzl", _kernel_cc_object = "kernel_cc_object")
load("//linux/private:compile_commands.bzl", _linux_compile_commands = "linux_compile_commands")
load(
    "//linux/private:ddk.bzl",
    _linux_cc_headers = "linux_cc_headers",
    _linux_cc_library = "linux_cc_library",
)
load(
    "//linux/private:dynamic_backend.bzl",
    _KernelBackendInfo = "KernelBackendInfo",
    _linux_dynamic_kernel = "linux_dynamic_kernel",
    _supports_map_directory = "supports_map_directory",
)
load(
    "//linux/private:ebpf.bzl",
    _linux_bpf_object = "linux_bpf_object",
    _linux_bpf_skeleton = "linux_bpf_skeleton",
    _linux_vmlinux_h = "linux_vmlinux_h",
)
load("//linux/private:ext_cc_module.bzl", _linux_cc_module = "linux_cc_module")
load("//linux/private:ext_kbuild_module.bzl", _linux_kbuild_module = "linux_kbuild_module")
load("//linux/private:ext_rust_module.bzl", _linux_rust_module = "linux_rust_module")
load("//linux/private:gateway.bzl", _linux_kernel_gateway = "linux_kernel_gateway")
load("//linux/private:gen_action.bzl", _kernel_gen_action = "kernel_gen_action")
load(
    "//linux/private:interactive.bzl",
    _linux_rust_project = "linux_rust_project",
    _linux_savedefconfig = "linux_savedefconfig",
)
load("//linux/private:kconfig.bzl", _kernel_kconfig = "kernel_kconfig")
load("//linux/private:kconfig_split.bzl", _kernel_kconfig_split = "kernel_kconfig_split")
load("//linux/private:objtool.bzl", _kernel_objtool = "kernel_objtool")
load(
    "//linux/private:packaging.bzl",
    _linux_initramfs = "linux_initramfs",
    _linux_modules_install = "linux_modules_install",
    _linux_sign_module = "linux_sign_module",
    _linux_uapi_headers = "linux_uapi_headers",
)
load("//linux/private:rust_crate.bzl", _kernel_rust_crate = "kernel_rust_crate")
load("//linux/private:sdk.bzl", _kernel_sdk = "kernel_sdk")
load("//linux/private:symver.bzl", _kernel_symver = "kernel_symver")
load("//linux/repos:rust_src_repo.bzl", _linux_rust_src_repository = "linux_rust_src_repository")
load("//linux/repos:source_repo.bzl", _linux_source_repository = "linux_source_repository")
load(
    "//linux/toolchains:defs.bzl",
    _linux_qemu_toolchain = "linux_qemu_toolchain",
    _linux_rust_toolchain = "linux_rust_toolchain",
)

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
KernelBackendInfo = _KernelBackendInfo
