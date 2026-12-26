load("@rules_cc//cc/common:cc_info.bzl", "CcInfo")

"""Modular Bazel toolchain rules and providers for rules_linux."""

LinuxMakeToolchainInfo = provider(
    doc = "Source-built instrumented GNU Make toolchain.",
    fields = {
        "make": "File: GNU Make executable (supports GNUMAKE_GRAPH_LOG).",
        "all_files": "depset[File]: all files required to invoke make.",
    },
)

LinuxHostToolsToolchainInfo = provider(
    doc = "Hermetic POSIX/GNU host tools (bash, coreutils, toybox, bc, gawk, sed, patch, pkgconf, compressors).",
    fields = {
        "bash": "File: GNU Bash executable.",
        "bc": "File: GNU bc executable.",
        "gawk": "File: GNU awk executable.",
        "sed": "File: GNU sed executable.",
        "patch": "File: GNU patch executable.",
        "pkgconf": "File: pkg-config compatible executable.",
        "coreutils": "File: GNU coreutils multicall executable.",
        "toybox": "File: toybox multicall executable (grep, diff, cmp, find, xargs, tar, sh).",
        "gzip": "File: gzip executable.",
        "pigz": "File: pigz executable.",
        "bzip2": "File: bzip2 executable.",
        "xz": "File: xz executable.",
        "zstd": "File: zstd executable.",
        "cpio": "File: cpio executable.",
        "openssl": "File: openssl CLI executable.",
        "all_files": "depset[File]: all host tool binaries and runfiles.",
    },
)

LinuxElfBtfToolchainInfo = provider(
    doc = "Linux-only ELF/DWARF/BTF/kmod host tools and static libs (exec_group = linux_host).",
    fields = {
        "libelf_cc": "CcInfo: static libelf + headers (elfutils).",
        "libdw_cc": "CcInfo: static libdw + headers (elfutils).",
        "zlib_cc": "CcInfo: static libz + headers.",
        "libcrypto_cc": "CcInfo: static libcrypto + headers (openssl).",
        "pahole": "File: pahole BTF generator executable.",
        "depmod": "File: kmod depmod executable.",
        "all_files": "depset[File]: all executables and libraries.",
    },
)

LinuxBinutilsOverrideInfo = provider(
    doc = "Optional override for raw target binutils (ld, ar, nm, objcopy, objdump, readelf, strip).",
    fields = {
        "ld": "File or None",
        "ar": "File or None",
        "nm": "File or None",
        "objcopy": "File or None",
        "objdump": "File or None",
        "readelf": "File or None",
        "strip": "File or None",
        "all_files": "depset[File]",
    },
)

def _linux_make_toolchain_impl(ctx):
    f = ctx.executable.make
    info = LinuxMakeToolchainInfo(
        make = f,
        all_files = depset([f], transitive = [ctx.attr.make[DefaultInfo].default_runfiles.files]),
    )
    return [platform_common.ToolchainInfo(make_info = info)]

linux_make_toolchain = rule(
    implementation = _linux_make_toolchain_impl,
    attrs = {
        "make": attr.label(executable = True, cfg = "exec", mandatory = True),
    },
)

def _linux_host_tools_toolchain_impl(ctx):
    tools = [
        ctx.attr.bash,
        ctx.attr.bc,
        ctx.attr.gawk,
        ctx.attr.sed,
        ctx.attr.patch,
        ctx.attr.pkgconf,
        ctx.attr.coreutils,
        ctx.attr.toybox,
        ctx.attr.gzip,
        ctx.attr.pigz,
        ctx.attr.bzip2,
        ctx.attr.xz,
        ctx.attr.zstd,
        ctx.attr.cpio,
        ctx.attr.openssl,
    ]
    all_files = depset(
        direct = [t[DefaultInfo].files_to_run.executable for t in tools],
        transitive = [t[DefaultInfo].default_runfiles.files for t in tools],
    )
    info = LinuxHostToolsToolchainInfo(
        bash = ctx.executable.bash,
        bc = ctx.executable.bc,
        gawk = ctx.executable.gawk,
        sed = ctx.executable.sed,
        patch = ctx.executable.patch,
        pkgconf = ctx.executable.pkgconf,
        coreutils = ctx.executable.coreutils,
        toybox = ctx.executable.toybox,
        gzip = ctx.executable.gzip,
        pigz = ctx.executable.pigz,
        bzip2 = ctx.executable.bzip2,
        xz = ctx.executable.xz,
        zstd = ctx.executable.zstd,
        cpio = ctx.executable.cpio,
        openssl = ctx.executable.openssl,
        all_files = all_files,
    )
    return [platform_common.ToolchainInfo(host_tools = info)]

linux_host_tools_toolchain = rule(
    implementation = _linux_host_tools_toolchain_impl,
    attrs = {
        "bash": attr.label(executable = True, cfg = "exec", mandatory = True),
        "bc": attr.label(executable = True, cfg = "exec", mandatory = True),
        "gawk": attr.label(executable = True, cfg = "exec", mandatory = True),
        "sed": attr.label(executable = True, cfg = "exec", mandatory = True),
        "patch": attr.label(executable = True, cfg = "exec", mandatory = True),
        "pkgconf": attr.label(executable = True, cfg = "exec", mandatory = True),
        "coreutils": attr.label(executable = True, cfg = "exec", mandatory = True),
        "toybox": attr.label(executable = True, cfg = "exec", mandatory = True),
        "gzip": attr.label(executable = True, cfg = "exec", mandatory = True),
        "pigz": attr.label(executable = True, cfg = "exec", mandatory = True),
        "bzip2": attr.label(executable = True, cfg = "exec", mandatory = True),
        "xz": attr.label(executable = True, cfg = "exec", mandatory = True),
        "zstd": attr.label(executable = True, cfg = "exec", mandatory = True),
        "cpio": attr.label(executable = True, cfg = "exec", mandatory = True),
        "openssl": attr.label(executable = True, cfg = "exec", mandatory = True),
    },
)

def _linux_elf_btf_toolchain_impl(ctx):
    all_files = depset(
        direct = [ctx.executable.pahole, ctx.executable.depmod],
        transitive = [
            ctx.attr.pahole[DefaultInfo].default_runfiles.files,
            ctx.attr.depmod[DefaultInfo].default_runfiles.files,
            ctx.attr.libelf[DefaultInfo].files,
            ctx.attr.libdw[DefaultInfo].files,
            ctx.attr.zlib[DefaultInfo].files,
            ctx.attr.libcrypto[DefaultInfo].files,
        ],
    )
    info = LinuxElfBtfToolchainInfo(
        libelf_cc = ctx.attr.libelf[CcInfo],
        libdw_cc = ctx.attr.libdw[CcInfo],
        zlib_cc = ctx.attr.zlib[CcInfo],
        libcrypto_cc = ctx.attr.libcrypto[CcInfo],
        pahole = ctx.executable.pahole,
        depmod = ctx.executable.depmod,
        all_files = all_files,
    )
    return [platform_common.ToolchainInfo(elf_btf = info)]

linux_elf_btf_toolchain = rule(
    implementation = _linux_elf_btf_toolchain_impl,
    attrs = {
        "libelf": attr.label(providers = [CcInfo], cfg = "exec", mandatory = True),
        "libdw": attr.label(providers = [CcInfo], cfg = "exec", mandatory = True),
        "zlib": attr.label(providers = [CcInfo], cfg = "exec", mandatory = True),
        "libcrypto": attr.label(providers = [CcInfo], cfg = "exec", mandatory = True),
        "pahole": attr.label(executable = True, cfg = "exec", mandatory = True),
        "depmod": attr.label(executable = True, cfg = "exec", mandatory = True),
    },
)

def _linux_binutils_override_impl(ctx):
    files = [
        f
        for f in [
            ctx.file.ld,
            ctx.file.ar,
            ctx.file.nm,
            ctx.file.objcopy,
            ctx.file.objdump,
            ctx.file.readelf,
            ctx.file.strip,
        ]
        if f != None
    ]
    info = LinuxBinutilsOverrideInfo(
        ld = ctx.file.ld,
        ar = ctx.file.ar,
        nm = ctx.file.nm,
        objcopy = ctx.file.objcopy,
        objdump = ctx.file.objdump,
        readelf = ctx.file.readelf,
        strip = ctx.file.strip,
        all_files = depset(files),
    )
    return [platform_common.ToolchainInfo(binutils = info)]

linux_binutils_override = rule(
    implementation = _linux_binutils_override_impl,
    attrs = {
        "ld": attr.label(allow_single_file = True, cfg = "exec"),
        "ar": attr.label(allow_single_file = True, cfg = "exec"),
        "nm": attr.label(allow_single_file = True, cfg = "exec"),
        "objcopy": attr.label(allow_single_file = True, cfg = "exec"),
        "objdump": attr.label(allow_single_file = True, cfg = "exec"),
        "readelf": attr.label(allow_single_file = True, cfg = "exec"),
        "strip": attr.label(allow_single_file = True, cfg = "exec"),
    },
)
