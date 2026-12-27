"""Bzlmod module extensions for rules_linux."""

load("@rules_bison//bison/rules:bison_repository.bzl", "bison_repository")
load("@rules_flex//flex/rules:flex_repository.bzl", "flex_repository")
load("@rules_m4//m4/rules:m4_repository.bzl", "m4_repository")
load("//linux/repos:bash_repo.bzl", "gnu_bash_repository")
load("//linux/repos:bc_repo.bzl", "gnu_bc_repository")
load("//linux/repos:gnu_make_repo.bzl", "gnu_make_repository")
load("//linux/repos:kernel_graph_repo.bzl", "kernel_graph_repository")
load("//linux/repos:perl_repo.bzl", "rules_linux_perl_repo")
load("//linux/repos:toybox_repo.bzl", "toybox_repository")

def _linux_tools_impl(module_ctx):
    gnu_make_repository(name = "rules_linux_gnu_make")
    gnu_bc_repository(name = "rules_linux_bc")
    gnu_bash_repository(name = "rules_linux_bash")
    toybox_repository(name = "rules_linux_toybox")
    rules_linux_perl_repo(name = "rules_linux_perl")
    m4_repository(name = "rules_linux_m4_src", version = "1.4.18")
    flex_repository(name = "rules_linux_flex_src", version = "2.6.4")
    bison_repository(name = "rules_linux_bison_src", version = "3.3.2")
    return module_ctx.extension_metadata(reproducible = True)

linux_tools = module_extension(
    implementation = _linux_tools_impl,
    doc = "Provisions zero-shell source-built host tools (instrumented GNU Make, bc, bash, toybox, perl, m4, flex, bison).",
)

def _normalize_arch(raw_arch, explicit_srcarch):
    if raw_arch in ("riscv64", "riscv"):
        arch = "riscv"
        default_srcarch = "riscv"
    elif raw_arch in ("x86_64", "i386"):
        arch = raw_arch
        default_srcarch = "x86"
    else:
        arch = raw_arch
        default_srcarch = raw_arch
    return arch, (explicit_srcarch if explicit_srcarch else default_srcarch)

def _intern_label(lbl, lst, idx_map):
    s = str(lbl)
    if s not in idx_map:
        idx_map[s] = len(lst)
        lst.append(lbl)
    return idx_map[s]

def _linux_kernels_impl(module_ctx):
    declared_repos = {}
    root_direct_deps = []
    root_direct_dev_deps = []

    for mod in module_ctx.modules:
        mod_kernels = {}
        for k in mod.tags.kernel:
            if k.name in mod_kernels:
                fail("linux_kernels: duplicate kernel name '{}' in module '{}'".format(k.name, mod.name))
            if k.name in declared_repos:
                fail("linux_kernels: kernel name '{}' already declared by module '{}'".format(k.name, declared_repos[k.name]))
            declared_repos[k.name] = mod.name
            if mod.is_root:
                if module_ctx.is_dev_dependency(k):
                    root_direct_dev_deps.append(k.name)
                else:
                    root_direct_deps.append(k.name)

            arch, srcarch = _normalize_arch(k.arch, k.srcarch)
            if k.compiler == "gcc" and k.gcc == None:
                fail("linux_kernels.kernel '{}': 'gcc' label is required when compiler='gcc'".format(k.name))

            mod_kernels[k.name] = struct(
                tag = k,
                arch = arch,
                srcarch = srcarch,
                configs = [
                    struct(
                        name = k.config_name,
                        arch = arch,
                        srcarch = srcarch,
                        kernel_version = k.kernel_version,
                        compiler = k.compiler,
                        gcc = k.gcc,
                        base_config = k.base_config,
                        base_config_file = k.base_config_file,
                        fragments = list(k.fragments),
                        targets = list(k.targets),
                        variant = k.variant,
                    ),
                ],
            )

        for c in mod.tags.config:
            if c.kernel not in mod_kernels:
                fail("linux_kernels.config '{}': references unknown kernel '{}' in module '{}'".format(c.name, c.kernel, mod.name))
            parent = mod_kernels[c.kernel]
            if c.compiler == "gcc" and c.gcc == None:
                fail("linux_kernels.config '{}' (kernel '{}'): 'gcc' label is required when compiler='gcc'".format(c.name, c.kernel))
            c_arch, c_srcarch = _normalize_arch(
                c.arch if c.arch else parent.arch,
                c.srcarch if c.srcarch else parent.srcarch,
            )
            parent.configs.append(struct(
                name = c.name,
                arch = c_arch,
                srcarch = c_srcarch,
                kernel_version = parent.tag.kernel_version,
                compiler = c.compiler,
                gcc = c.gcc,
                base_config = c.base_config if c.base_config else parent.tag.base_config,
                base_config_file = c.base_config_file if c.base_config_file != None else parent.tag.base_config_file,
                fragments = list(c.fragments),
                targets = list(c.targets) if c.targets else list(parent.tag.targets),
                variant = c.variant,
            ))

        for kname, kentry in mod_kernels.items():
            frags_list = []
            frags_map = {}
            bcf_list = []
            bcf_map = {}
            gcc_list = []
            gcc_map = {}
            configs_dict = {}

            for cfg in kentry.configs:
                if cfg.name in configs_dict:
                    fail("linux_kernels: duplicate config name '{}' for kernel '{}'".format(cfg.name, kname))
                f_idxs = [_intern_label(f, frags_list, frags_map) for f in cfg.fragments]
                bcf_idx = _intern_label(cfg.base_config_file, bcf_list, bcf_map) if cfg.base_config_file != None else -1
                gcc_idx = _intern_label(cfg.gcc, gcc_list, gcc_map) if cfg.gcc != None else -1
                configs_dict[cfg.name] = {
                    "arch": cfg.arch,
                    "srcarch": cfg.srcarch,
                    "kernel_version": cfg.kernel_version,
                    "compiler": cfg.compiler,
                    "variant": cfg.variant,
                    "base_config": cfg.base_config,
                    "targets": cfg.targets,
                    "fragment_indices": f_idxs,
                    "base_config_file_idx": bcf_idx,
                    "gcc_idx": gcc_idx,
                }

            kernel_graph_repository(
                name = kname,
                display_name = kname,
                source = kentry.tag.source,
                configs_json = json.encode(configs_dict),
                fragments = frags_list,
                base_config_files = bcf_list,
                gcc_repos = gcc_list,
                stub_cc = kentry.tag.stub_cc,
                split_kconfig = kentry.tag.split_kconfig,
            )

    return module_ctx.extension_metadata(
        reproducible = True,
        root_module_direct_deps = sorted(root_direct_deps),
        root_module_direct_dev_deps = sorted(root_direct_dev_deps),
    )

_kernel_tag = tag_class(
    attrs = {
        "name": attr.string(mandatory = True, doc = "External repository name exposed via use_repo(linux_kernels, '<name>')."),
        "source": attr.label(mandatory = True, doc = "Anchor label inside a linux_source_repository (e.g. '@linux_6_12//:Makefile')."),
        "kernel_version": attr.string(mandatory = True, doc = "Upstream kernel version string (e.g. '6.12.123')."),
        "arch": attr.string(default = "x86_64", doc = "Target architecture ('x86_64', 'arm64', 'arm', 'riscv64')."),
        "srcarch": attr.string(default = "", doc = "Optional explicit Kbuild SRCARCH override."),
        "config_name": attr.string(default = "default", doc = "Primary config name (useful when attaching extra linux_kernels.config tags)."),
        "compiler": attr.string(default = "clang", values = ["clang", "gcc"], doc = "Compiler for the primary config."),
        "gcc": attr.label(doc = "GCC toolchain repository anchor (e.g. '@gcc_toolchain_x86_64_16_2_0//:BUILD.bazel') when compiler='gcc'."),
        "base_config": attr.string(default = "allnoconfig", doc = "Base Kconfig target ('allnoconfig', 'tinyconfig', 'defconfig', 'allyesconfig', 'allmodconfig', 'alldefconfig', '*_defconfig', or '')."),
        "base_config_file": attr.label(doc = "Optional explicit base .config file label."),
        "fragments": attr.label_list(default = [], doc = "Kconfig fragment labels (watched for automatic invalidation)."),
        "targets": attr.string_list(default = ["vmlinux", "modules", "bzImage"], doc = "Kbuild top-level targets to trace and build."),
        "variant": attr.string(default = "base", doc = "Config variant matching //config:variant flag value."),
        "stub_cc": attr.bool(default = True, doc = "Use fast stub-CC mode during Kbuild tracing (4x-40x faster, identical DAG)."),
        "split_kconfig": attr.bool(default = True, doc = "Enable fixdep-style CONFIG_GROUPS split-Kconfig for >99% incremental .o cache hits."),
    },
    doc = "Declares a reproducible, zero-checked-in-files Linux kernel repository.",
)

_config_tag = tag_class(
    attrs = {
        "kernel": attr.string(mandatory = True, doc = "Name of a linux_kernels.kernel declared in the same module."),
        "name": attr.string(mandatory = True, doc = "Unique config name within the kernel (e.g. 'gcc_base', 'clang_debug')."),
        "arch": attr.string(default = "", doc = "Optional arch override (defaults to parent kernel's arch)."),
        "srcarch": attr.string(default = "", doc = "Optional SRCARCH override."),
        "compiler": attr.string(default = "clang", values = ["clang", "gcc"], doc = "Compiler for this config."),
        "gcc": attr.label(doc = "GCC toolchain repository anchor when compiler='gcc'."),
        "base_config": attr.string(default = "", doc = "Optional base_config override."),
        "base_config_file": attr.label(doc = "Optional base .config file override."),
        "fragments": attr.label_list(default = [], doc = "Kconfig fragments for this config."),
        "targets": attr.string_list(default = [], doc = "Optional targets override (defaults to parent kernel's targets)."),
        "variant": attr.string(default = "base", doc = "Config variant matching //config:variant flag value."),
    },
    doc = "Attaches an additional compiler or config variant (merged via select()) to a linux_kernels.kernel.",
)

linux_kernels = module_extension(
    implementation = _linux_kernels_impl,
    tag_classes = {
        "kernel": _kernel_tag,
        "config": _config_tag,
    },
    doc = "Reproducible (reproducible = True) module extension generating static per-object Linux kernel Bazel graphs with zero checked-in rendered files.",
)
