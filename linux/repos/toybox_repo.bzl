"""Zero-shell repository rule building Toybox 0.8.12 dynamically for hermeticbuild/llvm."""

_BCR_GEN_FILES = {
    "generated/config.h": "sha256-rC1ADBHw3iemIEy4KSrjbvMh9jyO4VudxKQG75Li19w=",
    "generated/flags.h": "sha256-KmHBfs6RFPxNAjbJUbO4kcG57Pncr/JbBFCrFLkW2So=",
    "generated/globals.h": "sha256-XuIeFx7HIH+ZGOxQOE23Rc6KxBfNQVjW3JHNl6l4VyA=",
    "generated/help.h": "sha256-RTtynG4VvUiLJDMvcWzjqJo0U5Axc40X6EKqK7Onuvk=",
    "generated/newtoys.h": "sha256-TSABGcfOg4NzTa+1L34yV4Vy2jJkkwSzPNqtY/4dhmY=",
    "generated/tags.h": "sha256-ef75htyDDSTmt6hkfY3G5GpJ25qmLON3LCO1haaAWwA=",
    "generated/zhelp.h": "sha256-J5GcMw7Mj2cpaZiX2kjIizDoBn50je7AIGossY7kQ7g=",
}

_STUB_CRYPT_C = """#include <stddef.h>
char *crypt(const char *key, const char *salt) {
    (void)key;
    (void)salt;
    return NULL;
}
"""

_TOYBOX_BUILD = """load("@rules_cc//cc:cc_binary.bzl", "cc_binary")
load("@rules_cc//cc:cc_library.bzl", "cc_library")

package(default_visibility = ["//visibility:public"])

COPTS = [
    "-O2",
    "-std=gnu11",
    "-Wno-everything",
    "-include",
    "toybox_ver.h",
]

cc_library(
    name = "generated_lib",
    hdrs = glob(["generated/*.h"]) + ["toybox_ver.h"],
    includes = ["."],
)

cc_library(
    name = "helper_lib",
    srcs = glob(["lib/*.c"]),
    hdrs = glob(["lib/*.h"]) + ["toys.h"],
    copts = COPTS,
    deps = [":generated_lib"],
)

cc_library(
    name = "toys_lib",
    srcs = glob(
        include = [
            "toys/lsb/*.c",
            "toys/net/*.c",
            "toys/other/*.c",
            "toys/pending/*.c",
            "toys/posix/*.c",
        ],
        exclude = [
            "toys/lsb/passwd.c",
            "toys/other/chcon.c",
            "toys/pending/git*.c",
        ],
    ) + ["stub_crypt.c"],
    copts = COPTS,
    textual_hdrs = ["toys.h"],
    deps = [
        ":generated_lib",
        ":helper_lib",
    ],
)

cc_binary(
    name = "toybox",
    srcs = ["main.c"],
    copts = COPTS,
    linkopts = [
        "-Wl,--gc-sections",
        "-Wl,--as-needed",
        "-lm",
        "-lutil",
        "-lresolv",
    ],
    deps = [":toys_lib"],
)
"""

def _toybox_repository_impl(repository_ctx):
    repository_ctx.download_and_extract(
        url = ["https://github.com/landley/toybox/archive/refs/tags/0.8.12.tar.gz"],
        integrity = "sha256-PFKdk5I93mfQSOe8vV0bwN0a0JNiJp4kFfXy6qs0m1s=",
        stripPrefix = "toybox-0.8.12",
    )
    for rel, sri in _BCR_GEN_FILES.items():
        repository_ctx.download(
            url = ["https://bcr.bazel.build/modules/toybox/0.8.12.bcr.1/overlay/" + rel],
            output = rel,
            integrity = sri,
        )
    repository_ctx.file("toybox_ver.h", '#define TOYBOX_VERSION "0.8.12"\n')
    repository_ctx.file("stub_crypt.c", _STUB_CRYPT_C)
    repository_ctx.file("BUILD.bazel", _TOYBOX_BUILD)

toybox_repository = repository_rule(
    implementation = _toybox_repository_impl,
    doc = "Builds Toybox 0.8.12 dynamically with zero shell/genrule actions on hermeticbuild/llvm.",
)
