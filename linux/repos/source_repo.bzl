"""Zero-shell repository rule for fetching, patching, and exposing Linux kernel sources."""

load("//linux/repos:apfs_collisions.bzl", "APFS_COLLISION_RESTORE", "build_archive_rename_map")
load("//linux/repos:catalog.bzl", "LINUX_CATALOG")

_RESERVED_MAKE_VARS = {
    "O": True,
    "M": True,
    "ARCH": True,
    "SRCARCH": True,
    "CC": True,
    "LD": True,
    "AS": True,
    "AR": True,
    "NM": True,
    "OBJCOPY": True,
    "OBJDUMP": True,
    "READELF": True,
    "STRIP": True,
    "LLVM": True,
    "HOSTCC": True,
    "HOSTCXX": True,
    "SHELL": True,
    "CONFIG_SHELL": True,
    "KBUILD_OUTPUT": True,
}


_L_RULES_CC_BIN = str(Label("@rules_cc//cc:cc_binary.bzl"))
_L_RULES_CC_LIB = str(Label("@rules_cc//cc:cc_library.bzl"))
_L_KCONFIG_GEN = str(Label("//linux/repos:kconfig_gen.bzl"))
_L_OPENSSL_CRYPTO = str(Label("@openssl//:crypto"))
_L_ELFUTILS_ELF = str(Label("@elfutils//:elf"))
_L_ZLIB = str(Label("@zlib//:zlib"))

_SOURCE_REPO_BUILD = """load("{RULES_CC_BIN}", "cc_binary")
load("{RULES_CC_LIB}", "cc_library")
load("{KCONFIG_GEN}", "linux_bison", "linux_bpf_helper_defs", "linux_flex")
load(
    ":file_lists.bzl",
    "ALL_FILES",
    "BPFTOOL_OPT_SRCS",
    "DTB_HEADERS",
    "HEADERS",
    "KCONFIG_FILES",
    "KCONFIG_HDRS",
    "LIBBPF_HDRS",
    "LIBBPF_SRCS",
    "TOOLS_UAPI_HDRS",
    "UAPI_FILES",
)

package(default_visibility = ["//visibility:public"])

# Export every source file as an individual Bazel target (precomputed once at fetch time — zero load-time globs!)
exports_files(ALL_FILES)

filegroup(
    name = "source",
    srcs = ALL_FILES,
)

filegroup(
    name = "headers",
    srcs = HEADERS,
)

filegroup(
    name = "dtb_headers",
    srcs = DTB_HEADERS,
)

filegroup(
    name = "kconfig_files",
    srcs = KCONFIG_FILES,
)

# ---------------------------------------------------------------------------
# Pure zero-shell source-built scripts/kconfig/conf using rules_flex & rules_bison
# ---------------------------------------------------------------------------
linux_flex(
    name = "kconfig_lexer_lex",
    src = "scripts/kconfig/lexer.l",
    out = "scripts/kconfig/lexer.lex.c",
    options = ["-L"],
)

linux_bison(
    name = "kconfig_parser_tab",
    src = "scripts/kconfig/parser.y",
    header_out = "scripts/kconfig/parser.tab.h",
    source_out = "scripts/kconfig/parser.tab.c",
    options = ["-t", "-l"],
)

cc_library(
    name = "kconfig_hdrs",
    hdrs = KCONFIG_HDRS + [":kconfig_parser_tab"],
    includes = [
        "scripts/include",
        "scripts/kconfig",
    ],
)

filegroup(
    name = "uapi_files",
    srcs = UAPI_FILES,
)

cc_binary(
    name = "unifdef",
    srcs = ["scripts/unifdef.c"],
    copts = [
        "-O2",
        "-Wno-unused-function",
        "-Wno-unused-parameter",
        "-Wno-sign-compare",
    ],
)

cc_binary(
    name = "sign_file",
    srcs = [
        "scripts/sign-file.c",
        "scripts/ssl-common.h",
    ],
    copts = [
        "-O2",
        "-Wno-unused-function",
        "-Wno-unused-parameter",
        "-Wno-deprecated-declarations",
    ],
    deps = ["{OPENSSL_CRYPTO}"],
)

cc_binary(
    name = "kconfig_conf",
    srcs = [
        "scripts/kconfig/conf.c",
        "scripts/kconfig/confdata.c",
        "scripts/kconfig/expr.c",
        "scripts/kconfig/menu.c",
        "scripts/kconfig/preprocess.c",
        "scripts/kconfig/symbol.c",
        "scripts/kconfig/util.c",
        ":kconfig_lexer_lex",
        ":kconfig_parser_tab",
    ],
    copts = [
        "-O2",
        "-Wno-unused-function",
        "-Wno-unused-parameter",
        "-Wno-sign-compare",
        "-Wno-deprecated-non-prototype",
        "-I$(BINDIR)/scripts/kconfig",
    ],
    deps = [":kconfig_hdrs"],
)

# ---------------------------------------------------------------------------
# 100% from-source in-tree libbpf + bootstrap bpftool (btf dump, gen skeleton)
# ---------------------------------------------------------------------------
linux_bpf_helper_defs(
    name = "bpf_helper_defs",
    bpf_uapi_h = "include/uapi/linux/bpf.h",
    out = "tools/lib/bpf/bpf_helper_defs.h",
    script = "scripts/bpf_doc.py",
)

cc_library(
    name = "tools_uapi_hdrs",
    hdrs = TOOLS_UAPI_HDRS,
    includes = [
        "tools/include",
        "tools/include/uapi",
    ],
)

cc_library(
    name = "libbpf_hdrs",
    hdrs = LIBBPF_HDRS + [":bpf_helper_defs"],
    include_prefix = "bpf",
    strip_include_prefix = "tools/lib/bpf",
)

cc_library(
    name = "libbpf",
    srcs = LIBBPF_SRCS,
    hdrs = LIBBPF_HDRS,
    copts = [
        "-O2",
        "-D_GNU_SOURCE",
        "-D__EXPORTED_HEADERS__",
        "-Wno-sign-compare",
        "-Wno-unused-parameter",
        "-Wno-unused-function",
        "-Wno-missing-field-initializers",
        "-Wno-deprecated-declarations",
    ],
    deps = [
        ":libbpf_hdrs",
        ":tools_uapi_hdrs",
        "{ELFUTILS_ELF}",
        "{ZLIB}",
    ],
)

cc_binary(
    name = "bpftool",
    srcs = [
        "tools/bpf/bpftool/btf.c",
        "tools/bpf/bpftool/common.c",
        "tools/bpf/bpftool/gen.c",
        "tools/bpf/bpftool/json_writer.c",
        "tools/bpf/bpftool/json_writer.h",
        "tools/bpf/bpftool/main.c",
        "tools/bpf/bpftool/main.h",
        "tools/bpf/bpftool/rules_linux_bpftool_cfg.h",
    ] + BPFTOOL_OPT_SRCS,
    copts = [
        "-O2",
        "-D_GNU_SOURCE",
        "-DBPFTOOL_BOOTSTRAP",
        "-include",
        "tools/bpf/bpftool/rules_linux_bpftool_cfg.h",
        "-D__EXPORTED_HEADERS__",
        "-Ikernel/bpf",
        "-Wno-unused-parameter",
        "-Wno-unused-function",
        "-Wno-missing-field-initializers",
        "-Wno-sign-compare",
        "-Wno-deprecated-declarations",
    ],
    deps = [
        ":libbpf",
        ":libbpf_hdrs",
        ":tools_uapi_hdrs",
        "{ELFUTILS_ELF}",
        "{OPENSSL_CRYPTO}",
        "{ZLIB}",
    ],
)
"""


_ROOT_EXCLUDED_FILES = {
    "BUILD": True,
    "BUILD.bazel": True,
    "WORKSPACE": True,
    "WORKSPACE.bazel": True,
    "REPO.bazel": True,
    "file_lists.bzl": True,
}

def _fmt_bzl_list(name, items):
    if not items:
        return name + " = []\n"
    return name + " = [\n" + "".join(['    "' + x + '",\n' for x in sorted(items)]) + "]\n"

def _write_precomputed_file_lists(repository_ctx):
    """Single fetch-time directory walk producing static file_lists.bzl (eliminates all 11 load-time globs)."""
    all_files = []
    headers = []
    dtb_headers = []
    kconfig_files = []
    uapi_files = []
    kconfig_hdrs = []
    tools_uapi_hdrs = []
    libbpf_hdrs = []
    libbpf_srcs = []
    bpftool_opt_srcs = []

    stack = [("", repository_ctx.path("."))]
    for _ in range(100000):
        if not stack:
            break
        rel_dir, cur = stack.pop()
        for child in cur.readdir():
            bn = child.basename
            rel = (rel_dir + "/" + bn) if rel_dir else bn
            if rel == ".git" or rel == "scripts/dtc/include-prefixes":
                continue
            if child.is_dir:
                stack.append((rel, child))
                continue
            if not rel_dir and bn in _ROOT_EXCLUDED_FILES:
                continue

            all_files.append(rel)

            is_arch = rel.startswith("arch/")
            is_scripts = rel.startswith("scripts/")
            is_tools = rel.startswith("tools/")
            is_samples = rel.startswith("samples/")
            is_docs = rel.startswith("Documentation/")

            # headers: **/*.{h,def,tbl}, arch/**/include/**, include/** (excluding tools/samples/Documentation)
            if not (is_tools or is_samples or is_docs):
                if (
                    bn.endswith(".h") or
                    bn.endswith(".def") or
                    bn.endswith(".tbl") or
                    rel.startswith("include/") or
                    (is_arch and "/include/" in rel)
                ):
                    headers.append(rel)

            # dtb_headers: include/dt-bindings/**, arch/**/boot/dts/**
            if rel.startswith("include/dt-bindings/") or (is_arch and "/boot/dts/" in rel):
                dtb_headers.append(rel)

            # kconfig_files: **/Kconfig*, Makefile, Kbuild, scripts/**, arch/**/configs/**, kernel/configs/**
            if (
                bn.startswith("Kconfig") or
                rel == "Makefile" or
                rel == "Kbuild" or
                is_scripts or
                (is_arch and "/configs/" in rel) or
                rel.startswith("kernel/configs/")
            ):
                kconfig_files.append(rel)

            # uapi_files
            if (
                rel == "Makefile" or
                rel == "Kbuild" or
                rel == "include/asm-generic/Kbuild" or
                rel == "include/linux/kconfig.h" or
                rel.startswith("include/uapi/") or
                is_scripts or
                (is_arch and (
                    bn.startswith("Makefile") or
                    bn.startswith("Kbuild") or
                    "/include/uapi/" in rel or
                    "/entry/syscalls/" in rel or
                    (rel_dir.endswith("/tools") and (bn.startswith("syscall") or bn == "Makefile")) or
                    rel.endswith("/kernel/Makefile.syscalls")
                ))
            ):
                uapi_files.append(rel)

            # kconfig_hdrs: scripts/kconfig/*.h, scripts/include/*.h
            if bn.endswith(".h") and (rel_dir == "scripts/kconfig" or rel_dir == "scripts/include"):
                kconfig_hdrs.append(rel)

            # tools_uapi_hdrs: tools/include/**/*.h, tools/arch/**/include/**/*.h
            if bn.endswith(".h") and (rel.startswith("tools/include/") or (rel.startswith("tools/arch/") and "/include/" in rel)):
                tools_uapi_hdrs.append(rel)

            # libbpf_hdrs / libbpf_srcs: tools/lib/bpf/*.{h,c}
            if rel_dir == "tools/lib/bpf":
                if bn.endswith(".h"):
                    libbpf_hdrs.append(rel)
                elif bn.endswith(".c"):
                    libbpf_srcs.append(rel)

            # bpftool optional sources
            if rel == "tools/bpf/bpftool/sign.c" or rel == "kernel/bpf/disasm.h":
                bpftool_opt_srcs.append(rel)

    content = (
        '"""Precomputed static source file lists generated once at fetch time (zero load-time globs)."""\n\n' +
        _fmt_bzl_list("ALL_FILES", all_files) + "\n" +
        _fmt_bzl_list("HEADERS", headers) + "\n" +
        _fmt_bzl_list("DTB_HEADERS", dtb_headers) + "\n" +
        _fmt_bzl_list("KCONFIG_FILES", kconfig_files) + "\n" +
        _fmt_bzl_list("UAPI_FILES", uapi_files) + "\n" +
        _fmt_bzl_list("KCONFIG_HDRS", kconfig_hdrs) + "\n" +
        _fmt_bzl_list("TOOLS_UAPI_HDRS", tools_uapi_hdrs) + "\n" +
        _fmt_bzl_list("LIBBPF_HDRS", libbpf_hdrs) + "\n" +
        _fmt_bzl_list("LIBBPF_SRCS", libbpf_srcs) + "\n" +
        _fmt_bzl_list("BPFTOOL_OPT_SRCS", bpftool_opt_srcs)
    )
    repository_ctx.file("file_lists.bzl", content, executable = False)

def _relocate_tools_build_markers(repository_ctx):
    """Relocates tools/**/Build -> Build.linux-bzl so macOS APFS / Windows never treat them as Bazel BUILD files."""
    tools_root = repository_ctx.path("tools")
    if not tools_root.exists:
        return
    stack = [("tools", tools_root)]
    for _ in range(100000):
        if not stack:
            break
        rel_dir, cur = stack.pop()
        for child in cur.readdir():
            child_rel = rel_dir + "/" + child.basename
            if child.is_dir:
                stack.append((child_rel, child))
            elif child.basename == "Build":
                content = repository_ctx.read(child_rel)
                repository_ctx.file(rel_dir + "/Build.linux-bzl", content, executable = False)
                repository_ctx.delete(child_rel)

    mk_build = "tools/build/Makefile.build"
    if repository_ctx.path(mk_build).exists:
        txt = repository_ctx.read(mk_build)
        needle = "build-file := $(dir)/Build"
        if needle in txt:
            txt = txt.replace(
                needle,
                "build-file := $(if $(wildcard $(dir)/Build),$(dir)/Build,$(dir)/Build.linux-bzl)",
                1,
            )
            repository_ctx.file(mk_build, txt, executable = False)

def _linux_source_repository_impl(repository_ctx):
    version = repository_ctx.attr.version
    urls = list(repository_ctx.attr.urls)
    integrity = repository_ctx.attr.integrity
    strip_prefix = repository_ctx.attr.strip_prefix

    if not urls:
        if version not in LINUX_CATALOG:
            fail("Unknown catalog Linux version '{}'. Provide explicit urls and integrity, or use one of: {}".format(
                version,
                ", ".join(sorted(LINUX_CATALOG.keys())),
            ))
        entry = LINUX_CATALOG[version]
        urls = list(entry.urls)
        if not integrity:
            integrity = entry.integrity
        if not strip_prefix:
            strip_prefix = entry.strip_prefix
    elif not integrity:
        fail("linux_source_repository: 'integrity' (SHA-256 SRI) is required when explicit 'urls' are given.")

    case_safe_mode = repository_ctx.attr.case_safe_mode
    is_macos = "mac" in repository_ctx.os.name.lower() or "darwin" in repository_ctx.os.name.lower()
    use_case_safe = (case_safe_mode == "always") or (case_safe_mode == "auto" and is_macos)

    rename_files = build_archive_rename_map(strip_prefix) if use_case_safe else {}

    repository_ctx.download_and_extract(
        url = urls,
        integrity = integrity,
        stripPrefix = strip_prefix,
        rename_files = rename_files,
    )

    for p in repository_ctx.attr.patches:
        repository_ctx.patch(p, strip = repository_ctx.attr.patch_strip)

    # Relocate tools/**/Build unconditionally for cross-OS macOS APFS & Windows Bazel package hygiene
    _relocate_tools_build_markers(repository_ctx)

    # Apply optional in-tree vendor overlays (stripping exact BUILD/BUILD.bazel & rejecting case-only markers!)
    for dest_dir, marker_label in repository_ctx.attr.source_overlays.items():
        marker_path = repository_ctx.path(marker_label)
        src_root = marker_path.dirname
        stack = [("", src_root)]
        for _ in range(100000):
            if not stack:
                break
            rel_prefix, cur_dir = stack.pop()
            for child in cur_dir.readdir():
                bn = child.basename
                child_rel = (rel_prefix + "/" + bn) if rel_prefix else bn
                if child.is_dir:
                    if bn != ".git":
                        stack.append((child_rel, child))
                else:
                    if bn in ("BUILD", "BUILD.bazel"):
                        continue
                    if bn.lower() in ("build", "build.bazel"):
                        fail(
                            "linux_source_repository '{}': source_overlay '{}' contains case-colliding Bazel package marker '{}' (would break macOS/Windows globs)".format(
                                repository_ctx.name,
                                dest_dir,
                                child_rel,
                            ),
                        )
                    repository_ctx.symlink(child, dest_dir.rstrip("/") + "/" + child_rel)

    # Optional vendor Kconfig roots -> append `source "..."` into root Kconfig
    if repository_ctx.attr.module_kconfig_roots:
        kc_txt = repository_ctx.read("Kconfig")
        add_lines = ["", "# Vendor Kconfig roots injected by rules_linux"]
        for kr in repository_ctx.attr.module_kconfig_roots:
            add_lines.append('source "{}"'.format(kr.lstrip("/")))
        repository_ctx.file("Kconfig", kc_txt + "\n".join(add_lines) + "\n", executable = False)

    # Optional vendor Kbuild roots & make vars -> append into drivers/Makefile + top Makefile
    if repository_ctx.attr.module_make_vars:
        mk_lines = ["", "# Vendor make variables injected by rules_linux"]
        for k, v in sorted(repository_ctx.attr.module_make_vars.items()):
            if k in _RESERVED_MAKE_VARS:
                fail("linux_source_repository '{}': module_make_vars cannot override reserved Kbuild variable '{}'".format(
                    repository_ctx.name,
                    k,
                ))
            mk_lines.append("export {} := {}".format(k, v))
        mk_txt = repository_ctx.read("Makefile")
        repository_ctx.file("Makefile", mk_txt + "\n".join(mk_lines) + "\n", executable = False)

    if repository_ctx.attr.module_kbuild_roots:
        kb_lines = ["", "# Vendor Kbuild module roots injected by rules_linux"]
        for kdir, guard in sorted(repository_ctx.attr.module_kbuild_roots.items()):
            dclean = kdir.strip("/") + "/"
            if guard:
                g = guard if guard.startswith("CONFIG_") else ("CONFIG_" + guard)
                kb_lines.append("obj-$({}) += {}".format(g, dclean))
            else:
                kb_lines.append("obj-m += {}".format(dclean))
        kb_txt = repository_ctx.read("Kbuild")
        repository_ctx.file("Kbuild", kb_txt + "\n".join(kb_lines) + "\n", executable = False)

    # Verify Makefile version matches requested version
    makefile = repository_ctx.read("Makefile")
    ver_parts = {}
    for line in makefile.splitlines()[:20]:
        for key in ("VERSION", "PATCHLEVEL", "SUBLEVEL"):
            if line.startswith(key + " ="):
                ver_parts[key] = line.split("=", 1)[1].strip()
    if ver_parts.get("VERSION") and ver_parts.get("PATCHLEVEL") and ver_parts.get("SUBLEVEL"):
        detected = "{}.{}.{}".format(ver_parts["VERSION"], ver_parts["PATCHLEVEL"], ver_parts["SUBLEVEL"])
        if version and detected != version and not version.startswith(detected + "-"):
            fail("linux_source_repository: declared version '{}' does not match Makefile version '{}'".format(
                version,
                detected,
            ))

    # Write case-safe metadata file consumed by rules/exporter
    case_map_lines = [
        'LINUX_VERSION = "{}"'.format(version),
        "CASE_SAFE_ENABLED = {}".format("True" if use_case_safe else "False"),
        "CASE_RENAME_RESTORE = {" if use_case_safe else "CASE_RENAME_RESTORE = {}",
    ]
    if use_case_safe:
        for renamed, canon in sorted(APFS_COLLISION_RESTORE.items()):
            case_map_lines.append('    "{}": "{}",'.format(renamed, canon))
        case_map_lines.append("}")
    repository_ctx.file("metadata.bzl", "\n".join(case_map_lines) + "\n")
    repository_ctx.file(
        "tools/bpf/bpftool/rules_linux_bpftool_cfg.h",
        '#define PACKAGE "bpftool"\n#define BPFTOOL_VERSION "7.5.0"\n',
        executable = False,
    )
    _write_precomputed_file_lists(repository_ctx)
    repository_ctx.file(
        "BUILD.bazel",
        _SOURCE_REPO_BUILD.format(
            RULES_CC_BIN = _L_RULES_CC_BIN,
            RULES_CC_LIB = _L_RULES_CC_LIB,
            KCONFIG_GEN = _L_KCONFIG_GEN,
            OPENSSL_CRYPTO = _L_OPENSSL_CRYPTO,
            ELFUTILS_ELF = _L_ELFUTILS_ELF,
            ZLIB = _L_ZLIB,
        ),
    )

linux_source_repository = repository_rule(
    implementation = _linux_source_repository_impl,
    attrs = {
        "version": attr.string(mandatory = True, doc = "Exact upstream Linux version (e.g. '6.12.123', '6.18.69')."),
        "urls": attr.string_list(default = [], doc = "Optional explicit source archive URLs."),
        "integrity": attr.string(default = "", doc = "SHA-256 SRI digest (required with explicit urls)."),
        "strip_prefix": attr.string(default = "", doc = "Archive strip prefix override."),
        "patches": attr.label_list(default = [], allow_files = True, doc = "Deterministic patch files applied in order."),
        "patch_strip": attr.int(default = 1, doc = "Patch -p strip level."),
        "source_overlays": attr.string_keyed_label_dict(
            default = {},
            allow_files = True,
            doc = "In-tree destination directory -> marker file inside an external vendor driver repository.",
        ),
        "module_kbuild_roots": attr.string_dict(
            default = {},
            doc = "Vendor Kbuild subdirectory -> optional CONFIG_* guard symbol (e.g. {'drivers/vendor/foo': 'CONFIG_VENDOR_FOO'}).",
        ),
        "module_kconfig_roots": attr.string_list(
            default = [],
            doc = "Relative paths to vendor Kconfig files sourced from the root Kconfig.",
        ),
        "module_make_vars": attr.string_dict(
            default = {},
            doc = "Non-reserved vendor Make variables exported into the top-level Makefile.",
        ),
        "case_safe_mode": attr.string(
            default = "auto",
            values = ["auto", "always", "off"],
            doc = "macOS APFS 13-pair case-collision renaming mode.",
        ),
    },
    doc = "Fetches and exposes an upstream Linux kernel source archive with zero-shell kconfig_conf, bpftool, tools/**/Build relocation, and APFS safety.",
)
