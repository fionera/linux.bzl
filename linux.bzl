"""Top-level public entry point for rules_linux."""

load(
    "//linux:defs.bzl",
    _kernel_archive = "kernel_archive",
    _kernel_cc_object = "kernel_cc_object",
    _kernel_gen_action = "kernel_gen_action",
    _kernel_kconfig = "kernel_kconfig",
    _kernel_objtool = "kernel_objtool",
    _kernel_sdk = "kernel_sdk",
    _kernel_symver = "kernel_symver",
    _linux_cc_module = "linux_cc_module",
    _linux_initramfs = "linux_initramfs",
    _linux_kbuild_module = "linux_kbuild_module",
    _linux_kernel_sync = "linux_kernel_sync",
    _linux_modules_install = "linux_modules_install",
    _linux_sign_module = "linux_sign_module",
    _linux_source_repository = "linux_source_repository",
    _linux_uapi_headers = "linux_uapi_headers",
)
load(
    "//linux:providers.bzl",
    _KernelArchiveInfo = "KernelArchiveInfo",
    _KernelConfigInfo = "KernelConfigInfo",
    _KernelModuleInfo = "KernelModuleInfo",
    _KernelSdkInfo = "KernelSdkInfo",
    _LinuxKernelInfo = "LinuxKernelInfo",
    _LinuxModulesTreeInfo = "LinuxModulesTreeInfo",
    _LinuxUapiHeadersInfo = "LinuxUapiHeadersInfo",
)

linux_source_repository = _linux_source_repository
linux_kernel_sync = _linux_kernel_sync
linux_cc_module = _linux_cc_module
linux_kbuild_module = _linux_kbuild_module
linux_uapi_headers = _linux_uapi_headers
linux_modules_install = _linux_modules_install
linux_initramfs = _linux_initramfs
linux_sign_module = _linux_sign_module
kernel_kconfig = _kernel_kconfig
kernel_cc_object = _kernel_cc_object
kernel_objtool = _kernel_objtool
kernel_symver = _kernel_symver
kernel_archive = _kernel_archive
kernel_gen_action = _kernel_gen_action
kernel_sdk = _kernel_sdk

LinuxKernelInfo = _LinuxKernelInfo
KernelSdkInfo = _KernelSdkInfo
KernelModuleInfo = _KernelModuleInfo
KernelConfigInfo = _KernelConfigInfo
KernelArchiveInfo = _KernelArchiveInfo
LinuxModulesTreeInfo = _LinuxModulesTreeInfo
LinuxUapiHeadersInfo = _LinuxUapiHeadersInfo
