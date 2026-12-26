"""Zero-shell repository rule for fetching, patching, and exposing Linux kernel sources."""

load("//linux/repos:apfs_collisions.bzl", "APFS_COLLISION_RESTORE", "build_archive_rename_map")
load("//linux/repos:catalog.bzl", "LINUX_CATALOG")

_SOURCE_REPO_BUILD = """load("@rules_cc//cc:cc_binary.bzl", "cc_binary")
load("@rules_cc//cc:cc_library.bzl", "cc_library")
load("@rules_linux//linux/repos:kconfig_gen.bzl", "linux_bison", "linux_flex")

package(default_visibility = ["//visibility:public"])

# Export every source file as an individual Bazel target (enabling exact per-object deps)
exports_files(
    glob(
        ["**"],
        exclude = [
            "BUILD.bazel",
            "WORKSPACE",
            "WORKSPACE.bazel",
            "REPO.bazel",
            "scripts/dtc/include-prefixes/**",
            ".git/**",
        ],
        exclude_directories = 1,
    ),
)

filegroup(
    name = "source",
    srcs = glob(
        ["**"],
        exclude = [
            "BUILD.bazel",
            "WORKSPACE",
            "WORKSPACE.bazel",
            "REPO.bazel",
            "scripts/dtc/include-prefixes/**",
            ".git/**",
        ],
        exclude_directories = 1,
    ),
)

filegroup(
    name = "headers",
    srcs = glob(
        [
            "**/*.h",
            "**/*.def",
            "**/*.tbl",
            "arch/**/include/**",
            "include/**",
        ],
        exclude = [
            "scripts/dtc/include-prefixes/**",
            "tools/**",
            "samples/**",
            "Documentation/**",
        ],
        exclude_directories = 1,
    ),
)

filegroup(
    name = "kconfig_files",
    srcs = glob(
        [
            "**/Kconfig*",
            "Makefile",
            "Kbuild",
            "scripts/Kconfig.include",
            "scripts/*-version.sh",
            "scripts/pahole-version.sh",
            "scripts/rustc-version.sh",
            "scripts/rustc-llvm-version.sh",
            "scripts/rust_is_available*.sh",
            "scripts/**",
            "arch/**/configs/**",
            "kernel/configs/**",
        ],
        allow_empty = True,
        exclude = ["scripts/dtc/include-prefixes/**"],
        exclude_directories = 1,
    ),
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
    hdrs = glob(
        [
            "scripts/kconfig/*.h",
            "scripts/include/*.h",
        ],
        allow_empty = True,
    ) + [":kconfig_parser_tab"],
    includes = [
        "scripts/include",
        "scripts/kconfig",
    ],
)


filegroup(
    name = "uapi_files",
    srcs = glob(
        [
            "Makefile",
            "Kbuild",
            "include/uapi/**",
            "include/asm-generic/Kbuild",
            "include/linux/kconfig.h",
            "arch/**/Makefile*",
            "arch/**/Kbuild*",
            "arch/**/include/uapi/**",
            "arch/**/entry/syscalls/**",
            "arch/**/tools/syscall*",
            "arch/**/tools/Makefile",
            "arch/**/kernel/Makefile.syscalls",
            "scripts/**",
        ],
        allow_empty = True,
        exclude = ["scripts/dtc/include-prefixes/**"],
        exclude_directories = 1,
    ),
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
    deps = ["@openssl//:crypto"],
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
"""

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

    # Apply optional in-tree vendor overlays
    for dest_dir, marker_label in repository_ctx.attr.source_overlays.items():
        marker_path = repository_ctx.path(marker_label)
        src_root = marker_path.dirname
        # Recursively symlink files from src_root into dest_dir using pure Starlark worklist
        stack = [("", src_root)]
        for _ in range(100000):
            if not stack:
                break
            rel_prefix, cur_dir = stack.pop()
            for child in cur_dir.readdir():
                child_rel = (rel_prefix + "/" + child.basename) if rel_prefix else child.basename
                if child.is_dir:
                    if child.basename != ".git":
                        stack.append((child_rel, child))
                else:
                    repository_ctx.symlink(child, dest_dir.rstrip("/") + "/" + child_rel)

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
    repository_ctx.file("BUILD.bazel", _SOURCE_REPO_BUILD)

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
        "case_safe_mode": attr.string(
            default = "auto",
            values = ["auto", "always", "off"],
            doc = "macOS APFS 13-pair case-collision renaming mode.",
        ),
    },
    doc = "Fetches and exposes an upstream Linux kernel source archive with zero-shell kconfig_conf and APFS safety.",
)
