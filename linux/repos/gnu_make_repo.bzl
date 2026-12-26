"""Zero-shell repository rule building instrumented GNU Make 4.4.1 from source."""

_GNU_MAKE_CONFIG_H = """#ifndef RULES_LINUX_MAKE_CONFIG_H
#define RULES_LINUX_MAKE_CONFIG_H

#define PACKAGE "make"
#define PACKAGE_BUGREPORT "bug-make@gnu.org"
#define PACKAGE_NAME "GNU Make"
#define PACKAGE_STRING "GNU Make 4.4.1"
#define PACKAGE_TARNAME "make"
#define PACKAGE_URL "https://www.gnu.org/software/make/"
#define PACKAGE_VERSION "4.4.1"
#define VERSION "4.4.1"

#define MAKE_HOST "x86_64-pc-linux-gnu"
#define MAKE_JOBSERVER 1
#define MAKE_SYMLINKS 1
#define SCCS_GET "get"
#define FILE_TIMESTAMP_HI_RES 1
#define ST_MTIM_NSEC st_mtim.tv_nsec

#define HAVE_ALLOCA 1
#define HAVE_ALLOCA_H 1
#define HAVE_ATEXIT 1
#define HAVE_CLOCK_GETTIME 1
#define HAVE_DECL_BSD_SIGNAL 0
#define HAVE_DECL_DLERROR 1
#define HAVE_DECL_DLOPEN 1
#define HAVE_DECL_DLSYM 1
#define HAVE_DECL_GETLOADAVG 1
#define HAVE_DECL_SYS_SIGLIST 0
#define HAVE_DECL__SYS_SIGLIST 0
#define HAVE_DECL___SYS_SIGLIST 0
#define HAVE_DIRENT_H 1
#define HAVE_DUP 1
#define HAVE_DUP2 1
#define HAVE_FCNTL_H 1
#define HAVE_FDOPEN 1
#define HAVE_FILENO 1
#define HAVE_FORK 1
#define HAVE_GETCWD 1
#define HAVE_GETGROUPS 1
#define HAVE_GETRLIMIT 1
#define HAVE_GETTIMEOFDAY 1
#define HAVE_INTTYPES_H 1
#define HAVE_ISATTY 1
#define HAVE_LIMITS_H 1
#define HAVE_LSTAT 1
#define HAVE_MEMORY_H 1
#define HAVE_MKFIFO 1
#define HAVE_MKSTEMP 1
#define HAVE_MKTEMP 1
#define HAVE_PIPE 1
#define HAVE_POSIX_SPAWN 1
#define HAVE_POSIX_SPAWNATTR_SETSIGMASK 1
#define HAVE_PSELECT 1
#define HAVE_READLINK 1
#define HAVE_REALPATH 1
#define HAVE_SA_RESTART 1
#define HAVE_SETEGID 1
#define HAVE_SETEUID 1
#define HAVE_SETLINEBUF 1
#define HAVE_SETREGID 1
#define HAVE_SETREUID 1
#define HAVE_SETRLIMIT 1
#define HAVE_SETVBUF 1
#define HAVE_SIGACTION 1
#define HAVE_SIGSETMASK 1
#define HAVE_SPAWN_H 1
#define HAVE_STDINT_H 1
#define HAVE_STDLIB_H 1
#define HAVE_STPCPY 1
#define HAVE_STRCASECMP 1
#define HAVE_STRCOLL 1
#define HAVE_STRDUP 1
#define HAVE_STRERROR 1
#define HAVE_STRINGS_H 1
#define HAVE_STRING_H 1
#define HAVE_STRNCASECMP 1
#define HAVE_STRNDUP 1
#define HAVE_STRSIGNAL 1
#define HAVE_STRTOLL 1
#define HAVE_SYS_FILE_H 1
#define HAVE_SYS_PARAM_H 1
#define HAVE_SYS_RESOURCE_H 1
#define HAVE_SYS_SELECT_H 1
#define HAVE_SYS_STAT_H 1
#define HAVE_SYS_TIMEB_H 1
#define HAVE_SYS_TIME_H 1
#define HAVE_SYS_TYPES_H 1
#define HAVE_SYS_WAIT_H 1
#define HAVE_TTYNAME 1
#define HAVE_UINTMAX_T 1
#define HAVE_UMASK 1
#define HAVE_UNISTD_H 1
#define HAVE_VFORK 1
#define HAVE_WAIT3 1
#define HAVE_WAITPID 1
#define HAVE_WORKING_FORK 1
#define HAVE_WORKING_VFORK 1
#define STDC_HEADERS 1
#define HAVE_STRUCT_DIRENT_D_TYPE 1
#define HAVE_MEMPCPY 1
#define HAVE_MEMRCHR 1
#define HAVE_SNPRINTF 1

#if defined(__APPLE__)
#undef HAVE_MEMPCPY
#undef HAVE_MEMRCHR
#undef ST_MTIM_NSEC
#define ST_MTIM_NSEC st_mtimespec.tv_nsec
#define HAVE_SYS_LOADAVG_H 0
#else
#define HAVE_PSELECT 1
#define HAVE_STRCHRNUL 1
#define HAVE_PIPE2 1
#endif


#include <stdbool.h>
#include <stddef.h>
#define _GL_ATTRIBUTE_MALLOC
#define _GL_ATTRIBUTE_DEALLOC_FREE
#define _GL_ATTRIBUTE_DEALLOC(f, i)
#define _GL_ATTRIBUTE_PURE
#define _GL_ATTRIBUTE_RETURNS_NONNULL
#define _GL_INLINE static inline
#define _GL_EXTERN_INLINE static inline
#define _GL_INLINE_HEADER_BEGIN
#define _GL_INLINE_HEADER_END
#define _GL_ARG_NONNULL(params)
#define _GL_UNUSED
#define HAVE_STDBOOL_H 1
#define HAVE__BOOL 1
#define _Noreturn __attribute__((__noreturn__))
#define HAVE_STRTOULL 1
#define HAVE_STRTOUMAX 1
#define HAVE_STDARG_H 1
#define HAVE_VPRINTF 1
#define HAVE_GETOPT_LONG 1
#define LOCALEDIR_DEFINED 1
#define PATH_SEPARATOR_CHAR ':'
#define INCLUDEDIR "/nonexistent/include"
#define LIBDIR "/nonexistent/lib"
#define LOCALEDIR "/nonexistent/locale"

#endif
"""

_GNU_MAKE_BUILD = """load("@rules_cc//cc:cc_binary.bzl", "cc_binary")
load("@rules_cc//cc:cc_library.bzl", "cc_library")

package(default_visibility = ["//visibility:public"])

cc_library(
    name = "gnu_lib",
    srcs = [
        "lib/concat-filename.c",
        "lib/findprog-in.c",
        "lib/fnmatch.c",
        "lib/glob.c",
    ],
    hdrs = glob([
        "lib/*.h",
        "src/*.h",
    ]),
    copts = [
        "-O2",
        "-Wno-everything",
    ],
    includes = [
        "lib",
        "src",
    ],
    local_defines = [
        "HAVE_CONFIG_H",
        "_GNU_SOURCE",
    ],
)

cc_binary(
    name = "make",
    srcs = [
        "src/ar.c",
        "src/arscan.c",
        "src/commands.c",
        "src/default.c",
        "src/dir.c",
        "src/expand.c",
        "src/file.c",
        "src/function.c",
        "src/getopt.c",
        "src/getopt1.c",
        "src/guile.c",
        "src/hash.c",
        "src/implicit.c",
        "src/job.c",
        "src/load.c",
        "src/loadapi.c",
        "src/main.c",
        "src/misc.c",
        "src/output.c",
        "src/posixos.c",
        "src/read.c",
        "src/remake.c",
        "src/remote-stub.c",
        "src/rule.c",
        "src/shuffle.c",
        "src/signame.c",
        "src/strcache.c",
        "src/variable.c",
        "src/version.c",
        "src/vpath.c",
    ],
    copts = [
        "-O2",
        "-Wno-everything",
    ],
    includes = [
        "lib",
        "src",
    ],
    local_defines = [
        "HAVE_CONFIG_H",
        "_GNU_SOURCE",
    ],
    deps = [":gnu_lib"],
)
"""

def _gnu_make_repository_impl(repository_ctx):
    repository_ctx.download_and_extract(
        url = [
            "https://ftp.gnu.org/gnu/make/make-4.4.1.tar.gz",
            "https://ftpmirror.gnu.org/gnu/make/make-4.4.1.tar.gz",
        ],
        integrity = "sha256-3Rb7HWe/q3mnL16DkHNcSePo5wtJRaFasfgd23hlj7M=",
        stripPrefix = "make-4.4.1",
    )
    repository_ctx.patch(repository_ctx.attr._patch, strip = 1)
    repository_ctx.file("src/config.h", _GNU_MAKE_CONFIG_H)
    repository_ctx.file("BUILD.bazel", _GNU_MAKE_BUILD)

gnu_make_repository = repository_rule(
    implementation = _gnu_make_repository_impl,
    attrs = {
        "_patch": attr.label(default = "//linux/tools:gnu_make_graph_trace.patch"),
    },
    doc = "Builds instrumented GNU Make 4.4.1 from source with zero shell/genrule actions.",
)
