load("//linux/toolchains:cc_adapter.bzl", "resolve_exec_host_cc")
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
        "lz4": "File: lz4 executable.",
        "zstd": "File: zstd executable.",
        "cpio": "File: cpio executable.",
        "openssl": "File: openssl CLI executable.",
        "perl": "File: source-built miniperl executable.",
        "perl_root": "str: execroot-relative root of @rules_linux_perl stdlib.",
        "perl_root_rf": "str: runfiles-relative root of @rules_linux_perl stdlib.",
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
        ctx.attr.lz4,
        ctx.attr.zstd,
        ctx.attr.cpio,
        ctx.attr.openssl,
        ctx.attr.perl,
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
        lz4 = ctx.executable.lz4,
        zstd = ctx.executable.zstd,
        cpio = ctx.executable.cpio,
        openssl = ctx.executable.openssl,
        perl = ctx.executable.perl,
        perl_root = ctx.file.perl_anchor.dirname.rsplit("/", 1)[0],
        perl_root_rf = ctx.file.perl_anchor.short_path.rsplit("/", 2)[0],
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
        "lz4": attr.label(executable = True, cfg = "exec", mandatory = True),
        "zstd": attr.label(executable = True, cfg = "exec", mandatory = True),
        "cpio": attr.label(executable = True, cfg = "exec", mandatory = True),
        "openssl": attr.label(executable = True, cfg = "exec", mandatory = True),
        "perl": attr.label(executable = True, cfg = "exec", mandatory = True),
        "perl_anchor": attr.label(allow_single_file = True, cfg = "exec", mandatory = True),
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

def _kmod_compression_transition_impl(_settings, _attr):
    return {
        "@kmod//:zlib": True,
        "@kmod//:xz": True,
        "@kmod//:zstd": True,
    }

_kmod_compression_transition = transition(
    implementation = _kmod_compression_transition_impl,
    inputs = [],
    outputs = [
        "@kmod//:zlib",
        "@kmod//:xz",
        "@kmod//:zstd",
    ],
)

def _kmod_depmod_wrapper_impl(ctx):
    # Preserve basename "depmod" so kmod's multicall argv[0] dispatch works!
    out = ctx.actions.declare_file(ctx.label.name + "/depmod")
    ctx.actions.symlink(output = out, target_file = ctx.executable.depmod, is_executable = True)
    rf = ctx.runfiles(
        files = [ctx.executable.depmod],
        transitive_files = ctx.attr.depmod[DefaultInfo].default_runfiles.files,
    )
    return [DefaultInfo(executable = out, files = depset([out]), runfiles = rf)]

kmod_depmod_wrapper = rule(
    implementation = _kmod_depmod_wrapper_impl,
    cfg = _kmod_compression_transition,
    executable = True,
    attrs = {
        "depmod": attr.label(
            default = Label("@kmod//:depmod"),
            executable = True,
            cfg = "target",
        ),
    },
)

ExecCcInfo = provider(
    doc = "Resolved HOSTCC/HOSTCXX flags for the execution host (depend on //linux/toolchains:exec_cc with cfg='exec').",
    fields = {
        "cc": "struct: output of resolve_exec_host_cc for this rule's target platform (= caller's exec platform).",
    },
)

def _linux_exec_cc_impl(ctx):
    return [ExecCcInfo(cc = resolve_exec_host_cc(ctx))]

linux_exec_cc = rule(
    implementation = _linux_exec_cc_impl,
    toolchains = ["@rules_cc//cc:toolchain_type"],
    fragments = ["cpp"],
)

ExecPyInfo = provider(
    doc = "Resolved exec-host Python 3 runtime (depend on //linux/toolchains:exec_py with cfg='exec').",
    fields = {
        "interpreter": "File: exec-host python3 executable.",
        "files": "depset[File]: exec-host python3 runtime files.",
    },
)

def _linux_exec_py_impl(ctx):
    py_tc = ctx.toolchains["@rules_python//python:toolchain_type"].py3_runtime
    return [ExecPyInfo(interpreter = py_tc.interpreter, files = py_tc.files)]

linux_exec_py = rule(
    implementation = _linux_exec_py_impl,
    toolchains = ["@rules_python//python:toolchain_type"],
)

LinuxRustToolchainInfo = provider(
    doc = "Optional Rust-for-Linux toolchain (rustc, rust-src library, bindgen, libclang, proc_macro_ext).",
    fields = {
        "rustc": "File: rustc executable.",
        "bindgen": "File: bindgen CLI executable.",
        "libclang": "File or None: libclang shared library (.so/.dylib) for LIBCLANG_PATH.",
        "rust_lib_src": "str: execroot-relative path to rust-src library/ directory.",
        "rust_lib_src_rf": "str: runfiles-relative path to rust-src library/ directory.",
        "proc_macro_ext": "str: host proc-macro extension ('so' on Linux, 'dylib' on macOS).",
        "all_files": "depset[File]: all rustc, sysroot, rust-src, bindgen, and libclang files.",
    },
)

def _linux_rust_toolchain_impl(ctx):
    anchor = ctx.file.rust_lib_src_anchor
    # anchor is <rust_src_repo>/core/src/lib.rs -> strip /core/src/lib.rs for library root!
    suf = "/core/src/lib.rs"
    lib_src = anchor.path[:-len(suf)] if anchor.path.endswith(suf) else anchor.dirname
    lib_src_rf = anchor.short_path[:-len(suf)] if anchor.short_path.endswith(suf) else anchor.short_path
    direct = [ctx.executable.rustc, ctx.executable.bindgen, anchor]
    if ctx.file.libclang != None:
        direct.append(ctx.file.libclang)
    all_files = depset(
        direct = direct,
        transitive = [
            ctx.attr.rustc[DefaultInfo].default_runfiles.files,
            ctx.attr.bindgen[DefaultInfo].default_runfiles.files,
        ] + [t[DefaultInfo].files for t in ctx.attr.rust_lib_src_files] + [t[DefaultInfo].files for t in ctx.attr.extra_files],
    )
    info = LinuxRustToolchainInfo(
        rustc = ctx.executable.rustc,
        bindgen = ctx.executable.bindgen,
        libclang = ctx.file.libclang,
        rust_lib_src = lib_src,
        rust_lib_src_rf = lib_src_rf,
        proc_macro_ext = ctx.attr.proc_macro_ext,
        all_files = all_files,
    )
    return [platform_common.ToolchainInfo(rust_info = info)]

linux_rust_toolchain = rule(
    implementation = _linux_rust_toolchain_impl,
    attrs = {
        "rustc": attr.label(executable = True, cfg = "exec", mandatory = True),
        "bindgen": attr.label(executable = True, cfg = "exec", mandatory = True),
        "libclang": attr.label(allow_single_file = True, cfg = "exec"),
        "rust_lib_src_anchor": attr.label(allow_single_file = True, cfg = "exec", mandatory = True),
        "rust_lib_src_files": attr.label_list(allow_files = True, cfg = "exec", mandatory = True),
        "extra_files": attr.label_list(allow_files = True, cfg = "exec", default = []),
        "proc_macro_ext": attr.string(default = "so", values = ["so", "dylib"]),
    },
    doc = "Registers a Rust-for-Linux toolchain (rustc + rust-src + bindgen + libclang).",
)

LinuxQemuToolchainInfo = provider(
    doc = "Optional QEMU system emulator toolchain for zero-shell linux_boot_test.",
    fields = {
        "qemu_system": "File: qemu-system-<arch> executable.",
        "arch": "str: target architecture ('x86_64', 'arm64', 'arm', 'riscv64').",
        "data_anchor": "File or None: BIOS/firmware data anchor file for QEMU -L <dir>.",
        "extra_args": "list[str]: default extra QEMU flags.",
        "all_files": "depset[File]: QEMU binary, BIOS/firmware, and runfiles.",
    },
)

def _linux_qemu_toolchain_impl(ctx):
    all_files = depset(
        direct = [ctx.executable.qemu_system] + ([ctx.file.data_anchor] if ctx.file.data_anchor != None else []),
        transitive = [
            ctx.attr.qemu_system[DefaultInfo].default_runfiles.files,
        ] + [t[DefaultInfo].files for t in ctx.attr.data],
    )
    info = LinuxQemuToolchainInfo(
        qemu_system = ctx.executable.qemu_system,
        arch = ctx.attr.arch,
        data_anchor = ctx.file.data_anchor,
        extra_args = list(ctx.attr.extra_args),
        all_files = all_files,
    )
    return [platform_common.ToolchainInfo(qemu_info = info)]

linux_qemu_toolchain = rule(
    implementation = _linux_qemu_toolchain_impl,
    attrs = {
        "qemu_system": attr.label(executable = True, cfg = "exec", mandatory = True),
        "arch": attr.string(default = "x86_64"),
        "extra_args": attr.string_list(default = []),
        "data_anchor": attr.label(allow_single_file = True, cfg = "exec"),
        "data": attr.label_list(allow_files = True, cfg = "exec", default = []),
    },
    doc = "Registers a QEMU system emulator toolchain for zero-shell linux_boot_test.",
)
