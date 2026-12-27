load("@rules_cc//cc/common:cc_info.bzl", "CcInfo")
load("@rules_cc//cc/common:cc_common.bzl", "cc_common")
"""Zero-shell packaging rules: linux_uapi_headers, linux_modules_install, linux_initramfs."""

load(
    "//linux:providers.bzl",
    "KernelModuleInfo",
    "KernelSdkInfo",
    "LinuxKernelInfo",
    "LinuxModulesTreeInfo",
    "LinuxUapiHeadersInfo",
)
load(
    "//linux/private:reproducibility.bzl",
    "REPRODUCIBLE_ENV",
    "strip_obj_prefix",
)
load(
    "//linux/toolchains:cc_adapter.bzl",
    "add_host_tool_shims",
    "build_host_cc_wrapper_body",
    "resolve_target_cc",
)
load("//linux/toolchains:defs.bzl", "ExecCcInfo")
load("//linux/toolchains:exec_groups.bzl", "LINUX_HOST_EXEC_GROUPS")

# ---------------------------------------------------------------------------
# 1. linux_uapi_headers — sanitized kernel UAPI headers (usr/include tree)
# ---------------------------------------------------------------------------

def _linux_uapi_headers_impl(ctx):
    host_tools = ctx.toolchains["//linux/toolchains:host_tools_toolchain_type"].host_tools
    make_info = ctx.toolchains["//linux/toolchains:make_toolchain_type"].make_info
    exec_cc = ctx.attr._exec_cc[ExecCcInfo].cc

    out_dir = ctx.actions.declare_directory(ctx.label.name + "/usr/include")
    srctree = ctx.file.srctree_anchor.dirname

    # Run `make headers` (which builds usr/include/**/*.h via scripts/headers_install.sh + scripts/unifdef,
    # avoiding `rsync` in `headers_install`), then copy only *.h files into the Bazel TreeArtifact!
    recipe_lines = [
        "set -euo pipefail",
        'SRC_ABS="$RL_EXECROOT/' + srctree + '"',
        'OUT_ABS="$RL_EXECROOT/' + out_dir.path + '"',
        'WORK="$PWD/_uapi_work"',
        'mkdir -p "$WORK/include/config" "$OUT_ABS"',
        ': > "$WORK/.config" && : > "$WORK/include/config/auto.conf" && : > "$WORK/include/config/auto.conf.cmd"',
        'make -j4 -C "$SRC_ABS" O="$WORK" ARCH="' + ctx.attr.arch + '" ' +
        'SHELL="$RL_SHIM_DIR/bash" CONFIG_SHELL="$RL_SHIM_DIR/bash" ' +
        'CC=kbuild-hostcc HOSTCC=kbuild-hostcc HOSTCXX=kbuild-hostcxx ' +
        'AWK=gawk BC=bc include/generated/uapi/linux/version.h scripts_unifdef uapi-asm-generic archheaders',
        '(cd "$WORK" && make -j4 -f "$SRC_ABS/scripts/Makefile.headersinst" ' +
        'srctree="$SRC_ABS" objtree="$WORK" ' +
        'SHELL="$RL_SHIM_DIR/bash" CONFIG_SHELL="$RL_SHIM_DIR/bash" obj=include/uapi)',
        '(cd "$WORK" && make -j4 -f "$SRC_ABS/scripts/Makefile.headersinst" ' +
        'srctree="$SRC_ABS" objtree="$WORK" ' +
        'SHELL="$RL_SHIM_DIR/bash" CONFIG_SHELL="$RL_SHIM_DIR/bash" obj=arch/' + ctx.attr.srcarch + '/include/uapi)',
        # Copy only sanitized .h files (dropping .*.cmd files, zero symlinks!)
        'cd "$WORK/usr/include"',
        'for h in $(find . -type f -name "*.h" | sort); do',
        '  d="$(dirname "$h")"',
        '  mkdir -p "$OUT_ABS/$d"',
        '  cp "$h" "$OUT_ABS/$h"',
        '  chmod 0644 "$OUT_ABS/$h"',
        'done',
    ]

    recipe_file = ctx.actions.declare_file(ctx.label.name + "_uapi_recipe.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(recipe_lines) + "\n")

    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    add_host_tool_shims(args, host_tools, make_info = make_info)
    args.add("--wrapper", "kbuild-hostcc=" + build_host_cc_wrapper_body(exec_cc))
    args.add("--wrapper", "kbuild-hostcxx=" + build_host_cc_wrapper_body(exec_cc))
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    ctx.actions.run(
        executable = ctx.executable._recipe_runner,
        tools = depset(transitive = [host_tools.all_files, make_info.all_files, exec_cc.all_files]),
        inputs = depset(
            direct = [ctx.file.srctree_anchor, recipe_file],
            transitive = [t[DefaultInfo].files for t in ctx.attr.uapi_files],
        ),
        outputs = [out_dir],
        arguments = [args],
        mnemonic = "KernelUapiHeaders",
        progress_message = "Installing Linux UAPI headers ({})".format(ctx.attr.arch),
        use_default_shell_env = False,
    )

    cc_info = CcInfo(
        compilation_context = cc_common.create_compilation_context(
            headers = depset([out_dir]),
            system_includes = depset([out_dir.path]),
        ),
    )
    return [
        DefaultInfo(files = depset([out_dir])),
        cc_info,
        LinuxUapiHeadersInfo(
            include_dir = out_dir,
            arch = ctx.attr.arch,
            srcarch = ctx.attr.srcarch,
        ),
    ]

linux_uapi_headers = rule(
    implementation = _linux_uapi_headers_impl,
    attrs = {
        "uapi_files": attr.label_list(allow_files = True, mandatory = True),
        "srctree_anchor": attr.label(allow_single_file = True, mandatory = True),
        "arch": attr.string(mandatory = True),
        "srcarch": attr.string(mandatory = True),
        "_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = "exec",
        ),
        "_exec_cc": attr.label(
            default = Label("//linux/toolchains:exec_cc"),
            providers = [ExecCcInfo],
            cfg = "exec",
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        "//linux/toolchains:host_tools_toolchain_type",
        "//linux/toolchains:make_toolchain_type",
    ],
    fragments = ["cpp"],
    doc = "Generates sanitized user-space Linux UAPI headers (usr/include) hermetically.",
)

# ---------------------------------------------------------------------------
# 2. linux_modules_install — hermetic /lib/modules/<release>/ + BCR depmod
# ---------------------------------------------------------------------------

def _linux_modules_install_impl(ctx):
    kinfo = ctx.attr.kernel[LinuxKernelInfo]
    sdk = ctx.attr.kernel[KernelSdkInfo]

    eg_tcs = ctx.exec_groups["linux_host"].toolchains
    host_tools = eg_tcs["//linux/toolchains:host_tools_toolchain_type"].host_tools
    elf_btf = eg_tcs["//linux/toolchains:elf_btf_toolchain_type"].elf_btf

    binutils_tc = ctx.toolchains["//linux/toolchains:binutils_toolchain_type"]
    binutils_ov = binutils_tc.binutils if binutils_tc != None else None
    target_cc = resolve_target_cc(ctx, binutils_override = binutils_ov)

    out_tree = ctx.actions.declare_directory(ctx.label.name)

    in_tree_kos = kinfo.modules.to_list()
    extra_entries = []  # list of (ko_file, dest_filename)
    extra_files = []
    for dep in ctx.attr.extra_modules:
        if KernelModuleInfo in dep:
            mi = dep[KernelModuleInfo]
            if mi.kernel_label != sdk.kernel_label:
                fail("linux_modules_install '{}': extra_module '{}' was built for kernel '{}', not '{}'".format(
                    ctx.label,
                    dep.label,
                    mi.kernel_label,
                    sdk.kernel_label,
                ))
            extra_entries.append((mi.ko, mi.modname + ".ko"))
            extra_files.append(mi.ko)
        else:
            for f in dep[DefaultInfo].files.to_list():
                extra_entries.append((f, f.basename))
                extra_files.append(f)

    recipe_lines = [
        "set -euo pipefail",
        'OUT="$RL_EXECROOT/' + out_tree.path + '"',
        'KREL="$(cat "$RL_EXECROOT/' + kinfo.kernel_release.path + '")"',
        'MODDIR="$OUT/lib/modules/$KREL"',
        'mkdir -p "$MODDIR/kernel"',
    ]

    # Copy in-tree modules preserving relative kernel/ tree structure
    for ko in sorted(in_tree_kos, key = lambda f: f.path):
        rel = strip_obj_prefix(ko.path, sdk.objtree_root)
        recipe_lines.append('mkdir -p "$MODDIR/kernel/$(dirname "' + rel + '")"')
        recipe_lines.append('cp "$RL_EXECROOT/' + ko.path + '" "$MODDIR/kernel/' + rel + '"')
        recipe_lines.append('chmod 0644 "$MODDIR/kernel/' + rel + '"')

    # Copy out-of-tree modules under extra/
    if extra_entries:
        recipe_lines.append('mkdir -p "$MODDIR/extra"')
        for ko, dest_name in sorted(extra_entries, key = lambda kv: kv[1]):
            recipe_lines.append('cp "$RL_EXECROOT/' + ko.path + '" "$MODDIR/extra/' + dest_name + '"')
            recipe_lines.append('chmod 0644 "$MODDIR/extra/' + dest_name + '"')

    # Copy kernel module metadata files needed by depmod
    meta_files = []
    for meta_f, dst_name in [
        (kinfo.modules_order, "modules.order"),
        (kinfo.modules_builtin, "modules.builtin"),
        (kinfo.modules_builtin_modinfo, "modules.builtin.modinfo"),
    ]:
        if meta_f != None:
            meta_files.append(meta_f)
            recipe_lines.append('cp "$RL_EXECROOT/' + meta_f.path + '" "$MODDIR/' + dst_name + '"')
            recipe_lines.append('chmod 0644 "$MODDIR/' + dst_name + '"')

    # Optional debug stripping using target strip tool
    if ctx.attr.strip_debug:
        recipe_lines.extend([
            'for ko in $(find "$MODDIR" -type f -name "*.ko" | sort); do',
            '  kbuild-strip --strip-debug "$ko"',
            'done',
        ])

    # Optional deterministic module compression
    comp = ctx.attr.compress
    if comp == "gzip":
        recipe_lines.extend([
            'for ko in $(find "$MODDIR" -type f -name "*.ko" | sort); do',
            '  gzip -n -f "$ko"',
            'done',
        ])
    elif comp == "xz":
        recipe_lines.extend([
            'for ko in $(find "$MODDIR" -type f -name "*.ko" | sort); do',
            '  xz --check=crc32 -T1 -f "$ko"',
            'done',
        ])
    elif comp == "zstd":
        recipe_lines.extend([
            'for ko in $(find "$MODDIR" -type f -name "*.ko" | sort); do',
            '  zstd -T1 -q --rm "$ko"',
            'done',
        ])

    # Run hermetic BCR kmod depmod (with zlib/xz/zstd enabled!)
    recipe_lines.extend([
        'depmod -a -b "$OUT" -F "$RL_EXECROOT/' + kinfo.system_map.path + '" "$KREL"',
        # Assert zero symlinks inside the Bazel TreeArtifact
        'if [ -n "$(find "$OUT" -type l)" ]; then echo "ERROR: unexpected symlink inside modules TreeArtifact" >&2; exit 1; fi',
        'test -f "$MODDIR/modules.dep"',
    ])

    recipe_file = ctx.actions.declare_file(ctx.label.name + "_modinst_recipe.sh")
    ctx.actions.write(output = recipe_file, content = "\n".join(recipe_lines) + "\n")

    args = ctx.actions.args()
    args.add("--bash", host_tools.bash.path)
    args.add("--recipe-file", recipe_file.path)
    add_host_tool_shims(args, host_tools, elf_btf = elf_btf)
    if target_cc.strip:
        args.add("--wrapper", "kbuild-strip=exec \"$RL_EXECROOT/" + target_cc.strip + "\" \"$@\"")
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)

    all_inputs = depset(
        direct = [kinfo.kernel_release, kinfo.system_map, recipe_file] + meta_files + extra_files,
        transitive = [kinfo.modules],
    )

    ctx.actions.run(
        executable = ctx.executable._linux_recipe_runner,
        tools = depset(transitive = [host_tools.all_files, elf_btf.all_files, target_cc.all_files]),
        inputs = all_inputs,
        outputs = [out_tree],
        arguments = [args],
        exec_group = "linux_host",
        mnemonic = "KernelModulesInstall",
        progress_message = "Installing kernel modules & running depmod ({})".format(comp),
        use_default_shell_env = False,
    )

    return [
        DefaultInfo(files = depset([out_tree])),
        LinuxModulesTreeInfo(
            tree = out_tree,
            kernel_release = kinfo.kernel_release,
            compress = comp,
        ),
    ]

linux_modules_install = rule(
    implementation = _linux_modules_install_impl,
    attrs = {
        "kernel": attr.label(providers = [LinuxKernelInfo, KernelSdkInfo], mandatory = True),
        "extra_modules": attr.label_list(allow_files = [".ko"], default = []),
        "strip_debug": attr.bool(default = False),
        "compress": attr.string(default = "none", values = ["none", "gzip", "xz", "zstd"]),
        "_linux_recipe_runner": attr.label(
            default = Label("//linux/tools:kbuild_recipe_runner"),
            executable = True,
            cfg = config.exec("linux_host"),
        ),
    },
    toolchains = [
        "@rules_cc//cc:toolchain_type",
        config_common.toolchain_type("//linux/toolchains:binutils_toolchain_type", mandatory = False),
    ],
    exec_groups = LINUX_HOST_EXEC_GROUPS,
    fragments = ["cpp"],
    doc = "Builds a hermetic /lib/modules/<release>/ tree with BCR kmod depmod and zero internal symlinks.",
)

# ---------------------------------------------------------------------------
# 3. linux_initramfs — 100% pure-C99 deterministic root-owned newc initramfs
# ---------------------------------------------------------------------------

def _linux_initramfs_impl(ctx):
    host_tools = ctx.toolchains["//linux/toolchains:host_tools_toolchain_type"].host_tools
    comp = ctx.attr.compression

    ext_map = {
        "none": ".cpio",
        "gzip": ".cpio.gz",
        "xz": ".cpio.xz",
        "zstd": ".cpio.zst",
    }
    raw_cpio = ctx.actions.declare_file(ctx.label.name + (".cpio" if comp == "none" else ".raw.cpio"))

    inputs = []
    args = ctx.actions.args()
    args.add("--out", raw_cpio.path)

    for d in sorted(ctx.attr.directories):
        args.add("--dir", d + ":0755")

    for dst, lbl in sorted(ctx.attr.files.items()):
        fs = lbl[DefaultInfo].files.to_list()
        if len(fs) != 1:
            fail("linux_initramfs '{}': files['{}'] must provide exactly 1 file, got {}".format(ctx.label, dst, len(fs)))
        inputs.append(fs[0])
        args.add("--file", "{}={}:0644".format(dst, fs[0].path))

    for dst, lbl in sorted(ctx.attr.executables.items()):
        fs = lbl[DefaultInfo].files.to_list()
        if len(fs) != 1:
            fail("linux_initramfs '{}': executables['{}'] must provide exactly 1 file, got {}".format(ctx.label, dst, len(fs)))
        inputs.append(fs[0])
        args.add("--file", "{}={}:0755".format(dst, fs[0].path))

    for dst, target in sorted(ctx.attr.symlinks.items()):
        args.add("--symlink", "{}={}".format(dst, target))

    for dst, spec in sorted(ctx.attr.character_devices.items()):
        args.add("--chardev", "{}={}:0600".format(dst, spec))

    for dst, spec in sorted(ctx.attr.block_devices.items()):
        args.add("--blkdev", "{}={}:0600".format(dst, spec))

    if ctx.attr.modules != None:
        mt = ctx.attr.modules[LinuxModulesTreeInfo]
        inputs.append(mt.tree)
        args.add("--tree", mt.tree.path)

    ctx.actions.run(
        executable = ctx.executable._initramfs_builder,
        inputs = inputs,
        outputs = [raw_cpio],
        arguments = [args],
        mnemonic = "KernelInitramfsCpio",
        progress_message = "Building deterministic newc initramfs " + ctx.label.name,
        use_default_shell_env = False,
    )

    if comp == "none":
        return [DefaultInfo(files = depset([raw_cpio]))]

    final_out = ctx.actions.declare_file(ctx.label.name + ext_map[comp])
    c_args = ctx.actions.args()
    c_args.add("--stdin", raw_cpio.path)
    c_args.add("--stdout", final_out.path)
    for k, v in REPRODUCIBLE_ENV.items():
        c_args.add("--env", k + "=" + v)
    c_args.add("--")

    if comp == "gzip":
        comp_bin = host_tools.gzip
        c_args.add_all([comp_bin.path, "-n", "-c"])
    elif comp == "xz":
        comp_bin = host_tools.xz
        c_args.add_all([comp_bin.path, "--check=crc32", "-T1", "-c"])
    else:
        comp_bin = host_tools.zstd
        c_args.add_all([comp_bin.path, "-T1", "-q", "-c"])

    ctx.actions.run(
        executable = ctx.executable._exec_runner,
        tools = [comp_bin],
        inputs = [raw_cpio],
        outputs = [final_out],
        arguments = [c_args],
        mnemonic = "KernelInitramfsCompress",
        progress_message = "Compressing initramfs ({}) {}".format(comp, ctx.label.name),
        use_default_shell_env = False,
    )

    return [DefaultInfo(files = depset([final_out]))]

linux_initramfs = rule(
    implementation = _linux_initramfs_impl,
    attrs = {
        "files": attr.string_keyed_label_dict(allow_files = True, default = {}),
        "executables": attr.string_keyed_label_dict(allow_files = True, default = {}),
        "symlinks": attr.string_dict(default = {}),
        "directories": attr.string_list(default = []),
        "character_devices": attr.string_dict(default = {}),
        "block_devices": attr.string_dict(default = {}),
        "modules": attr.label(providers = [LinuxModulesTreeInfo]),
        "compression": attr.string(default = "none", values = ["none", "gzip", "xz", "zstd"]),
        "_initramfs_builder": attr.label(
            default = Label("//linux/tools:initramfs_builder"),
            executable = True,
            cfg = "exec",
        ),
        "_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
    toolchains = [
        "//linux/toolchains:host_tools_toolchain_type",
    ],
    doc = "Builds a 100% deterministic, root-owned, zero-timestamp Linux newc initramfs archive.",
)

# ---------------------------------------------------------------------------
# 4. linux_sign_module — reproducible detached/post-build kernel module signing
# ---------------------------------------------------------------------------

def _linux_sign_module_impl(ctx):
    sdk = ctx.attr.kernel[KernelSdkInfo]
    sign_bin = ctx.executable.sign_file if ctx.executable.sign_file != None else sdk.sign_file
    if sign_bin == None:
        fail("linux_sign_module '{}': neither kernel SDK nor 'sign_file' attr provides scripts/sign-file".format(ctx.label))

    has_mi = KernelModuleInfo in ctx.attr.module
    if has_mi:
        mi = ctx.attr.module[KernelModuleInfo]
        if mi.kernel_label != sdk.kernel_label:
            fail("linux_sign_module '{}': module '{}' was built for kernel '{}', not '{}'".format(
                ctx.label,
                ctx.attr.module.label,
                mi.kernel_label,
                sdk.kernel_label,
            ))
        in_ko = mi.ko
        modname = mi.modname
    else:
        fs = ctx.attr.module[DefaultInfo].files.to_list()
        if len(fs) != 1:
            fail("linux_sign_module '{}': 'module' must provide a single .ko file".format(ctx.label))
        in_ko = fs[0]
        modname = in_ko.basename[:-3] if in_ko.basename.endswith(".ko") else ctx.label.name

    out_ko = ctx.actions.declare_file(ctx.label.name + "/" + modname + ".ko")

    args = ctx.actions.args()
    args.add("--copy-in", in_ko.path + "=" + out_ko.path)
    for k, v in REPRODUCIBLE_ENV.items():
        args.add("--env", k + "=" + v)
    args.add("--")
    args.add_all([
        sign_bin.path,
        ctx.attr.hash_algo,
        ctx.file.private_key.path,
        ctx.file.certificate.path,
        out_ko.path,
    ])

    ctx.actions.run(
        executable = ctx.executable._exec_runner,
        tools = [sign_bin],
        inputs = [in_ko, ctx.file.private_key, ctx.file.certificate],
        outputs = [out_ko],
        arguments = [args],
        mnemonic = "KernelSignModule",
        progress_message = "SIGN [M] {}.ko ({})".format(modname, ctx.attr.hash_algo),
        use_default_shell_env = False,
    )

    providers = [DefaultInfo(files = depset([out_ko]))]
    if has_mi:
        mi = ctx.attr.module[KernelModuleInfo]
        providers.append(KernelModuleInfo(
            kernel_label = mi.kernel_label,
            modname = mi.modname,
            ko = out_ko,
            symvers = mi.symvers,
            transitive_symvers = mi.transitive_symvers,
            hdrs = mi.hdrs,
            includes = mi.includes,
        ))
    return providers

linux_sign_module = rule(
    implementation = _linux_sign_module_impl,
    attrs = {
        "kernel": attr.label(providers = [KernelSdkInfo], mandatory = True),
        "module": attr.label(allow_files = [".ko"], mandatory = True),
        "private_key": attr.label(allow_single_file = True, mandatory = True),
        "certificate": attr.label(allow_single_file = True, mandatory = True),
        "hash_algo": attr.string(default = "sha512", values = ["sha256", "sha384", "sha512"]),
        "sign_file": attr.label(executable = True, cfg = "exec"),
        "_exec_runner": attr.label(
            default = Label("//linux/tools:kbuild_exec_runner"),
            executable = True,
            cfg = "exec",
        ),
    },
    doc = "Signs a built .ko module reproducibly using kernel scripts/sign-file + BCR OpenSSL.",
)
