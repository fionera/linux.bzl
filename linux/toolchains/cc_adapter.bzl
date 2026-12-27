"""Generic CcToolchainInfo adapter supporting both hermeticbuild/llvm (Clang) and GCC toolchains."""

load("@rules_cc//cc:action_names.bzl", "ACTION_NAMES")
load("@rules_cc//cc:find_cc_toolchain.bzl", "find_cc_toolchain")
load("@rules_cc//cc/common:cc_common.bzl", "cc_common")

COREUTILS_APPLETS = ",".join([
    "basename", "cat", "chmod", "chown", "comm", "cp", "cut", "date", "dd",
    "dirname", "echo", "env", "expr", "false", "head", "id", "install",
    "ln", "ls", "md5sum", "mkdir", "mktemp", "mv", "nproc", "od", "paste", "printf",
    "pwd", "readlink", "realpath", "rm", "rmdir", "seq", "sha1sum", "sha256sum",
    "sleep", "sort", "split", "stat", "sync", "tail", "tee", "test", "[",
    "touch", "tr", "true", "uname", "uniq", "wc", "whoami", "yes",
])

TOYBOX_APPLETS = ",".join([
    "grep", "egrep", "fgrep", "diff", "cmp", "find", "xargs", "tar", "which",
    "file", "hostname",
])

def _find_in_files(files_list, exact_names, suffix_names = ()):
    """Find an executable File inside cc_toolchain.all_files by exact basename or suffix."""
    for name in exact_names:
        for f in files_list:
            if f.basename == name:
                return f
    for suf in suffix_names:
        for f in files_list:
            if f.basename.endswith(suf):
                return f
    return None

def _extract_resource_dir(compile_flags):
    """Extract Clang -resource-dir=... or -resource-dir <dir> from cc_common compile flags."""
    for i in range(len(compile_flags)):
        fl = compile_flags[i]
        if fl.startswith("-resource-dir="):
            return fl[len("-resource-dir="):]
        if fl == "-resource-dir" and i + 1 < len(compile_flags):
            return compile_flags[i + 1]
    return ""

def _extract_target_triple(compile_flags, cpu):
    """Extract --target=<t> or -target <t> from cc_common compile flags."""
    for i in range(len(compile_flags)):
        fl = compile_flags[i]
        if fl.startswith("--target="):
            return fl[len("--target="):]
        if (fl == "-target" or fl == "--target") and i + 1 < len(compile_flags):
            return compile_flags[i + 1]
    if cpu in ("aarch64", "arm64"):
        return "aarch64-linux-gnu"
    if cpu in ("arm", "armv7"):
        return "arm-linux-gnueabihf"
    if cpu == "riscv64":
        return "riscv64-linux-gnu"
    return "x86_64-linux-gnu"

def _filter_host_flags(flags):
    """Filter cc_common host flags for upstream kernel HOSTCC/HOSTCXX compatibility."""
    out = []
    skip_next = False
    for i, fl in enumerate(flags):
        if skip_next:
            skip_next = False
            continue
        if fl in ("-Werror", "-Wall", "-Wextra", "-Wpedantic") or fl.startswith("-Werror="):
            continue
        if fl.startswith("-D__DATE__") or fl.startswith("-D__TIME__") or fl.startswith("-D__TIMESTAMP__"):
            continue
        if fl in ("-MD", "-MMD", "-MF", "-MT", "-MQ", "-c", "-o"):
            if fl in ("-MF", "-MT", "-MQ", "-o"):
                skip_next = True
            continue
        if fl.startswith("-Wp,-MD") or fl.startswith("-Wp,-MMD"):
            continue
        out.append(fl)
    return out

def resolve_target_cc(ctx, cc_toolchain = None, binutils_override = None):
    """Resolves target C compiler + raw binutils from CcToolchainInfo + optional binutils override."""
    tc = cc_toolchain if cc_toolchain != None else find_cc_toolchain(ctx)
    fcfg = cc_common.configure_features(
        ctx = ctx,
        cc_toolchain = tc,
        requested_features = ctx.features,
        unsupported_features = ctx.disabled_features,
    )
    cc_path = cc_common.get_tool_for_action(
        feature_configuration = fcfg,
        action_name = ACTION_NAMES.c_compile,
    )
    cvars = cc_common.create_compile_variables(
        feature_configuration = fcfg,
        cc_toolchain = tc,
        source_file = "dummy.c",
        output_file = "dummy.o",
    )
    cflags = cc_common.get_memory_inefficient_command_line(
        feature_configuration = fcfg,
        action_name = ACTION_NAMES.c_compile,
        variables = cvars,
    )

    is_clang = ("clang" in tc.compiler.lower()) or ("clang" in cc_path.lower())
    all_list = tc.all_files.to_list()

    # Locate raw binutils (never trusting clang++/gcc driver as raw ld!)
    cc_file = None
    for f in all_list:
        if f.path == cc_path:
            cc_file = f
            break

    if is_clang:
        ld_f = _find_in_files(all_list, ["ld.lld", "lld"], ["-ld.lld"])
        ar_f = _find_in_files(all_list, ["llvm-ar", "ar"], ["-ar"])
        nm_f = _find_in_files(all_list, ["llvm-nm", "nm"], ["-nm"])
        objcopy_f = _find_in_files(all_list, ["llvm-objcopy", "objcopy"], ["-objcopy"])
        objdump_f = _find_in_files(all_list, ["llvm-objdump", "objdump"], ["-objdump"])
        readelf_f = _find_in_files(all_list, ["llvm-readelf", "readelf"], ["-readelf"])
        strip_f = _find_in_files(all_list, ["llvm-strip", "strip"], ["-strip"])
    else:
        # Prefer direct ELF binaries (bin/*-gcc, bin/*-ld.bfd, ...) over shell wrappers in xbin/
        # so GCC builds stay 100% PATH=/none BAZEL_SH=/none zero-shell hermetic!
        real_gcc = _find_in_files(all_list, [], ["-linux-gcc", "-linux-gnu-gcc"])
        if real_gcc != None:
            cc_path = real_gcc.path
            cc_file = real_gcc
        ld_f = _find_in_files(all_list, ["ld.bfd"], ["-ld.bfd", "-linux-ld", "ld"])
        ar_f = _find_in_files(all_list, [], ["-linux-ar", "-ar"]) or _find_in_files(all_list, ["ar"])
        nm_f = _find_in_files(all_list, [], ["-linux-nm", "-nm"]) or _find_in_files(all_list, ["nm"])
        objcopy_f = _find_in_files(all_list, [], ["-linux-objcopy", "-objcopy"]) or _find_in_files(all_list, ["objcopy"])
        objdump_f = _find_in_files(all_list, [], ["-linux-objdump", "-objdump"]) or _find_in_files(all_list, ["objdump"])
        readelf_f = _find_in_files(all_list, [], ["-linux-readelf", "-readelf"]) or _find_in_files(all_list, ["readelf"])
        strip_f = _find_in_files(all_list, [], ["-linux-strip", "-strip"]) or _find_in_files(all_list, ["strip"])

    extra_files = []
    if binutils_override != None:
        if binutils_override.ld:
            ld_f = binutils_override.ld
        if binutils_override.ar:
            ar_f = binutils_override.ar
        if binutils_override.nm:
            nm_f = binutils_override.nm
        if binutils_override.objcopy:
            objcopy_f = binutils_override.objcopy
        if binutils_override.objdump:
            objdump_f = binutils_override.objdump
        if binutils_override.readelf:
            readelf_f = binutils_override.readelf
        if binutils_override.strip:
            strip_f = binutils_override.strip
        extra_files.append(binutils_override.all_files)

    resource_dir = _extract_resource_dir(cflags) if is_clang else ""
    triple = _extract_target_triple(cflags, tc.cpu)

    # Extra freestanding flags injected by our CC shim/runner (minimal: only target/resource-dir!)
    cc_prefix_flags = []
    if is_clang:
        cc_prefix_flags.append("--target=" + triple)
        if resource_dir:
            cc_prefix_flags.append("-resource-dir=" + resource_dir)
        cc_prefix_flags.append("-fintegrated-as")
    elif cc_file != None:
        cc_prefix_flags.append("-B" + cc_file.dirname)

    return struct(
        is_clang = is_clang,
        is_gcc = not is_clang,
        compiler_name = "clang" if is_clang else "gcc",
        triple = triple,
        resource_dir = resource_dir,
        cc = cc_path,
        cc_file = cc_file,
        cc_prefix_flags = cc_prefix_flags,
        ld = ld_f.path if ld_f else "",
        ar = ar_f.path if ar_f else tc.ar_executable,
        nm = nm_f.path if nm_f else "",
        objcopy = objcopy_f.path if objcopy_f else tc.objcopy_executable,
        objdump = objdump_f.path if objdump_f else "",
        readelf = readelf_f.path if readelf_f else "",
        strip = strip_f.path if strip_f else tc.strip_executable,
        all_files = depset(transitive = [tc.all_files] + extra_files),
    )

def resolve_exec_host_cc(ctx, exec_group_name = None, cc_toolchain = None):
    """Resolves HOSTCC / HOSTCXX flags from a CcToolchainInfo (call from a cfg='exec' rule!)."""
    if cc_toolchain != None:
        tc = cc_toolchain
    elif exec_group_name:
        tc = ctx.exec_groups[exec_group_name].toolchains["@rules_cc//cc:toolchain_type"].cc
    else:
        tc = find_cc_toolchain(ctx)

    fcfg = cc_common.configure_features(
        ctx = ctx,
        cc_toolchain = tc,
        requested_features = ctx.features,
        unsupported_features = ctx.disabled_features,
    )
    cc_path = cc_common.get_tool_for_action(
        feature_configuration = fcfg,
        action_name = ACTION_NAMES.c_compile,
    )
    cxx_path = cc_common.get_tool_for_action(
        feature_configuration = fcfg,
        action_name = ACTION_NAMES.cpp_compile,
    )
    c_vars = cc_common.create_compile_variables(
        feature_configuration = fcfg,
        cc_toolchain = tc,
        source_file = "__dummy__.c",
        output_file = "__dummy__.o",
    )
    c_raw = cc_common.get_memory_inefficient_command_line(
        feature_configuration = fcfg,
        action_name = ACTION_NAMES.c_compile,
        variables = c_vars,
    )
    c_flags = [fl for fl in _filter_host_flags(c_raw) if fl not in ("__dummy__.c", "__dummy__.o")]

    link_vars = cc_common.create_link_variables(
        feature_configuration = fcfg,
        cc_toolchain = tc,
        output_file = "__dummy__",
        is_using_linker = True,
    )
    link_raw = cc_common.get_memory_inefficient_command_line(
        feature_configuration = fcfg,
        action_name = ACTION_NAMES.cpp_link_executable,
        variables = link_vars,
    )
    link_flags = [fl for fl in _filter_host_flags(link_raw) if fl != "__dummy__" and not fl.startswith("-lstdc++") and not fl.startswith("-lc++")]

    all_list = tc.all_files.to_list()
    is_clang = ("clang" in tc.compiler.lower()) or ("clang" in cc_path.lower())
    ar_f = _find_in_files(all_list, ["llvm-ar", "ar"], ["-ar"])
    ld_f = _find_in_files(all_list, ["ld.lld", "ld.bfd", "ld"], ["-ld.lld", "-ld"])

    return struct(
        is_clang = is_clang,
        cc = cc_path,
        cxx = cxx_path,
        ar = ar_f.path if ar_f else tc.ar_executable,
        ld = ld_f.path if ld_f else "",
        cflags = c_flags,
        ldflags = link_flags,
        all_files = tc.all_files,
    )

def shell_quote(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


PERL_STDLIB_SUBDIRS = [
    "lib",
    "dist/PathTools",
    "dist/PathTools/lib",
    "dist/Exporter/lib",
    "dist/constant/lib",
    "dist/Carp/lib",
    "cpan/Getopt-Long/lib",
    "cpan/File-Path/lib",
    "cpan/Text-Tabs/lib",
    "ext/File-Find/lib",
]

def build_perl_wrapper_body(host_tools):
    """Builds a wrapper around source-built miniperl setting PERL5LIB to its pure-Perl stdlib."""
    p5l = ":".join(["$RL_EXECROOT/" + host_tools.perl_root + "/" + d for d in PERL_STDLIB_SUBDIRS])
    return 'export PERL5LIB="' + p5l + '"\nexec "$RL_EXECROOT/' + host_tools.perl.path + '" "$@"'

def build_pahole_wrapper_body(pahole_path):
    """Builds a deterministic pahole wrapper forcing -j1 for reproducible BTF."""
    return """ARGS=()
for a in "$@"; do
  case "$a" in
    -j|-j[0-9]*) ARGS+=("-j1") ;;
    *) ARGS+=("$a") ;;
  esac
done
exec "$RL_EXECROOT/""" + pahole_path + """" "${ARGS[@]}" """

def build_host_cc_wrapper_body(exec_cc, extra_inc_dirs = [], extra_libs = [], lib_map = None):
    """Builds a POSIX bash wrapper body for HOSTCC that handles relative paths and translates -lelf/-ldw/-lz/-lcrypto to BCR static libs."""
    # Notice: inside kbuild_recipe_runner, $RL_EXECROOT is the absolute execroot!
    # Relocate execroot-relative paths in cflags/ldflags via $RL_EXECROOT so HOSTCC works after cd!
    def reloc(fl):
        if fl.startswith("-isystem") and len(fl) > 8 and not fl[8:].startswith("/"):
            return "-isystem$RL_EXECROOT/" + fl[8:]
        if fl.startswith("-I") and len(fl) > 2 and not fl[2:].startswith("/"):
            return "-I$RL_EXECROOT/" + fl[2:]
        if fl.startswith("-L") and len(fl) > 2 and not fl[2:].startswith("/"):
            return "-L$RL_EXECROOT/" + fl[2:]
        if fl.startswith("--sysroot=") and not fl[10:].startswith("/"):
            return "--sysroot=$RL_EXECROOT/" + fl[10:]
        if fl.startswith("-resource-dir=") and not fl[14:].startswith("/"):
            return "-resource-dir=$RL_EXECROOT/" + fl[14:]
        if fl.startswith("-B") and len(fl) > 2 and not fl[2:].startswith("/"):
            return "-B$RL_EXECROOT/" + fl[2:]
        if fl.startswith("external/") or fl.startswith("bazel-out/"):
            return "$RL_EXECROOT/" + fl
        return fl

    def reloc_list(flags):
        out = []
        skip_next = False
        for i in range(len(flags)):
            if skip_next:
                skip_next = False
                continue
            fl = flags[i]
            if fl in ("-isystem", "-I", "-L", "-B", "-resource-dir", "-internal-isystem", "-internal-externc-isystem") and i + 1 < len(flags):
                nxt = flags[i + 1]
                out.append(fl)
                out.append(("$RL_EXECROOT/" + nxt) if (not nxt.startswith("/") and not nxt.startswith("-")) else nxt)
                skip_next = True
                continue
            out.append(reloc(fl))
        return out

    cf = reloc_list(exec_cc.cflags)
    extra_sys = ["-isystem$RL_EXECROOT/" + d for d in extra_inc_dirs]
    lf = reloc_list(exec_cc.ldflags)
    extra_l = ["$RL_EXECROOT/" + lib for lib in extra_libs]

    # Detect compile-only (-c / -E / -S) vs link invocation and translate -lelf/-ldw/-lz/-lcrypto to BCR static .a archives!
    lm = lib_map or {}
    def _arr_lit(paths):
        return " ".join(['"$RL_EXECROOT/' + p + '"' for p in paths])
    lines = [
        'COMPILE_ONLY=0',
        'IS_PREPROC=0',
        'NEW_ARGS=()',
        'for a in "$@"; do',
        '  case "$a" in',
        '    -E) COMPILE_ONLY=1; IS_PREPROC=1; NEW_ARGS+=("$a") ;;',
        '    -c|-S) COMPILE_ONLY=1; NEW_ARGS+=("$a") ;;',
    ]
    for flag_name, paths in sorted(lm.items()):
        if paths:
            lines.append('    ' + flag_name + ') NEW_ARGS+=(' + _arr_lit(paths) + ') ;;')
    lines.extend([
        '    *) NEW_ARGS+=("$a") ;;',
        '  esac',
        'done',
        'CFLAGS_ARR=(' + " ".join(['"' + x.replace('"', '\\"') + '"' for x in cf]) + ')',
        'LDFLAGS_ARR=(' + " ".join(['"' + x.replace('"', '\\"') + '"' for x in lf]) + ')',
        'EXTRASYS_ARR=(' + " ".join(['"' + x.replace('"', '\\"') + '"' for x in extra_sys]) + ')',
        'EXTRALIBS_ARR=(' + " ".join(['"' + x.replace('"', '\\"') + '"' for x in extra_l]) + ')',
        'REPRO_ARR=()',
        'if [ "$IS_PREPROC" = "0" ]; then',
        '  REPRO_ARR+=("-g0" "-fdebug-compilation-dir=.")',
        'fi',
        '[ -n "${RL_OBJTREE:-}" ] && REPRO_ARR+=("-ffile-prefix-map=${RL_OBJTREE}/=./" "-ffile-prefix-map=${RL_OBJTREE}=.")',
        '[ -n "${RL_EXECROOT:-}" ] && REPRO_ARR+=("-ffile-prefix-map=${RL_EXECROOT}/=")',
        'if [ "$COMPILE_ONLY" = "1" ]; then',
        '  exec "$RL_EXECROOT/' + exec_cc.cc + '" "${CFLAGS_ARR[@]}" "${NEW_ARGS[@]}" "${REPRO_ARR[@]}" "${EXTRASYS_ARR[@]}" -Wno-unknown-warning-option',
        'else',
        '  exec "$RL_EXECROOT/' + exec_cc.cc + '" "${CFLAGS_ARR[@]}" "${LDFLAGS_ARR[@]}" "${NEW_ARGS[@]}" "${REPRO_ARR[@]}" "${EXTRASYS_ARR[@]}" -Wno-unknown-warning-option "${EXTRALIBS_ARR[@]}" -lpthread -ldl',
        'fi',
    ])
    return "\n".join(lines)

def build_target_cc_wrapper_body(target_cc):
    """Builds a POSIX bash wrapper body for target CC (relocating -resource-dir via $RL_EXECROOT)."""
    pref = []
    for fl in target_cc.cc_prefix_flags:
        if fl.startswith("-resource-dir=") and not fl[14:].startswith("/"):
            pref.append('"-resource-dir=$RL_EXECROOT/' + fl[14:] + '"')
        elif fl.startswith("-B") and not fl[2:].startswith("/"):
            pref.append('"-B$RL_EXECROOT/' + fl[2:] + '"')
        else:
            pref.append('"' + fl + '"')
    return 'exec "$RL_EXECROOT/' + target_cc.cc + '" ' + " ".join(pref) + ' "$@"'

def add_host_tool_shims(args, host_tools, make_info = None, flex_tc = None, bison_tc = None, m4_tc = None, elf_btf = None):
    """Populates --multicall and --shim flags on kbuild_exec_runner / kbuild_recipe_runner Args."""
    args.add("--multicall", host_tools.coreutils.path + "=" + COREUTILS_APPLETS)
    args.add("--multicall", host_tools.toybox.path + "=" + TOYBOX_APPLETS)
    args.add("--shim", "bash=" + host_tools.bash.path)
    args.add("--shim", "sh=" + host_tools.bash.path)
    args.add("--shim", "bc=" + host_tools.bc.path)
    args.add("--shim", "awk=" + host_tools.gawk.path)
    args.add("--shim", "gawk=" + host_tools.gawk.path)
    args.add("--shim", "sed=" + host_tools.sed.path)
    args.add("--shim", "patch=" + host_tools.patch.path)
    args.add("--shim", "pkg-config=" + host_tools.pkgconf.path)
    args.add("--shim", "gzip=" + host_tools.gzip.path)
    args.add("--shim", "pigz=" + host_tools.pigz.path)
    args.add("--shim", "bzip2=" + host_tools.bzip2.path)
    args.add("--shim", "xz=" + host_tools.xz.path)
    args.add("--shim", "lzma=" + host_tools.xz.path)
    args.add("--shim", "lz4=" + host_tools.lz4.path)
    args.add("--shim", "lz4c=" + host_tools.lz4.path)
    args.add("--shim", "zstd=" + host_tools.zstd.path)
    args.add("--shim", "cpio=" + host_tools.cpio.path)
    args.add("--shim", "openssl=" + host_tools.openssl.path)
    if make_info != None:
        args.add("--shim", "make=" + make_info.make.path)
    if m4_tc != None:
        args.add("--shim", "m4=" + m4_tc.m4_tool.executable.path)
    if flex_tc != None:
        args.add("--shim", "flex=" + flex_tc.flex_tool.executable.path)
        args.add("--shim", "lex=" + flex_tc.flex_tool.executable.path)
    if bison_tc != None:
        args.add("--shim", "bison=" + bison_tc.bison_tool.executable.path)
        args.add("--shim", "yacc=" + bison_tc.bison_tool.executable.path)
    if elf_btf != None:
        args.add("--shim", "pahole=" + elf_btf.pahole.path)
        args.add("--shim", "depmod=" + elf_btf.depmod.path)
