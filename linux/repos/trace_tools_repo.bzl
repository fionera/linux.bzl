"""100% from-source, zero-shell cached host trace-tools repository for linux_kernels."""

_TRACE_TOOLS_BUILD = """package(default_visibility = ["//visibility:public"])

exports_files(["manifest.json"])
"""

def _detect_host_os(os_name):
    low = os_name.lower()
    if "mac" in low or "darwin" in low:
        return "macos"
    if "linux" in low:
        return "linux"
    fail("rules_linux_trace_tools: unsupported host OS '{}'. Supported hosts: Linux and macOS.".format(os_name))

def _detect_host_cpu(os_arch):
    low = os_arch.lower()
    if low in ("aarch64", "arm64"):
        return "aarch64"
    if low in ("amd64", "x86_64", "x64"):
        return "x86_64"
    fail("rules_linux_trace_tools: unsupported host CPU '{}'. Supported CPUs: x86_64 and aarch64.".format(os_arch))

def _trace_tools_repository_impl(repository_ctx):
    host_os = _detect_host_os(repository_ctx.os.name)
    host_cpu = _detect_host_cpu(repository_ctx.os.arch)

    # Select ONLY the current host's minimal LLVM repo so non-host OS archives are never fetched!
    if host_os == "linux" and host_cpu == "x86_64":
        llvm_lbl = repository_ctx.attr._llvm_linux_amd64
        kh_lbl = repository_ctx.attr._kh_x86
    elif host_os == "linux" and host_cpu == "aarch64":
        llvm_lbl = repository_ctx.attr._llvm_linux_arm64
        kh_lbl = repository_ctx.attr._kh_arm64
    elif host_os == "macos" and host_cpu == "aarch64":
        llvm_lbl = repository_ctx.attr._llvm_darwin_arm64
        kh_lbl = None
    else:
        llvm_lbl = repository_ctx.attr._llvm_darwin_amd64
        kh_lbl = None

    # Resolve all paths upfront before executing to avoid Skyframe restarts
    py_bin = repository_ctx.path(repository_ctx.attr._python)
    script = repository_ctx.path(repository_ctx.attr._bootstrap_script)
    llvm_dir = repository_ctx.path(llvm_lbl).dirname
    musl_dir = repository_ctx.path(repository_ctx.attr._musl_libc).dirname
    kh_dir = repository_ctx.path(kh_lbl).dirname if kh_lbl != None else None
    macos_sdk_dir = repository_ctx.path(repository_ctx.attr._macos_sdk).dirname if host_os == "macos" else None
    make_dir = repository_ctx.path(repository_ctx.attr._gnu_make).dirname
    toybox_dir = repository_ctx.path(repository_ctx.attr._toybox).dirname
    bash_dir = repository_ctx.path(repository_ctx.attr._bash).dirname
    bc_dir = repository_ctx.path(repository_ctx.attr._bc).dirname
    m4_dir = repository_ctx.path(repository_ctx.attr._m4).dirname
    flex_dir = repository_ctx.path(repository_ctx.attr._flex).dirname
    bison_dir = repository_ctx.path(repository_ctx.attr._bison).dirname
    gawk_dir = repository_ctx.path(repository_ctx.attr._gawk).dirname
    perl_dir = repository_ctx.path(repository_ctx.attr._perl).dirname

    repository_ctx.watch(script)

    out_dir = repository_ctx.path(".")
    cmd = [
        str(py_bin),
        str(script),
        "--out-dir",
        str(out_dir),
        "--host-os",
        host_os,
        "--host-cpu",
        host_cpu,
        "--llvm-dir",
        str(llvm_dir),
        "--musl-dir",
        str(musl_dir),
        "--make-dir",
        str(make_dir),
        "--toybox-dir",
        str(toybox_dir),
        "--bash-dir",
        str(bash_dir),
        "--bc-dir",
        str(bc_dir),
        "--m4-dir",
        str(m4_dir),
        "--flex-dir",
        str(flex_dir),
        "--bison-dir",
        str(bison_dir),
        "--gawk-dir",
        str(gawk_dir),
        "--perl-dir",
        str(perl_dir),
    ]
    if kh_dir != None:
        cmd.extend(["--kernel-headers-dir", str(kh_dir)])
    if macos_sdk_dir != None:
        cmd.extend(["--macos-sdk-dir", str(macos_sdk_dir)])

    repository_ctx.report_progress("Bootstrapping 100% from-source trace tools ({}/{})".format(host_os, host_cpu))
    res = repository_ctx.execute(
        cmd,
        environment = {
            "HOME": str(out_dir),
            "PATH": "/none",
            "BAZEL_SH": "/none",
            "LC_ALL": "C",
            "LANG": "C",
            "TZ": "UTC",
        },
        timeout = 600,
    )
    if res.return_code != 0:
        fail("rules_linux_trace_tools bootstrap failed (rc={}):\nSTDOUT:\n{}\nSTDERR:\n{}".format(
            res.return_code,
            res.stdout,
            res.stderr,
        ))

    repository_ctx.file("BUILD.bazel", _TRACE_TOOLS_BUILD, executable = False)
    if hasattr(repository_ctx, "repo_metadata"):
        return repository_ctx.repo_metadata(reproducible = True)
    return None

trace_tools_repository = repository_rule(
    implementation = _trace_tools_repository_impl,
    attrs = {
        "_python": attr.label(default = Label("@python_3_12_host//:python")),
        "_bootstrap_script": attr.label(default = Label("//linux/exporter:bootstrap_trace_tools.py")),
        "_llvm_linux_amd64": attr.label(default = Label("@llvm-toolchain-minimal-linux-amd64//:BUILD.bazel")),
        "_llvm_linux_arm64": attr.label(default = Label("@llvm-toolchain-minimal-linux-arm64//:BUILD.bazel")),
        "_llvm_darwin_amd64": attr.label(default = Label("@llvm-toolchain-minimal-darwin-amd64//:BUILD.bazel")),
        "_llvm_darwin_arm64": attr.label(default = Label("@llvm-toolchain-minimal-darwin-arm64//:BUILD.bazel")),
        "_musl_libc": attr.label(default = Label("@musl_libc//:BUILD.bazel")),
        "_macos_sdk": attr.label(default = Label("@macos_sdk//:REPO.bazel")),
        "_kh_x86": attr.label(default = Label("@linux_kernel_headers_x86.5.15.182//:BUILD.bazel")),
        "_kh_arm64": attr.label(default = Label("@linux_kernel_headers_arm64.5.15.182//:BUILD.bazel")),
        "_gnu_make": attr.label(default = Label("@rules_linux_gnu_make//:BUILD.bazel")),
        "_toybox": attr.label(default = Label("@rules_linux_toybox//:BUILD.bazel")),
        "_bash": attr.label(default = Label("@rules_linux_bash//:BUILD.bazel")),
        "_bc": attr.label(default = Label("@rules_linux_bc//:BUILD.bazel")),
        "_m4": attr.label(default = Label("@rules_linux_m4_src//:BUILD.bazel")),
        "_flex": attr.label(default = Label("@rules_linux_flex_src//:BUILD.bazel")),
        "_bison": attr.label(default = Label("@rules_linux_bison_src//:BUILD.bazel")),
        "_gawk": attr.label(default = Label("@gawk//:BUILD.bazel")),
        "_perl": attr.label(default = Label("@rules_linux_perl//:BUILD.bazel")),
    },
    doc = "Compiles static 100% from-source host trace tools (make, bash, toybox, gawk, bc, m4, flex, bison, perl, hostcc) once per host OS/CPU.",
)
