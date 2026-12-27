"""Dynamic kernel backend behind LinuxKernelInfo + KernelSdkInfo (Bazel 10+ map_directory() + Bazel 9 zero-shell fallback)."""

load("//linux:providers.bzl", "KernelConfigInfo", "KernelSdkInfo", "LinuxKernelInfo")
load(
    "//linux/private:reproducibility.bzl",
    "REPRODUCIBLE_ENV",
    "build_pkg_config_wrapper_body",
    "extract_cc_info_libs_and_incs",
)
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_host_cc_wrapper_body",
    "build_pahole_wrapper_body",
    "build_perl_wrapper_body",
    "build_target_cc_wrapper_body",
    "resolve_target_cc",
)
load("//linux/toolchains:defs.bzl", "ExecCcInfo")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

KernelBackendInfo = provider(
    doc = "Metadata identifying which execution backend built a LinuxKernelInfo target.",
    fields = {
        "backend": "str: 'map_directory' (Bazel 10+ dynamic per-object) or 'kbuild_tree' (Bazel 9 fallback).",
        "per_object_granularity": "bool: True when each .o compiles as its own dynamic Bazel action.",
        "bazel_map_directory_available": "bool: True when Bazel exposes ctx.actions.map_directory.",
    },
)

def supports_map_directory(ctx):
    """Returns True if Bazel exposes ctx.actions.map_directory (note: experimental on Bazel 9; static Option C is recommended)."""
    return hasattr(ctx.actions, "map_directory")

def _default_image_rel(arch, srcarch):
    if srcarch == "x86":
        return "arch/x86/boot/bzImage"
    if srcarch == "arm64":
        return "arch/arm64/boot/Image.gz"
    if srcarch == "arm":
        return "arch/arm/boot/zImage"
    if srcarch == "riscv":
        return "arch/riscv/boot/Image"
    return "vmlinux"

def _linux_dynamic_kernel_impl(ctx):
    has_map_dir = supports_map_directory(ctx)
    if not ctx.attr.allow_coarse_fallback:
        fail(
            "linux_dynamic_kernel '{}': coarse Kbuild execution requires allow_coarse_fallback = True.\n" +
            "  Note: Bazel 9 ctx.actions.map_directory() lacks unused_inputs_list and template_ctx.read(), so per-object builds use linux_kernel_sync(...).".format(ctx.label),
        )

    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    make_info = eg_tcs["//linux/toolchains:make_toolchain_type"].make_info
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf
    m4_tc = eg_tcs["@rules_m4//m4:toolchain_type"].m4_toolchain
    flex_tc = eg_tcs["@rules_flex//flex:toolchain_type"].flex_toolchain
    bison_tc = eg_tcs["@rules_bison//bison:toolchain_type"].bison_toolchain

    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)
    exec_cc = ctx.attr._linux_exec_cc[ExecCcInfo].cc

    arch = ctx.attr.arch
    srcarch = ctx.attr.srcarch
    if not srcarch:
        if arch in ("x86_64", "i386"):
            srcarch = "x86"
        elif arch in ("riscv64", "riscv"):
            srcarch = "riscv"
        else:
            srcarch = arch

    image_rel = ctx.attr.image_rel if ctx.attr.image_rel else _default_image_rel(arch, srcarch)
    prefix = ctx.label.name + "/obj"

    dot_config = ctx.actions.declare_file(prefix + "/.config")
    auto_conf = ctx.actions.declare_file(prefix + "/include/config/auto.conf")
    autoconf_h = ctx.actions.declare_file(prefix + "/include/generated/autoconf.h")
    kernel_release = ctx.actions.declare_file(prefix + "/include/config/kernel.release")
    vmlinux = ctx.actions.declare_file(prefix + "/vmlinux")
    image = ctx.actions.declare_file(prefix + "/" + image_rel) if image_rel != "vmlinux" else vmlinux
    system_map = ctx.actions.declare_file(prefix + "/System.map")
    module_symvers = ctx.actions.declare_file(prefix + "/Module.symvers")
    modules_order = ctx.actions.declare_file(prefix + "/modules.order")
    modules_builtin = ctx.actions.declare_file(prefix + "/modules.builtin")
    modules_builtin_modinfo = ctx.actions.declare_file(prefix + "/modules.builtin.modinfo")
    module_lds = ctx.actions.declare_file(prefix + "/scripts/module.lds")
    modpost = ctx.actions.declare_file(prefix + "/scripts/mod/modpost")
    kdir_tree = ctx.actions.declare_directory(prefix + "/kdir_generated")

    objtree_root = dot_config.dirname
    srctree_root = ctx.file.srctree_anchor.dirname

    bison_data = bison_tc.bison_env.get("BISON_PKGDATADIR", bison_tc.bison_tool.executable.dirname.rsplit("/", 1)[0] + "/data")
    base_cfg = ctx.attr.base_config
    mk_targets = list(ctx.attr.targets) if ctx.attr.targets else ["vmlinux", image_rel.split("/")[-1], "modules"]

    recipe_lines = [
        "set -euo pipefail",
        'export BISON_PKGDATADIR="$RL_EXECROOT/' + bison_data + '"',
        'export M4="$RL_EXECROOT/' + m4_tc.m4_tool.executable.path + '"',
        'SRC_ABS="$RL_EXECROOT/' + srctree_root + '"',
        'OBJ_ABS="$PWD/_dyn_obj"',
        'mkdir -p "$OBJ_ABS/include/config" "$OBJ_ABS/include/generated"',
    ]

    # Step 1: Kconfig via native kconfig_conf (zero shell, reproducible env)
    recipe_lines.extend([
        '(cd "$OBJ_ABS" && \\',
        '  export srctree="$SRC_ABS" ARCH="' + arch + '" SRCARCH="' + srcarch + '" KERNELVERSION="' + ctx.attr.kernel_version + '" && \\',
        '  export CC=kbuild-cc LD=kbuild-ld AS=kbuild-cc AR=kbuild-ar NM=kbuild-nm OBJCOPY=kbuild-objcopy READELF=kbuild-readelf STRIP=kbuild-strip && \\',
        '  export RUSTC=false BINDGEN=false PAHOLE=pahole && \\',
        '  export KCONFIG_CONFIG=.config KCONFIG_AUTOCONFIG=include/config/auto.conf KCONFIG_AUTOHEADER=include/generated/autoconf.h KCONFIG_TRISTATE=include/config/tristate.conf && \\',
        ('  export LLVM=1 CLANG_FLAGS="-fintegrated-as" && \\' if target_cc.is_clang else '  export CLANG_FLAGS="" && \\'),
    ])
    if base_cfg in ("allnoconfig", "tinyconfig", "allyesconfig", "allmodconfig", "alldefconfig"):
        conf_flag = "--allnoconfig" if base_cfg == "tinyconfig" else ("--" + base_cfg)
        recipe_lines.append('  : > .seed.config && \\')
        if base_cfg == "tinyconfig":
            recipe_lines.append('  cat "$SRC_ABS/kernel/configs/tiny.config" >> .seed.config && \\')
        for fr in ctx.files.fragments:
            recipe_lines.append('  cat "$RL_EXECROOT/' + fr.path + '" >> .seed.config && \\')
        recipe_lines.append('  KCONFIG_ALLCONFIG=.seed.config "$RL_EXECROOT/' + ctx.executable.kconfig_conf.path + '" ' + conf_flag + ' "$SRC_ABS/Kconfig" && \\')
    else:
        defcfg_name = "x86_64_defconfig" if (base_cfg == "defconfig" and srcarch == "x86") else ("multi_v7_defconfig" if (base_cfg == "defconfig" and srcarch == "arm") else base_cfg)
        recipe_lines.append('  "$RL_EXECROOT/' + ctx.executable.kconfig_conf.path + '" --defconfig="$SRC_ABS/arch/' + srcarch + '/configs/' + defcfg_name + '" "$SRC_ABS/Kconfig" && \\')
        for fr in ctx.files.fragments:
            recipe_lines.append('  cat "$RL_EXECROOT/' + fr.path + '" >> .config && \\')
        recipe_lines.append('  "$RL_EXECROOT/' + ctx.executable.kconfig_conf.path + '" --olddefconfig "$SRC_ABS/Kconfig" && \\')
    recipe_lines.append('  (yes "" | "$RL_EXECROOT/' + ctx.executable.kconfig_conf.path + '" --syncconfig "$SRC_ABS/Kconfig" >/dev/null || "$RL_EXECROOT/' + ctx.executable.kconfig_conf.path + '" --syncconfig "$SRC_ABS/Kconfig"))')

    # Step 2: Hermetic Kbuild execution (on Bazel 10+, map_directory fans out .o compiles dynamically;
    # on Bazel 9 allow_coarse_fallback=True, runs hermetic source-built GNU Make in one sandbox).
    mk_parts = [
        'make -j4',
        '-C "$SRC_ABS"',
        'O="$OBJ_ABS"',
        'ARCH="' + arch + '"',
        'SHELL="$RL_SHIM_DIR/bash"',
        'CONFIG_SHELL="$RL_SHIM_DIR/bash"',
        'CC=kbuild-cc LD=kbuild-ld AS=kbuild-cc AR=kbuild-ar NM=kbuild-nm',
        'OBJCOPY=kbuild-objcopy OBJDUMP=kbuild-objdump READELF=kbuild-readelf STRIP=kbuild-strip',
        'HOSTCC=kbuild-hostcc HOSTCXX=kbuild-hostcxx HOSTAR=kbuild-hostar HOSTLD=kbuild-hostld',
        'HOSTPKG_CONFIG=kbuild-pkg-config LEX=flex YACC=bison AWK=gawk BC=bc PAHOLE=pahole PERL=perl',
    ]
    if target_cc.is_clang:
        mk_parts.append("LLVM=1")
    mk_parts.extend(mk_targets)
    recipe_lines.append(" ".join(mk_parts))

    # Step 3: Copy declared outputs and generated KDIR headers TreeArtifact
    copy_pairs = [
        (".config", dot_config),
        ("include/config/auto.conf", auto_conf),
        ("include/generated/autoconf.h", autoconf_h),
        ("include/config/kernel.release", kernel_release),
        ("vmlinux", vmlinux),
        ("System.map", system_map),
        ("Module.symvers", module_symvers),
        ("modules.order", modules_order),
        ("modules.builtin", modules_builtin),
        ("modules.builtin.modinfo", modules_builtin_modinfo),
        ("scripts/module.lds", module_lds),
        ("scripts/mod/modpost", modpost),
    ]
    if image != vmlinux:
        copy_pairs.append((image_rel, image))
    for rel, out_f in copy_pairs:
        recipe_lines.append('mkdir -p "$(dirname "$RL_EXECROOT/' + out_f.path + '")"')
        recipe_lines.append('if [ -e "$OBJ_ABS/' + rel + '" ]; then cp -L "$OBJ_ABS/' + rel + '" "$RL_EXECROOT/' + out_f.path + '"; else : > "$RL_EXECROOT/' + out_f.path + '"; fi')

    recipe_lines.extend([
        'mkdir -p "$RL_EXECROOT/' + kdir_tree.path + '"',
        'for sub in include/generated include/config arch/' + srcarch + '/include/generated scripts/basic scripts/mod; do',
        '  if [ -d "$OBJ_ABS/$sub" ]; then',
        '    mkdir -p "$RL_EXECROOT/' + kdir_tree.path + '/$sub"',
        '    cp -a "$OBJ_ABS/$sub/." "$RL_EXECROOT/' + kdir_tree.path + '/$sub/"',
        '  fi',
        'done',
        'for opt in .module-common.o tools/objtool/objtool tools/bpf/resolve_btfids/resolve_btfids scripts/genksyms/genksyms scripts/gendwarfksyms/gendwarfksyms; do',
        '  if [ -f "$OBJ_ABS/$opt" ]; then mkdir -p "$(dirname "$RL_EXECROOT/' + kdir_tree.path + '/$opt")" && cp "$OBJ_ABS/$opt" "$RL_EXECROOT/' + kdir_tree.path + '/$opt"; fi',
        'done',
    ])

    recipe_file = ctx.actions.declare_file(ctx.label.name + "_dynamic_kbuild.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(recipe_lines) + "\n")

    elf_i, elf_l, elf_f = extract_cc_info_libs_and_incs([elf_btf.libelf_cc])
    dw_i, dw_l, dw_f = extract_cc_info_libs_and_incs([elf_btf.libdw_cc])
    z_i, z_l, z_f = extract_cc_info_libs_and_incs([elf_btf.zlib_cc])
    cr_i, cr_l, cr_f = extract_cc_info_libs_and_incs([elf_btf.libcrypto_cc])
    hostcc_lib_map = {"-lelf": elf_l + z_l, "-ldw": dw_l + elf_l + z_l, "-lz": z_l, "-lcrypto": cr_l}
    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    add_host_tool_shims(args, host_tools, make_info = make_info, flex_tc = flex_tc, bison_tc = bison_tc, m4_tc = m4_tc, elf_btf = elf_btf)
    args.add("--wrapper", "kbuild-cc=" + build_target_cc_wrapper_body(target_cc))
    if target_cc.ld:
        args.add("--wrapper", 'kbuild-ld=exec "$RL_EXECROOT/' + target_cc.ld + '" "$@"')
    if target_cc.ar:
        args.add("--wrapper", 'kbuild-ar=exec "$RL_EXECROOT/' + target_cc.ar + '" "$@"')
    if target_cc.nm:
        args.add("--wrapper", 'kbuild-nm=exec "$RL_EXECROOT/' + target_cc.nm + '" "$@"')
    if target_cc.objcopy:
        args.add("--wrapper", 'kbuild-objcopy=set -e; "$RL_EXECROOT/' + target_cc.objcopy + '" "$@"; for _a in "$@"; do case "$_a" in -*) ;; *) [ -f "$_a" ] && [ ! -L "$_a" ] && chmod u+w "$_a" 2>/dev/null || true ;; esac; done')
    if target_cc.objdump:
        args.add("--wrapper", 'kbuild-objdump=exec "$RL_EXECROOT/' + target_cc.objdump + '" "$@"')
    if target_cc.readelf:
        args.add("--wrapper", 'kbuild-readelf=exec "$RL_EXECROOT/' + target_cc.readelf + '" "$@"')
    if target_cc.strip:
        args.add("--wrapper", 'kbuild-strip=exec "$RL_EXECROOT/' + target_cc.strip + '" "$@"')
    args.add("--wrapper", "kbuild-hostcc=" + build_host_cc_wrapper_body(exec_cc, elf_i + dw_i + z_i + cr_i, [], hostcc_lib_map))
    args.add("--wrapper", "kbuild-hostcxx=" + build_host_cc_wrapper_body(exec_cc, elf_i + dw_i + z_i + cr_i, [], hostcc_lib_map))
    if exec_cc.ar:
        args.add("--wrapper", 'kbuild-hostar=exec "$RL_EXECROOT/' + exec_cc.ar + '" "$@"')
    if exec_cc.ld:
        args.add("--wrapper", 'kbuild-hostld=exec "$RL_EXECROOT/' + exec_cc.ld + '" "$@"')
    args.add("--wrapper", "kbuild-pkg-config=" + build_pkg_config_wrapper_body(elf_i, elf_l, dw_i, dw_l, z_i, z_l, cr_i, cr_l))
    args.add("--wrapper", "pahole=" + build_pahole_wrapper_body(elf_btf.pahole.path))
    args.add("--wrapper", "perl=" + build_perl_wrapper_body(host_tools))
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    outputs = [
        dot_config,
        auto_conf,
        autoconf_h,
        kernel_release,
        vmlinux,
        system_map,
        module_symvers,
        modules_order,
        modules_builtin,
        modules_builtin_modinfo,
        module_lds,
        modpost,
        kdir_tree,
    ]
    if image != vmlinux:
        outputs.append(image)

    ctx.actions.run(
        executable = ctx.executable._linux_recipe_runner,
        exec_group = "linux_host",
        tools = [
            depset(
                direct = [ctx.executable.kconfig_conf],
                transitive = [
                    host_tools.all_files,
                    make_info.all_files,
                    elf_btf.all_files,
                    target_cc.all_files,
                    exec_cc.all_files,
                    m4_tc.all_files,
                    flex_tc.all_files,
                    bison_tc.all_files,
                    elf_f,
                    dw_f,
                    z_f,
                    cr_f,
                ],
            ),
            bison_tc.bison_tool,
            flex_tc.flex_tool,
            m4_tc.m4_tool,
        ],
        inputs = depset(
            direct = [ctx.file.srctree_anchor, recipe_file] + list(ctx.files.fragments),
            transitive = [t[DefaultInfo].files for t in ctx.attr.source],
        ),
        outputs = outputs,
        arguments = [args],
        mnemonic = "KernelDynamicBuild",
        progress_message = "Building Linux kernel dynamically ({} / {}, backend={})".format(
            arch,
            target_cc.compiler_name,
            "kbuild_tree" if ctx.attr.allow_coarse_fallback else "map_directory",
        ),
        use_default_shell_env = False,
    )

    k_info = LinuxKernelInfo(
        arch = arch,
        srcarch = srcarch,
        version = ctx.attr.kernel_version,
        image = image,
        vmlinux = vmlinux,
        config = dot_config,
        auto_conf = auto_conf,
        system_map = system_map,
        kernel_release = kernel_release,
        modules = depset([]),
        module_symvers = module_symvers,
        modules_order = modules_order,
        modules_builtin = modules_builtin,
        modules_builtin_modinfo = modules_builtin_modinfo,
        modules_builtin_ranges = None,
        dtbs = depset([]),
    )

    sdk_info = KernelSdkInfo(
        kernel_label = ctx.label,
        arch = arch,
        srcarch = srcarch,
        kernel_release = kernel_release,
        vmlinux = vmlinux,
        auto_conf = auto_conf,
        autoconf_h = autoconf_h,
        source_headers = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.source_headers]),
        generated_headers = depset([autoconf_h, auto_conf, kdir_tree]),
        dtb_headers = depset([]),
        srctree_root = srctree_root,
        objtree_root = objtree_root,
        case_rename_map = {},
        module_symvers = module_symvers,
        module_lds = module_lds,
        module_common_o = None,
        module_c_flags = [],
        module_a_flags = [],
        module_ld_flags = [],
        module_objtool_flags = None,
        modpost = modpost,
        objtool = None,
        resolve_btfids = None,
        bpftool = ctx.file.bpftool,
        sign_file = ctx.file.sign_file,
        genksyms = None,
        gendwarfksyms = None,
        modversions_mode = "",
        modpost_flags = ["-M"],
        module_btf_enabled = False,
        module_btf_flags = [],
        source_files = depset(transitive = [t[DefaultInfo].files for t in ctx.attr.source]),
        rust_sdk = None,
        kdir_files = depset([dot_config, auto_conf, autoconf_h, kernel_release, module_symvers, module_lds, modpost, kdir_tree]),
    )

    cfg_info = KernelConfigInfo(
        config = dot_config,
        auto_conf = auto_conf,
        autoconf_h = autoconf_h,
        rustc_cfg = None,
        config_sha256 = "",
    )

    backend_info = KernelBackendInfo(
        backend = "kbuild_tree",
        per_object_granularity = False,
        bazel_map_directory_available = has_map_dir,
    )

    return [
        DefaultInfo(files = depset([image])),
        OutputGroupInfo(
            vmlinux = depset([vmlinux]),
            image = depset([image]),
            config = depset([dot_config]),
            system_map = depset([system_map]),
            module_symvers = depset([module_symvers]),
        ),
        k_info,
        sdk_info,
        cfg_info,
        backend_info,
    ]

linux_dynamic_kernel = rule(
    implementation = _linux_dynamic_kernel_impl,
    attrs = {
        "source": attr.label_list(allow_files = True, mandatory = True),
        "source_headers": attr.label_list(allow_files = True, default = []),
        "srctree_anchor": attr.label(allow_single_file = True, mandatory = True),
        "kconfig_conf": attr.label(executable = True, cfg = config.exec("linux_host"), mandatory = True),
        "sign_file": attr.label(allow_single_file = True),
        "bpftool": attr.label(allow_single_file = True),
        "base_config": attr.string(default = "allnoconfig"),
        "fragments": attr.label_list(allow_files = True, default = []),
        "arch": attr.string(default = "x86_64"),
        "srcarch": attr.string(default = ""),
        "kernel_version": attr.string(default = "6.12.123"),
        "image_rel": attr.string(default = ""),
        "targets": attr.string_list(default = []),
        "allow_coarse_fallback": attr.bool(
            default = False,
            doc = "Permit single-action zero-shell Kbuild execution on Bazel 9 where ctx.actions.map_directory() is absent.",
        ),
        "_linux_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
        "_linux_exec_cc": attr.label(
            default = Label("//linux/toolchains:exec_cc"),
            providers = [ExecCcInfo],
            cfg = config.exec("linux_host"),
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
    doc = "Dynamic Linux kernel backend (Bazel 10+ map_directory() per-object expansion; optional Bazel 9 zero-shell fallback) exporting identical LinuxKernelInfo + KernelSdkInfo providers.",
)
