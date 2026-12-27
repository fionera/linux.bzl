"""Zero-shell runnable linux_kernel_sync rule & platform-transitioned config spec helper."""

load("//linux/private:reproducibility.bzl", "extract_cc_info_libs_and_incs")
load(
    "//linux/toolchains:cc_adapter.bzl",
    "COREUTILS_APPLETS",
    "TOYBOX_APPLETS",
    "resolve_target_cc",
)
load("//linux/toolchains:defs.bzl", "ExecCcInfo", "ExecPyInfo")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

_KernelSyncConfigInfo = provider(
    doc = "Resolved target toolchain & config metadata for one entry in linux_kernel_sync.",
    fields = {
        "config_name": "str",
        "meta_dict": "dict",
        "runfiles": "depset[File]",
        "cc_files": "depset[File]",
    },
)

def _platform_transition_impl(_settings, attr):
    return {"//command_line_option:platforms": str(attr.target_platform)}

_platform_transition = transition(
    implementation = _platform_transition_impl,
    inputs = [],
    outputs = ["//command_line_option:platforms"],
)

def _rf_path(f):
    return f.short_path

def _linux_kernel_config_spec_impl(ctx):
    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    # Convert execroot paths in target_cc to runfiles short_paths via file lookup
    all_list = target_cc.all_files.to_list()
    path_to_rf = {f.path: f.short_path for f in all_list}

    def to_rf(p):
        if not p:
            return ""
        if p in path_to_rf:
            return path_to_rf[p]
        if p.startswith("external/"):
            return "../" + p[len("external/"):]
        if p.startswith("bazel-out/"):
            parts = p.split("/", 3)
            if len(parts) == 4:
                rest = parts[3]
                return ("../" + rest[len("external/"):]) if rest.startswith("external/") else rest
        return p

    def to_rf_flag(fl):
        if fl.startswith("-resource-dir=") and not fl[14:].startswith("/"):
            return "-resource-dir=" + to_rf(fl[14:])
        if fl.startswith("-B") and not fl[2:].startswith("/"):
            return "-B" + to_rf(fl[2:])
        return fl

    meta = {
        "arch": ctx.attr.arch,
        "srcarch": ctx.attr.srcarch,
        "kernel_version": ctx.attr.kernel_version,
        "compiler": target_cc.compiler_name,
        "variant": ctx.attr.variant,
        "base_config": ctx.attr.base_config,
        "targets": list(ctx.attr.targets),
        "fragment_labels": [str(l.label) for l in ctx.attr.fragments],
        "fragment_runfiles": [f.short_path for f in ctx.files.fragments],
        "srctree_anchor": ctx.file.srctree_anchor.short_path,
        "kconfig_conf": ctx.executable.kconfig_conf.short_path,
        "cc": to_rf(target_cc.cc),
        "cc_prefix_flags": [to_rf_flag(fl) for fl in target_cc.cc_prefix_flags],
        "ld": to_rf(target_cc.ld),
        "ar": to_rf(target_cc.ar),
        "nm": to_rf(target_cc.nm),
        "objcopy": to_rf(target_cc.objcopy),
        "objdump": to_rf(target_cc.objdump),
        "readelf": to_rf(target_cc.readelf),
        "strip": to_rf(target_cc.strip),
    }

    rf = depset(
        direct = [ctx.file.srctree_anchor, ctx.executable.kconfig_conf] + ctx.files.fragments,
        transitive = [ctx.attr.source[DefaultInfo].files],
    )
    return [_KernelSyncConfigInfo(config_name = ctx.attr.config_name, meta_dict = meta, runfiles = rf, cc_files = target_cc.all_files)]

_linux_kernel_config_spec = rule(
    implementation = _linux_kernel_config_spec_impl,
    cfg = _platform_transition,
    attrs = {
        "config_name": attr.string(mandatory = True),
        "target_platform": attr.label(mandatory = True),
        "arch": attr.string(default = "x86_64"),
        "srcarch": attr.string(default = "x86"),
        "kernel_version": attr.string(mandatory = True),
        "variant": attr.string(default = "base"),
        "base_config": attr.string(default = "allnoconfig"),
        "fragments": attr.label_list(allow_files = True, default = []),
        "targets": attr.string_list(default = ["vmlinux", "modules", "bzImage"]),
        "source": attr.label(allow_files = True, mandatory = True),
        "srctree_anchor": attr.label(allow_single_file = True, mandatory = True),
        "kconfig_conf": attr.label(executable = True, cfg = "exec", mandatory = True),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    fragments = ["cpp"],
)

def _linux_kernel_sync_impl(ctx):
    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    make_info = eg_tcs["//linux/toolchains:make_toolchain_type"].make_info
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf
    m4_tc = eg_tcs["@rules_m4//m4:toolchain_type"].m4_toolchain
    flex_tc = eg_tcs["@rules_flex//flex:toolchain_type"].flex_toolchain
    bison_tc = eg_tcs["@rules_bison//bison:toolchain_type"].bison_toolchain
    rust_tc = eg_tcs["//linux/toolchains:rust_toolchain_type"]
    rust_info = rust_tc.rust_info if rust_tc != None else None
    py_tc = ctx.attr._exec_py[ExecPyInfo]

    exec_cc = ctx.attr._linux_exec_cc[ExecCcInfo].cc
    exec_all = exec_cc.all_files.to_list()
    ep2rf = {f.path: f.short_path for f in exec_all}

    def _raw_to_rf(p):
        if p in ep2rf:
            return ep2rf[p]
        if p.startswith("external/"):
            return "../" + p[len("external/"):]
        if p.startswith("bazel-out/"):
            parts = p.split("/", 3)
            if len(parts) == 4:
                rest = parts[3]
                if rest.startswith("external/"):
                    return "../" + rest[len("external/"):]
                return rest
        return p

    def ep_to_rf(p):
        for pref in ("-resource-dir=", "--sysroot=", "-isystem", "-I", "-L", "-B"):
            if p.startswith(pref) and len(p) > len(pref) and not p[len(pref):].startswith("/"):
                return pref + _raw_to_rf(p[len(pref):])
        return _raw_to_rf(p)

    elf_i, elf_l, elf_f = extract_cc_info_libs_and_incs([elf_btf.libelf_cc])
    dw_i, dw_l, dw_f = extract_cc_info_libs_and_incs([elf_btf.libdw_cc])
    z_i, z_l, z_f = extract_cc_info_libs_and_incs([elf_btf.zlib_cc])
    cr_i, cr_l, cr_f = extract_cc_info_libs_and_incs([elf_btf.libcrypto_cc])

    bison_pkgdatadir = bison_tc.bison_env.get("BISON_PKGDATADIR", "")

    host_tools_dict = {
        "bash": host_tools.bash.short_path,
        "bc": host_tools.bc.short_path,
        "gawk": host_tools.gawk.short_path,
        "sed": host_tools.sed.short_path,
        "patch": host_tools.patch.short_path,
        "pkgconf": host_tools.pkgconf.short_path,
        "coreutils": host_tools.coreutils.short_path,
        "coreutils_applets": COREUTILS_APPLETS,
        "toybox": host_tools.toybox.short_path,
        "toybox_applets": TOYBOX_APPLETS,
        "gzip": host_tools.gzip.short_path,
        "pigz": host_tools.pigz.short_path,
        "bzip2": host_tools.bzip2.short_path,
        "xz": host_tools.xz.short_path,
        "lz4": host_tools.lz4.short_path,
        "zstd": host_tools.zstd.short_path,
        "cpio": host_tools.cpio.short_path,
        "openssl": host_tools.openssl.short_path,
        "perl": host_tools.perl.short_path,
        "perl_root": host_tools.perl_root_rf,
        "rustc": rust_info.rustc.short_path if rust_info != None else "",
        "bindgen": rust_info.bindgen.short_path if rust_info != None else "",
        "libclang": rust_info.libclang.short_path if (rust_info != None and rust_info.libclang != None) else "",
        "rust_lib_src": rust_info.rust_lib_src_rf if rust_info != None else "",
        "proc_macro_ext": rust_info.proc_macro_ext if rust_info != None else "so",
        "make": make_info.make.short_path,
        "m4": m4_tc.m4_tool.executable.short_path,
        "flex": flex_tc.flex_tool.executable.short_path,
        "bison": bison_tc.bison_tool.executable.short_path,
        "bison_pkgdatadir": ep_to_rf(bison_pkgdatadir),
        "pahole": elf_btf.pahole.short_path,
        "depmod": elf_btf.depmod.short_path,
        "exec_cc": ep_to_rf(exec_cc.cc),
        "exec_ar": ep_to_rf(exec_cc.ar),
        "exec_ld": ep_to_rf(exec_cc.ld),
        "exec_cflags": [ep_to_rf(x) for x in exec_cc.cflags],
        "exec_ldflags": [ep_to_rf(x) for x in exec_cc.ldflags],
        "libelf_incs": [ep_to_rf(d) for d in elf_i],
        "libelf_libs": [ep_to_rf(l) for l in elf_l],
        "libdw_incs": [ep_to_rf(d) for d in dw_i],
        "libdw_libs": [ep_to_rf(l) for l in dw_l],
        "zlib_incs": [ep_to_rf(d) for d in z_i],
        "zlib_libs": [ep_to_rf(l) for l in z_l],
        "crypto_incs": [ep_to_rf(d) for d in cr_i],
        "crypto_libs": [ep_to_rf(l) for l in cr_l],
        "stub_empty_c": ctx.file._stub_empty_c.short_path,
        "stub_empty_mod_c": ctx.file._stub_empty_mod_c.short_path,
        "stub_vmlinux_x86_64_s": ctx.file._stub_vmlinux_x86_64_s.short_path,
        "stub_vmlinux_arm64_s": ctx.file._stub_vmlinux_arm64_s.short_path,
        "stub_vmlinux_arm_s": ctx.file._stub_vmlinux_arm_s.short_path,
        "stub_vmlinux_riscv64_s": ctx.file._stub_vmlinux_riscv64_s.short_path,
    }

    # Prevent cross-arch target_cc runtimes (e.g. arm64 glibc/compiler-rt) from overwriting
    # exec host_cc runtimes at the same short_path in the shared runfiles tree!
    exec_short_paths = {f.short_path: True for f in exec_all}
    configs_dict = {}
    spec_rf_sets = []
    extra_target_cc_files = []
    seen_tcc = {}
    for sp in ctx.attr.config_specs:
        info = sp[_KernelSyncConfigInfo]
        configs_dict[info.config_name] = info.meta_dict
        spec_rf_sets.append(info.runfiles)
        for f in info.cc_files.to_list():
            if f.short_path not in exec_short_paths and f.short_path not in seen_tcc:
                seen_tcc[f.short_path] = True
                extra_target_cc_files.append(f)

    sync_cfg_file = ctx.actions.declare_file(ctx.label.name + "_sync_config.json")
    ctx.actions.write(
        output = sync_cfg_file,
        content = json.encode_indent({
            "source_repo": ctx.attr.source_repo,
            "out_package": ctx.attr.out_package,
            "sync_label": str(ctx.label),
            "stub_cc": ctx.attr.stub_cc,
            "split_kconfig": ctx.attr.split_kconfig,
            "host_tools": host_tools_dict,
            "configs": configs_dict,
        }),
    )

    # Zero-shell runnable binary: symlink sync_launcher C99 binary + write sibling .manifest!
    exe = ctx.actions.declare_file(ctx.label.name)
    ctx.actions.symlink(output = exe, target_file = ctx.executable._sync_launcher, is_executable = True)

    manifest = ctx.actions.declare_file(ctx.label.name + ".manifest")
    ctx.actions.write(
        output = manifest,
        content = "\n".join([
            "PYTHON=" + py_tc.interpreter.short_path,
            "SCRIPT=" + ctx.file._trace_script.short_path,
            "CONFIG=" + sync_cfg_file.short_path,
        ]) + "\n",
    )

    all_rf = ctx.runfiles(
        transitive_files = depset(
            direct = [
                manifest,
                sync_cfg_file,
                py_tc.interpreter,
                ctx.file._trace_script,
                ctx.file._stub_empty_c,
                ctx.file._stub_empty_mod_c,
                ctx.file._stub_vmlinux_x86_64_s,
                ctx.file._stub_vmlinux_arm64_s,
                ctx.file._stub_vmlinux_arm_s,
                ctx.file._stub_vmlinux_riscv64_s,
            ] + ctx.files._exporter_srcs + extra_target_cc_files,
            transitive = [
                py_tc.files,
                host_tools.all_files,
                make_info.all_files,
                elf_btf.all_files,
                m4_tc.all_files,
                flex_tc.all_files,
                bison_tc.all_files,
                exec_cc.all_files,
                elf_f,
                dw_f,
                z_f,
                cr_f,
            ] + ([rust_info.all_files] if rust_info != None else []) + spec_rf_sets,
        ),
    )

    return [DefaultInfo(executable = exe, files = depset([exe, manifest, sync_cfg_file]), runfiles = all_rf)]

_linux_kernel_sync = rule(
    implementation = _linux_kernel_sync_impl,
    executable = True,
    attrs = {
        "source_repo": attr.string(mandatory = True),
        "out_package": attr.string(mandatory = True),
        "stub_cc": attr.bool(default = True),
        "split_kconfig": attr.bool(default = True),
        "config_specs": attr.label_list(providers = [_KernelSyncConfigInfo], mandatory = True),
        "_sync_launcher": attr.label(
            default = Label("//linux/tools:sync_launcher"),
            executable = True,
            cfg = "exec",
        ),
        "_linux_exec_cc": attr.label(
            default = Label("//linux/toolchains:exec_cc"),
            providers = [ExecCcInfo],
            cfg = config.exec("linux_host"),
        ),
        "_exec_py": attr.label(
            default = Label("//linux/toolchains:exec_py"),
            providers = [ExecPyInfo],
            cfg = "exec",
        ),
        "_trace_script": attr.label(
            default = Label("//linux/exporter:trace_kbuild.py"),
            allow_single_file = True,
        ),
        "_exporter_srcs": attr.label_list(
            default = [
                Label("//linux/exporter:normalize_ir.py"),
                Label("//linux/exporter:scan_includes.py"),
                Label("//linux/exporter:emit_bazel.py"),
            ],
            allow_files = True,
        ),
        "_stub_empty_c": attr.label(
            default = Label("//linux/exporter:stubs/empty.c"),
            allow_single_file = True,
        ),
        "_stub_empty_mod_c": attr.label(
            default = Label("//linux/exporter:stubs/empty_mod.c"),
            allow_single_file = True,
        ),
        "_stub_vmlinux_x86_64_s": attr.label(
            default = Label("//linux/exporter:stubs/empty_vmlinux_x86_64.S"),
            allow_single_file = True,
        ),
        "_stub_vmlinux_arm64_s": attr.label(
            default = Label("//linux/exporter:stubs/empty_vmlinux_arm64.S"),
            allow_single_file = True,
        ),
        "_stub_vmlinux_arm_s": attr.label(
            default = Label("//linux/exporter:stubs/empty_vmlinux_arm.S"),
            allow_single_file = True,
        ),
        "_stub_vmlinux_riscv64_s": attr.label(
            default = Label("//linux/exporter:stubs/empty_vmlinux_riscv64.S"),
            allow_single_file = True,
        ),
    },
    toolchains = [],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
)

def linux_kernel_sync(
        name,
        source_repo,
        kernel_version,
        out_package,
        configs,
        stub_cc = True,
        split_kconfig = True,
        **kwargs):
    """Declares a zero-shell runnable `bazel run //...:name` Kbuild static graph exporter."""
    spec_labels = []
    for cname, cdict in sorted(configs.items()):
        sname = "_{}_spec_{}".format(name, cname)
        raw_arch = cdict.get("arch", "x86_64")
        if raw_arch in ("riscv64", "riscv"):
            arch = "riscv"
            default_srcarch = "riscv"
        elif raw_arch in ("x86_64", "i386"):
            arch = raw_arch
            default_srcarch = "x86"
        else:
            arch = raw_arch
            default_srcarch = raw_arch
        srcarch = cdict.get("srcarch", default_srcarch)
        _linux_kernel_config_spec(
            name = sname,
            arch = arch,
            base_config = cdict.get("base_config", "allnoconfig"),
            config_name = cname,
            fragments = cdict.get("fragments", []),
            kconfig_conf = "@{}//:kconfig_conf".format(source_repo),
            kernel_version = kernel_version,
            source = "@{}//:source".format(source_repo),
            srcarch = srcarch,
            srctree_anchor = "@{}//:Makefile".format(source_repo),
            target_platform = cdict["platform"],
            targets = cdict.get("targets", ["vmlinux", "modules", "bzImage"]),
            variant = cdict.get("variant", "base"),
            visibility = ["//visibility:private"],
        )
        spec_labels.append(":" + sname)

    _linux_kernel_sync(
        name = name,
        config_specs = spec_labels,
        out_package = out_package,
        source_repo = source_repo,
        stub_cc = stub_cc,
        split_kconfig = split_kconfig,
        **kwargs
    )
