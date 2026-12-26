"""Zero-shell repository rule building GNU bc 1.08.2 from source."""

_BC_CONFIG_H = """#ifndef RULES_LINUX_BC_CONFIG_H
#define RULES_LINUX_BC_CONFIG_H

#define PACKAGE "bc"
#define PACKAGE_NAME "bc"
#define PACKAGE_STRING "bc 1.08.2"
#define PACKAGE_TARNAME "bc"
#define PACKAGE_VERSION "1.08.2"
#define VERSION "1.08.2"
#define BC_COPYRIGHT "Copyright 1991-1994, 1997, 1998, 2000, 2004, 2006, 2008, 2012-2017, 2024 Free Software Foundation, Inc."
#define DC_COPYRIGHT BC_COPYRIGHT

#define HAVE_ERRNO_H 1
#define HAVE_FSTAT 1
#define HAVE_INTTYPES_H 1
#define HAVE_ISGRAPH 1
#define HAVE_LIMITS_H 1
#define HAVE_MEMORY_H 1
#define HAVE_SETVBUF 1
#define HAVE_STDARG_H 1
#define HAVE_STDDEF_H 1
#define HAVE_STDINT_H 1
#define HAVE_STDLIB_H 1
#define HAVE_STRINGS_H 1
#define HAVE_STRING_H 1
#define HAVE_STRTOL 1
#define HAVE_SYS_STAT_H 1
#define HAVE_SYS_TYPES_H 1
#define HAVE_UNISTD_H 1
#define HAVE_VPRINTF 1
#define STDC_HEADERS 1
#define YYTEXT_POINTER 1

#endif
"""

_BC_BUILD = """load("@rules_cc//cc:cc_binary.bzl", "cc_binary")
load("@rules_cc//cc:cc_library.bzl", "cc_library")

package(default_visibility = ["//visibility:public"])

cc_library(
    name = "libbc",
    srcs = [
        "lib/getopt.c",
        "lib/getopt1.c",
        "lib/number.c",
    ],
    hdrs = [
        "config.h",
        "h/getopt.h",
        "h/number.h",
    ],
    copts = [
        "-O2",
        "-Wno-everything",
    ],
    includes = [
        ".",
        "h",
    ],
    local_defines = ["HAVE_CONFIG_H"],
)

cc_binary(
    name = "bc",
    srcs = [
        "bc/bc.c",
        "bc/bc.h",
        "bc/bcdefs.h",
        "bc/const.h",
        "bc/execute.c",
        "bc/global.c",
        "bc/global.h",
        "bc/libmath.h",
        "bc/load.c",
        "bc/main.c",
        "bc/proto.h",
        "bc/scan.c",
        "bc/storage.c",
        "bc/util.c",
        "bc/warranty.c",
    ],
    copts = [
        "-O2",
        "-Wno-everything",
    ],
    includes = [
        ".",
        "bc",
        "h",
    ],
    local_defines = ["HAVE_CONFIG_H"],
    deps = [":libbc"],
)
"""

def _gnu_bc_repository_impl(repository_ctx):
    repository_ctx.download_and_extract(
        url = [
            "https://ftp.gnu.org/gnu/bc/bc-1.08.2.tar.gz",
            "https://ftpmirror.gnu.org/gnu/bc/bc-1.08.2.tar.gz",
        ],
        integrity = "sha256-rkcP7EKXdWU+BCAV7cko0HyMOy/Fl2UXKjMNPYd4X4Y=",
        stripPrefix = "bc-1.08.2",
    )
    repository_ctx.file("config.h", _BC_CONFIG_H)
    repository_ctx.file("BUILD.bazel", _BC_BUILD)

gnu_bc_repository = repository_rule(
    implementation = _gnu_bc_repository_impl,
    doc = "Builds GNU bc 1.08.2 from source with zero shell/genrule/CopyFile actions.",
)
