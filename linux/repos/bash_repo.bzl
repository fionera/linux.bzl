"""Zero-shell repository rule building GNU Bash 5.3 from source (0 genrule, 0 ncurses, 0 run_shell)."""

_BASH_CONFIG_H = """#ifndef RULES_LINUX_BASH_CONFIG_H
#define RULES_LINUX_BASH_CONFIG_H

/* Full non-interactive GNU Bash 5.3 (arrays, [[ ]], pipefail, local, process substitution) */
#define ALIAS 1
#define ARITH_FOR_COMMAND 1
#define ARRAY_VARS 1
#define BRACE_EXPANSION 1
#define CASEMOD_ATTRS 1
#define CASEMOD_EXPANSIONS 1
#define COMMAND_TIMING 1
#define COND_COMMAND 1
#define COND_REGEXP 1
#define COPROCESS_SUPPORT 1
#define DEFAULT_ECHO_TO_XPG 0
#define DPAREN_ARITHMETIC 1
#define EXTENDED_GLOB 1
#define EXTGLOB_DEFAULT 0
#define HELP_BUILTIN 1
#define JOB_CONTROL 1
#define MULTIBYTE 1
#define PROCESS_SUBSTITUTION 1
#define RESTRICTED_SHELL 1
#define SELECT_COMMAND 1
#define PUSHD_AND_POPD 1
#define V9_ECHO 1
#define FUNCTION_IMPORT 1
#define GLOBASCII_DEFAULT 1

/* Explicitly disable interactive readline / history / NLS / curses so zero ncurses dep */
#undef READLINE
#undef HISTORY
#undef BANG_HISTORY
#undef PROGRAMMABLE_COMPLETION
#undef ENABLE_NLS

#define PACKAGE "bash"
#define PACKAGE_NAME "bash"
#define PACKAGE_VERSION "5.3"
#define PACKAGE_STRING "bash 5.3"
#define PACKAGE_TARNAME "bash"
#define PACKAGE_BUGREPORT "bug-bash@gnu.org"
#define DEFAULT_LOADABLE_BUILTINS_PATH "/nonexistent"
#define DEFAULT_PATH_VALUE "/nonexistent"
#define STANDARD_UTILS_PATH "/nonexistent"
#define PPROMPT "\\s-\\v\\$ "
#define SPROMPT "> "
#define SYS_BASHRC "/nonexistent/bashrc"
#define SYS_BASH_LOGOUT "/nonexistent/bash_logout"

#define STDC_HEADERS 1
#define HAVE_POSIX_SIGNALS 1
#define HAVE_POSIX_SIGSETJMP 1
#define HAVE_POSIX_STAT 1
#define HAVE_POSIX_PSELECT 1
#define HAVE_NAMED_PIPES 1
#define HAVE_DEV_FD 1
#define DEV_FD_PREFIX "/dev/fd/"
#define HAVE_DEV_STDIN 1
#define HAVE_HASH_BANG_EXEC 1
#define HAVE_DUP2 1
#define HAVE_DPRINTF 1
#define HAVE_FCNTL 1
#define HAVE_GETCWD 1
#define HAVE_GETDTABLESIZE 1
#define HAVE_GETGROUPS 1
#define HAVE_GETHOSTNAME 1
#define HAVE_GETPAGESIZE 1
#define HAVE_GETPEERNAME 1
#define HAVE_GETPWENT 1
#define HAVE_GETPWNAM 1
#define HAVE_GETPWUID 1
#define HAVE_GETRLIMIT 1
#define HAVE_GETRUSAGE 1
#define HAVE_GETTIMEOFDAY 1
#define HAVE_KILL 1
#define HAVE_KILLPG 1
#define HAVE_LSTAT 1
#define HAVE_MEMMOVE 1
#define HAVE_MEMSET 1
#define HAVE_MKFIFO 1
#define HAVE_PATHCONF 1
#define HAVE_PSELECT 1
#define HAVE_PUTENV 1
#define HAVE_READLINK 1
#define HAVE_REGCOMP 1
#define HAVE_REGEXEC 1
#define HAVE_RENAME 1
#define HAVE_SBRK 1
#define HAVE_SELECT 1
#define HAVE_SETDTABLESIZE 0
#define HAVE_SETENV 1
#define HAVE_SETITIMER 1
#define HAVE_SETLINEBUF 1
#define HAVE_SETLOCALE 1
#define HAVE_SETPGID 1
#define HAVE_SETREGID 1
#define HAVE_SETRESGID 1
#define HAVE_SETRESUID 1
#define HAVE_SETVBUF 1
#define HAVE_SIGINTERRUPT 1
#define HAVE_SNPRINTF 1
#define HAVE_STRCASECMP 1
#define HAVE_STRCASESTR 1
#define HAVE_STRCHR 1
#define HAVE_STRCHRNUL 1
#define HAVE_STRCOLL 1
#define HAVE_STRDUP 1
#define HAVE_STRERROR 1
#define HAVE_STRFTIME 1
#define HAVE_STRNLEN 1
#define HAVE_STRPBRK 1
#define HAVE_STRSIGNAL 1
#define HAVE_STRTOD 1
#define HAVE_STRTOIMAX 1
#define HAVE_STRTOL 1
#define HAVE_STRTOLL 1
#define HAVE_STRTOUL 1
#define HAVE_STRTOULL 1
#define HAVE_STRTOUMAX 1
#define HAVE_SYSCONF 1
#define HAVE_TCGETATTR 1
#define HAVE_TCGETPGRP 1
#define HAVE_TIMES 1
#define HAVE_TTYNAME 1
#define HAVE_TZSET 1
#define HAVE_ULIMIT 1
#define HAVE_UNAME 1
#define HAVE_UNSETENV 1
#define HAVE_VASPRINTF 1
#define HAVE_VPRINTF 1
#define HAVE_VSNPRINTF 1
#define HAVE_WAITPID 1
#define HAVE_WAIT3 1
#define HAVE_FACCESSAT 1
#define HAVE_EACCESS 1
#define HAVE_CLOCK_GETTIME 1
#define HAVE_CHOWN 1
#define HAVE_DLOPEN 1
#define HAVE_DLCLOSE 1
#define HAVE_DLSYM 1
#define HAVE_FNMATCH 1
#define HAVE_GETADDRINFO 1
#define HAVE_GETRANDOM 1
#define HAVE_IMAXDIV 1
#define HAVE_ISASCII 1
#define HAVE_ISBLANK 1
#define HAVE_ISGRAPH 1
#define HAVE_ISPRINT 1
#define HAVE_ISSPACE 1
#define HAVE_ISWALNUM 1
#define HAVE_ISWCTYPE 1
#define HAVE_ISWLOWER 1
#define HAVE_ISWUPPER 1
#define HAVE_LOCALTIME 1
#define HAVE_MBLEN 1
#define HAVE_MBRLEN 1
#define HAVE_MBRTOWC 1
#define HAVE_MBSNRTOWCS 1
#define HAVE_MBSRTOWCS 1
#define HAVE_MBSTOWCS 1
#define HAVE_MKDTEMP 1
#define HAVE_MKSTEMP 1
#define HAVE_NL_LANGINFO 1
#define HAVE_RANDOM 1
#define HAVE_REALPATH 1
#define HAVE_SETREUID 1
#define HAVE_SIGACTION 1
#define HAVE_SIGPROCMASK 1
#define HAVE_SIGSETMASK 1
#define HAVE_STRTOIMAX 1
#define HAVE_TOWLOWER 1
#define HAVE_TOWUPPER 1
#define HAVE_WCRTOMB 1
#define HAVE_WCSCOLL 1
#define HAVE_WCSDUP 1
#define HAVE_WCSLEN 1
#define HAVE_WCSNLEN 1
#define HAVE_WCSWIDTH 1
#define HAVE_WCTYPE 1
#define HAVE_WCWIDTH 1
#define HAVE_WCHAR_T 1
#define HAVE_WCTYPE_T 1
#define HAVE_WINT_T 1
#define HAVE_MBSTATE_T 1
#define HAVE_LONG_LONG 1
#define HAVE_UNSIGNED_LONG_LONG 1
#define HAVE_LONG_DOUBLE 1
#define HAVE_INTMAX_T 1
#define HAVE_UINTMAX_T 1
#define HAVE_PTRDIFF_T 1
#define HAVE_SOCKLEN_T 1
#define HAVE_SIG_ATOMIC_T 1
#define HAVE_QUAD_T 1
#define HAVE_STRUCT_DIRENT_D_INO 1
#define HAVE_STRUCT_DIRENT_D_FILENO 1
#define HAVE_STRUCT_STAT_ST_BLOCKS 1
#define HAVE_STRUCT_TIMEVAL 1
#define HAVE_STRUCT_TIMEZONE 1
#define HAVE_STRUCT_TIMESPEC 1
#define HAVE_STRUCT_TM_TM_ZONE 1
#define HAVE_TM_ZONE 1
#define HAVE_TIMEVAL 1
#define HAVE_DECL_CONFSTR 1
#define HAVE_DECL_PRINTF 1
#define HAVE_DECL_SBRK 1
#define HAVE_DECL_SETREGID 1
#define HAVE_DECL_STRCPY 1
#define HAVE_DECL_STRSIGNAL 1
#define HAVE_DECL_STRTOLD 1
#define HAVE_DECL_STRTOIMAX 1
#define HAVE_DECL_STRTOL 1
#define HAVE_DECL_STRTOLL 1
#define HAVE_DECL_STRTOUL 1
#define HAVE_DECL_STRTOULL 1
#define HAVE_DECL_STRTOUMAX 1
#define HAVE_DECL_SYS_SIGLIST 0
#define HAVE_DECL_FPURGE 0
#define HAVE_DECL_ARC4RANDOM 0
#define HAVE_DECL_REALLOCARRAY 1
#define HAVE_REALLOCARRAY 1
#define HAVE_ISINF_IN_LIBC 1
#define HAVE_ISNAN_IN_LIBC 1

/* Standard POSIX headers */
#define HAVE_ARPA_INET_H 1
#define HAVE_DIRENT_H 1
#define HAVE_DLFCN_H 1
#define HAVE_FCNTL_H 1
#define HAVE_GRP_H 1
#define HAVE_INTTYPES_H 1
#define HAVE_LANGINFO_H 1
#define HAVE_LIMITS_H 1
#define HAVE_LOCALE_H 1
#define HAVE_MEMORY_H 1
#define HAVE_NETDB_H 1
#define HAVE_NETINET_IN_H 1
#define HAVE_PWD_H 1
#define HAVE_REGEX_H 1
#define HAVE_STDBOOL_H 1
#define HAVE_STDDEF_H 1
#define HAVE_STDINT_H 1
#define HAVE_STDLIB_H 1
#define HAVE_STRINGS_H 1
#define HAVE_STRING_H 1
#define HAVE_SYSLOG_H 1
#define HAVE_SYS_FILE_H 1
#define HAVE_SYS_IOCTL_H 1
#define HAVE_SYS_MMAN_H 1
#define HAVE_SYS_PARAM_H 1
#define HAVE_SYS_RESOURCE_H 1
#define HAVE_SYS_SELECT_H 1
#define HAVE_SYS_SOCKET_H 1
#define HAVE_SYS_STAT_H 1
#define HAVE_SYS_TIME_H 1
#define HAVE_SYS_TIMES_H 1
#define HAVE_SYS_TYPES_H 1
#define HAVE_SYS_WAIT_H 1
#define HAVE_TERMIOS_H 1
#define HAVE_TIME_H 1
#define HAVE_ULIMIT_H 1
#define HAVE_UNISTD_H 1
#define HAVE_WCHAR_H 1
#define HAVE_WCTYPE_H 1
#define TIME_WITH_SYS_TIME 1

#define SIZEOF_CHAR 1
#define SIZEOF_SHORT 2
#define SIZEOF_INT 4
#define SIZEOF_LONG 8
#define SIZEOF_LONG_LONG 8
#define SIZEOF_CHAR_P 8
#define SIZEOF_DOUBLE 8
#define SIZEOF_INTMAX_T 8
#define SIZEOF_SIZE_T 8
#define SIZEOF_TIME_T 8
#define SIZEOF_WCHAR_T 4
#define BITS16_T short
#define U_BITS16_T unsigned short
#define BITS32_T int
#define U_BITS32_T unsigned int
#define BITS64_T long long
#define bits16_t short
#define u_bits16_t unsigned short
#define bits32_t int
#define u_bits32_t unsigned int
#define bits64_t long long
#define PTRDIFF_T long
#define GETGROUPS_T gid_t
#define RETSIGTYPE void
#define VOID_SIGHANDLER 1
#define CAN_REDEFINE_GETENV 1
#define FIONREAD_IN_SYS_IOCTL 1
#define GWINSZ_IN_SYS_IOCTL 1
#define STRUCT_WINSIZE_IN_SYS_IOCTL 1
#define GETCWD_BROKEN 0
#define GETPGRP_VOID 1
#define HAVE_BCOPY 1
#define BASH_SOURCE_FULLPATH_DEFAULT 0
#define WEXITSTATUS_OFFSET 8
#define PROGRAM "bash"
#define LOCALEDIR "/nonexistent/locale"
#if defined(__aarch64__)
#define CONF_HOSTTYPE "aarch64"
#elif defined(__x86_64__)
#define CONF_HOSTTYPE "x86_64"
#else
#define CONF_HOSTTYPE "unknown"
#endif
#if defined(__APPLE__)
#define CONF_OSTYPE "darwin"
#define CONF_VENDOR "apple"
#define MACOSX 1
#else
#define CONF_OSTYPE "linux-gnu"
#define CONF_VENDOR "pc"
#endif
#define CONF_MACHTYPE CONF_HOSTTYPE "-" CONF_VENDOR "-" CONF_OSTYPE

#define OPENDIR_NOT_ROBUST 0
#define PGRP_PIPE 1
#define DUP2_CLOEXEC_CHECK 1
#define HAVE_WORKING_FORK 1
#define HAVE_WORKING_VFORK 1
#define HAVE_WAIT_H 1
#define UNUSABLE_RT_SIGNALS 0
#define DEFAULT_MAIL_DIRECTORY "/var/mail"

#if defined(__APPLE__)
#undef HAVE_STRCHRNUL
#undef HAVE_EACCESS
#undef HAVE_SETRESUID
#undef HAVE_SETRESGID
#undef HAVE_GETRANDOM
#undef HAVE_ULIMIT_H
#undef HAVE_ULIMIT
#undef HAVE_DECL_FPURGE
#define HAVE_DECL_FPURGE 1
#define HAVE_FPURGE 1
#define HAVE_STRLCPY 1
#define HAVE_ARC4RANDOM 1
#undef HAVE_DECL_ARC4RANDOM
#define HAVE_DECL_ARC4RANDOM 1
#define HAVE_ICONV 1
#define HAVE_ICONV_H 1
#define ICONV_CONST
#else
#define HAVE_ALLOCA_H 1
#define HAVE_ALLOCA 1
#define HAVE_SYS_RANDOM_H 1
#define HAVE_MEMPCPY 1
#define HAVE_STRTOUMAX 1
#define HAVE_STRLCPY 0
#define HAVE_FPURGE 0
#define HAVE_ICONV 1
#define HAVE_ICONV_H 1
#define ICONV_CONST
#endif

#include "config-top.h"
#include "config-bot.h"

#endif
"""

_BASH_VERSION_H = """#define DISTVERSION "5.3"
#define PATCHLEVEL 0
#define RELSTATUS "release"
#define DEFAULT_COMPAT_LEVEL 53
#define BUILDVERSION 1
#define MACHTYPE CONF_MACHTYPE
#define SCCSVERSION "@(#)Bash version 5.3.0(1) release GNU"
"""

_BASH_PIPESIZE_H = """#define PIPESIZE 65536
"""

_BASH_PATHNAMES_H = """#define DEFAULT_BASHRC "~/.bashrc"
#define SYS_PROFILE "/nonexistent/profile"
#define DEBUGGER_START_FILE "/nonexistent/bashdb-main.inc"
"""

_BASH_BUILD = """load("@rules_cc//cc:cc_binary.bzl", "cc_binary")
load("@rules_cc//cc:cc_library.bzl", "cc_library")
load(
    "@rules_linux//linux/repos:bash_gen.bzl",
    "bash_mkbuiltins",
    "bash_mksignames",
    "bash_mksyntax",
    "symlink_file",
)

package(default_visibility = ["//visibility:public"])

NO_WARNINGS = [
    "-O2",
    "-std=gnu17",
    "-Wno-everything",
]

symlink_file(
    name = "stdckdint_h",
    src = "include/stdckdint.in.h",
    out = "stdckdint.h",
)

cc_library(
    name = "buildtool_hdrs",
    hdrs = [
        "config.h",
        "config-top.h",
        "config-bot.h",
        "bashtypes.h",
        "bashansi.h",
        "bashjmp.h",
        "syntax.h",
        ":stdckdint_h",
    ] + glob(["include/*.h"]),
    includes = [".", "include"],
)

cc_binary(
    name = "mkbuiltins",
    srcs = ["builtins/mkbuiltins.c"],
    copts = NO_WARNINGS,
    local_defines = ["HAVE_CONFIG_H", "BUILDTOOL"],
    deps = [":buildtool_hdrs"],
)

cc_binary(
    name = "mksyntax",
    srcs = ["mksyntax.c"],
    copts = NO_WARNINGS,
    local_defines = ["HAVE_CONFIG_H", "BUILDTOOL"],
    deps = [":buildtool_hdrs"],
)

cc_binary(
    name = "mksignames",
    srcs = [
        "support/mksignames.c",
        "support/signames.c",
    ],
    copts = NO_WARNINGS,
    local_defines = ["HAVE_CONFIG_H", "BUILDTOOL"],
    deps = [":buildtool_hdrs"],
)

BUILTIN_DEFS = [
    "alias",
    "bind",
    "break",
    "builtin",
    "caller",
    "cd",
    "colon",
    "command",
    "declare",
    "echo",
    "enable",
    "eval",
    "getopts",
    "exec",
    "exit",
    "fc",
    "fg_bg",
    "hash",
    "help",
    "history",
    "jobs",
    "kill",
    "let",
    "read",
    "return",
    "set",
    "setattr",
    "shift",
    "source",
    "suspend",
    "test",
    "times",
    "trap",
    "type",
    "ulimit",
    "umask",
    "wait",
    "reserved",
    "pushd",
    "shopt",
    "printf",
    "complete",
    "mapfile",
]

bash_mkbuiltins(
    name = "builtins_sources",
    srcs = ["builtins/{}.def".format(d) for d in BUILTIN_DEFS],
    outs = [
        "builtins/builtext.h",
        "builtins/builtins.c",
    ] + ["builtins/{}.c".format(d) for d in BUILTIN_DEFS if d != "reserved"],
    tool = ":mkbuiltins",
)

bash_mksyntax(
    name = "syntax_c",
    out = "syntax.c",
    tool = ":mksyntax",
)

bash_mksignames(
    name = "signames_h",
    out = "signames.h",
    tool = ":mksignames",
)

cc_library(
    name = "all_hdrs",
    hdrs = glob([
        "*.h",
        "include/*.h",
        "builtins/*.h",
        "lib/**/*.h",
    ]) + [
        ":builtins_sources",
        ":signames_h",
        ":stdckdint_h",
    ],
    includes = [
        ".",
        "builtins",
        "include",
        "lib",
        "lib/glob",
        "lib/sh",
        "lib/tilde",
    ],
)

cc_library(
    name = "libglob",
    srcs = [
        "lib/glob/glob.c",
        "lib/glob/gmisc.c",
        "lib/glob/smatch.c",
        "lib/glob/strmatch.c",
        "lib/glob/xmbsrtowcs.c",
    ],
    textual_hdrs = [
        "lib/glob/glob_loop.c",
        "lib/glob/gm_loop.c",
        "lib/glob/sm_loop.c",
    ],
    copts = NO_WARNINGS,
    local_defines = ["HAVE_CONFIG_H", "SHELL"],
    deps = [":all_hdrs"],
)

cc_library(
    name = "libtilde",
    srcs = ["lib/tilde/tilde.c"],
    copts = NO_WARNINGS,
    local_defines = ["HAVE_CONFIG_H", "SHELL"],
    deps = [":all_hdrs"],
)

cc_library(
    name = "libsh",
    textual_hdrs = ["lib/sh/fmtulong.c"],
    srcs = [
        "lib/sh/anonfile.c",
        "lib/sh/casemod.c",
        "lib/sh/clktck.c",
        "lib/sh/clock.c",
        "lib/sh/compat.c",
        "lib/sh/eaccess.c",
        "lib/sh/fmtullong.c",
        "lib/sh/fmtulong.c",
        "lib/sh/fmtumax.c",
        "lib/sh/fnxform.c",
        "lib/sh/fpurge.c",
        "lib/sh/getenv.c",
        "lib/sh/gettimeofday.c",
        "lib/sh/input_avail.c",
        "lib/sh/itos.c",
        "lib/sh/mailstat.c",
        "lib/sh/makepath.c",
        "lib/sh/mbscasecmp.c",
        "lib/sh/mbschr.c",
        "lib/sh/mbscmp.c",
        "lib/sh/mbsncmp.c",
        "lib/sh/netconn.c",
        "lib/sh/netopen.c",
        "lib/sh/oslib.c",
        "lib/sh/pathcanon.c",
        "lib/sh/pathphys.c",
        "lib/sh/random.c",
        "lib/sh/setlinebuf.c",
        "lib/sh/shmatch.c",
        "lib/sh/shmbchar.c",
        "lib/sh/shquote.c",
        "lib/sh/shtty.c",
        "lib/sh/snprintf.c",
        "lib/sh/spell.c",
        "lib/sh/strchrnul.c",
        "lib/sh/stringlist.c",
        "lib/sh/stringvec.c",
        "lib/sh/strlcpy.c",
        "lib/sh/strnlen.c",
        "lib/sh/strscpy.c",
        "lib/sh/strtrans.c",
        "lib/sh/strvis.c",
        "lib/sh/timers.c",
        "lib/sh/timeval.c",
        "lib/sh/tmpfile.c",
        "lib/sh/uconvert.c",
        "lib/sh/ufuncs.c",
        "lib/sh/unicode.c",
        "lib/sh/utf8.c",
        "lib/sh/wcsdup.c",
        "lib/sh/wcsnwidth.c",
        "lib/sh/winsize.c",
        "lib/sh/zcatfd.c",
        "lib/sh/zgetline.c",
        "lib/sh/zmapfd.c",
        "lib/sh/zread.c",
        "lib/sh/zwrite.c",
    ],
    copts = NO_WARNINGS,
    local_defines = ["HAVE_CONFIG_H", "SHELL"],
    deps = [":all_hdrs"],
)

cc_library(
    name = "libbuiltins",
    srcs = [
        "builtins/bashgetopt.c",
        "builtins/common.c",
        "builtins/evalfile.c",
        "builtins/evalstring.c",
        "builtins/getopt.c",
        ":builtins_sources",
    ],
    copts = NO_WARNINGS,
    local_defines = ["HAVE_CONFIG_H", "SHELL"],
    deps = [
        ":all_hdrs",
        ":libglob",
        ":libsh",
        ":libtilde",
    ],
)

CONF_DEFINES = select({
    "@platforms//cpu:aarch64": ['CONF_HOSTTYPE=\\"aarch64\\"'],
    "@platforms//cpu:x86_64": ['CONF_HOSTTYPE=\\"x86_64\\"'],
    "//conditions:default": ['CONF_HOSTTYPE=\\"unknown\\"'],
}) + select({
    "@platforms//os:macos": [
        'CONF_OSTYPE=\\"darwin\\"',
        'CONF_VENDOR=\\"apple\\"',
        "MACOSX",
    ],
    "//conditions:default": [
        'CONF_OSTYPE=\\"linux-gnu\\"',
        'CONF_VENDOR=\\"pc\\"',
    ],
}) + ['CONF_MACHTYPE=CONF_HOSTTYPE\\"-\\"CONF_VENDOR\\"-\\"CONF_OSTYPE']

cc_binary(
    name = "bash",
    srcs = [
        "alias.c",
        "array.c",
        "arrayfunc.c",
        "assoc.c",
        "bashhist.c",
        "bashline.c",
        "bracecomp.c",
        "braces.c",
        "copy_cmd.c",
        "dispose_cmd.c",
        "error.c",
        "eval.c",
        "execute_cmd.c",
        "expr.c",
        "findcmd.c",
        "flags.c",
        "general.c",
        "hashcmd.c",
        "hashlib.c",
        "input.c",
        "jobs.c",
        "list.c",
        "locale.c",
        "mailcheck.c",
        "make_cmd.c",
        "pathexp.c",
        "pcomplete.c",
        "pcomplib.c",
        "print_cmd.c",
        "redir.c",
        "shell.c",
        "sig.c",
        "stringlib.c",
        "subst.c",
        "test.c",
        "trap.c",
        "unwind_prot.c",
        "variables.c",
        "version.c",
        "xmalloc.c",
        "y.tab.c",
        ":syntax_c",
    ],
    copts = NO_WARNINGS,
    linkopts = select({
        "@platforms//os:macos": ["-liconv"],
        "//conditions:default": ["-ldl"],
    }),
    local_defines = [
        "HAVE_CONFIG_H",
        "SHELL",
    ],
    deps = [
        ":all_hdrs",
        ":libbuiltins",
        ":libglob",
        ":libsh",
        ":libtilde",
    ],
)
"""

def _gnu_bash_repository_impl(repository_ctx):
    repository_ctx.download_and_extract(
        url = [
            "https://ftp.gnu.org/gnu/bash/bash-5.3.tar.gz",
            "https://ftpmirror.gnu.org/gnu/bash/bash-5.3.tar.gz",
        ],
        integrity = "sha256-DVzYaWX4aaJs9k9Lcb57lvkKO6iz104n6OnZ1VUPMbo=",
        stripPrefix = "bash-5.3",
    )
    repository_ctx.file("config.h", _BASH_CONFIG_H)
    repository_ctx.file("version.h", _BASH_VERSION_H)
    repository_ctx.file("builtins/pipesize.h", _BASH_PIPESIZE_H)
    repository_ctx.file("pathnames.h", _BASH_PATHNAMES_H)
    repository_ctx.file("BUILD.bazel", _BASH_BUILD)

gnu_bash_repository = repository_rule(
    implementation = _gnu_bash_repository_impl,
    doc = "Builds GNU Bash 5.3 from source with zero genrule/run_shell/ncurses dependencies.",
)
