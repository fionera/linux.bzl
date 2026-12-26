"""Zero-shell repository rule provisioning Rust standard library source (RUST_LIB_SRC) for Rust-for-Linux."""

_RUST_SRC_CATALOG = {
    "1.88.0": struct(
        urls = ["https://static.rust-lang.org/dist/rust-src-1.88.0.tar.xz"],
        integrity = "sha256-1udGLlteU73lFdiEb/3U2iRreboteyhyoztGzBLPdsc=",
        strip_prefix = "rust-src-1.88.0/rust-src/lib/rustlib/src/rust/library",
    ),
}

_RUST_SRC_BUILD = """package(default_visibility = ["//visibility:public"])

exports_files(["core/src/lib.rs"])

filegroup(
    name = "library",
    srcs = glob(
        ["**"],
        exclude = [
            "BUILD.bazel",
            "WORKSPACE",
            "REPO.bazel",
            "**/*.py",
        ],
        exclude_directories = 1,
    ),
)
"""

def _linux_rust_src_repository_impl(repository_ctx):
    version = repository_ctx.attr.version
    urls = list(repository_ctx.attr.urls)
    integrity = repository_ctx.attr.integrity
    strip_prefix = repository_ctx.attr.strip_prefix

    if not urls:
        if version not in _RUST_SRC_CATALOG:
            fail("Unknown catalog rust-src version '{}'. Provide explicit urls & integrity, or use one of: {}".format(
                version,
                ", ".join(sorted(_RUST_SRC_CATALOG.keys())),
            ))
        entry = _RUST_SRC_CATALOG[version]
        urls = list(entry.urls)
        if not integrity:
            integrity = entry.integrity
        if not strip_prefix:
            strip_prefix = entry.strip_prefix
    elif not integrity:
        fail("linux_rust_src_repository: 'integrity' (SHA-256 SRI) is required when explicit 'urls' are given.")

    repository_ctx.download_and_extract(
        url = urls,
        integrity = integrity,
        stripPrefix = strip_prefix,
    )
    repository_ctx.file("BUILD.bazel", _RUST_SRC_BUILD)

linux_rust_src_repository = repository_rule(
    implementation = _linux_rust_src_repository_impl,
    attrs = {
        "version": attr.string(default = "1.88.0"),
        "urls": attr.string_list(default = []),
        "integrity": attr.string(default = ""),
        "strip_prefix": attr.string(default = ""),
    },
    doc = "Fetches Rust stdlib sources (RUST_LIB_SRC) for freestanding Rust-for-Linux core/alloc builds.",
)
