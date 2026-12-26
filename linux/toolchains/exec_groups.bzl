"""Shared Bazel exec_groups for routing Linux-only host tools on macOS hosts."""

LINUX_HOST_TOOLCHAINS = [
    "@rules_cc//cc:toolchain_type",
    "//linux/toolchains:host_tools_toolchain_type",
    "//linux/toolchains:make_toolchain_type",
    "//linux/toolchains:elf_btf_toolchain_type",
    "@rules_m4//m4:toolchain_type",
    "@rules_flex//flex:toolchain_type",
    "@rules_bison//bison:toolchain_type",
    "@rules_python//python:toolchain_type",
    config_common.toolchain_type("//linux/toolchains:rust_toolchain_type", mandatory = False),
]

LINUX_HOST_EXEC_GROUPS = {
    "linux_host": exec_group(
        exec_compatible_with = ["@platforms//os:linux"],
        toolchains = LINUX_HOST_TOOLCHAINS,
    ),
}
