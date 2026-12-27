# `rules_linux` — Hermetic, 100% From-Source Linux Kernel Ruleset for Bazel 9+

`rules_linux` builds full upstream Linux kernels (**6.12 LTS** & **6.18 LTS**), in-tree and out-of-tree C/Assembly/Rust modules, eBPF CO-RE (`bpftool` + `vmlinux.h` + skeletons), Device Tree Blobs (DTBs), UAPI headers (`CcInfo`), `depmod` module trees, signed modules, and deterministic `initramfs` archives **100% from source** with **zero rendered files in your source tree**, **per-object Bazel action granularity**, **`fixdep`-style per-symbol Kconfig caching**, and **strict zero-shell hermeticity** (`PATH=/none BAZEL_SH=/none --shell_executable=/none`).

## Zero Rendered Files in Source Tree (`linux_kernels` Reproducible Module Extension)

Declare kernels directly in `MODULE.bazel` using the reproducible (`reproducible = True`) `linux_kernels` module extension — no checked-in `BUILD.bazel`, `graph_data.bzl`, or `bazel run //:sync` step required:

```starlark
linux_source_repository = use_repo_rule("@rules_linux//:linux.bzl", "linux_source_repository")

linux_source_repository(
    name = "my_linux_6_12",
    version = "6.12.123",
)

linux_kernels = use_extension("@rules_linux//:extensions.bzl", "linux_kernels")

linux_kernels.kernel(
    name = "my_kernel",
    arch = "x86_64",
    base_config = "allnoconfig",
    fragments = ["//:kernel.fragment"],
    kernel_version = "6.12.123",
    source = "@my_linux_6_12//:Makefile",
    targets = ["vmlinux", "modules", "bzImage"],
)
use_repo(linux_kernels, "my_kernel")
```

Then build `@my_kernel//:bzImage`, `@my_kernel//:vmlinux`, `@my_kernel//:modules`, `@my_kernel//:dtbs`, `@my_kernel//:uapi_headers`, or pass `kernel = "@my_kernel//:kernel"` to `linux_cc_module`, `linux_modules_install`, `linux_initramfs`, `linux_vmlinux_h`, `linux_boot_test`, etc. Multi-compiler / multi-variant kernels attach extra configs with `linux_kernels.config(kernel = "my_kernel", ...)`. Editing any `.fragment` automatically invalidates and re-traces only that kernel repo (backed by a single cached 100%-from-source `@rules_linux_trace_tools` bootstrap repo). For teams that explicitly prefer checked-in build graphs, `linux_kernel_sync` remains exported in `//:linux.bzl`.

## Core Invariants
- **Zero `run_shell` / `genrule` / `sh_*` / `skylib copy_file`:** Every Bazel action uses `ctx.actions.run(use_default_shell_env = False)` with pure-C99 runners (`kbuild_cc_runner`, `kbuild_exec_runner`, `kbuild_recipe_runner`, `kconfig_splitter`, `qemu_boot_runner`, `sync_launcher`, `initramfs_builder`). Verified `0` `Genrule` and `0` shell `argv[0]` actions across root and standalone consumer workspaces (`tools/input_report.py --fail-on-shell`).
- **100% from-source toolchain & host tools:** Unpatched **`hermeticbuild/llvm`** (`llvm@0.8.28`, `gnu.2.34`), optional unpatched target-only GCC (`gcc_toolchain@0.13.0`, decoupled from exec LLVM with **0** exec host-tool rebuilds), verified zero-shell BCR tools (`rules_m4`, `rules_flex`, `rules_bison`, `gawk`, `sed`, `patch`, `pkgconf`, `gzip`, `pigz`, `bzip2`, `xz`, `zstd`, `zlib`, `cpio`, `elfutils`, `pahole@1.31`, `kmod@34.4`, `openssl@4.1.1.bcr.2`, `libyaml`, `rules_python`), plus built-in zero-shell source repos for instrumented GNU Make `4.4.1`, GNU `bc` `1.08.2`, GNU Bash `5.3`, Toybox `0.8.12`, Perl `5.40.2` (`miniperl`), and in-tree `libbpf` + `bpftool`.
- **Bit-for-bit Kbuild parity & `fixdep`-style incremental Kconfig caching:** Instrumented GNU Make `4.4.1` (`GNUMAKE_GRAPH_LOG`) exports lossless `FLAG_GROUPS`/`HDR_GROUPS`/`CONFIG_GROUPS`/`select()` graphs guarded by a SHA-256 `auto.conf` drift gate + `check_defconfig` fragment satisfaction verification (`# nocheck`). `kernel_kconfig_split` + `kbuild_cc_runner`'s race-free per-TU `autoconf.h` synthesis + post-`-MMD` `fixdep` pruning + `--experimental_output_paths=strip` achieve **99.86% `.o` cache hit rate** (`base` → `debug`) with **100% bit-for-bit identical `vmlinux` & `bzImage`**.
- **macOS Exec Host + Linux RBE (`exec_groups`):** APFS 13-pair case-collision protection (`rename_files` + per-sandbox restoration), automatic relocation of all 86 `tools/**/Build` files → `Build.linux-bzl` (preventing macOS/Windows Bazel package boundary breakage), overlay `BUILD` marker hygiene, and 23-class `exec_group = "linux_host"` routing.

## Public Rules, Extensions & Providers (`//:extensions.bzl`, `//:linux.bzl`)

| Symbol | Purpose |
|---|---|
| `linux_kernels` (`//:extensions.bzl`) | Reproducible (`reproducible = True`) Bzlmod module extension generating per-object Linux kernel repos with zero checked-in files (`linux_kernels.kernel`, `linux_kernels.config`) |
| `linux_source_repository` | Integrity-pinned Linux source repo w/ patches, vendor overlays (`source_overlays`, `module_kbuild_roots`, `module_kconfig_roots`, `module_make_vars`), APFS `rename_files`, `tools/**/Build` relocation, zero-shell `kconfig_conf`, `unifdef`, `sign_file`, `libbpf`, and `bpftool` |
| `linux_rust_src_repository`, `linux_rust_toolchain` | Integrity-pinned `RUST_LIB_SRC` & optional consumer `//linux/toolchains:rust_toolchain_type` registration |
| `linux_qemu_toolchain` | Optional `//linux/toolchains:qemu_toolchain_type` registration for hermetic QEMU boot & KUnit tests |
| `linux_kernel_sync` | Optional zero-shell runnable static Kbuild graph exporter for checked-in graphs (`--check`, `--no-stub`, `--no-split-kconfig`, `--only`, Clang ThinLTO bitcode stub support) |
| `linux_kernel_gateway` | Single outgoing platform & variant transition gateway (build multi-arch / multi-compiler kernels with zero `--config=` CLI flags) |
| `kernel_kconfig_split` | Pure-C99 `fixdep`-style `autoconf.h` equivalence-class splitter (`include/config/split/cg_*.h`) |
| `linux_dynamic_kernel` | Zero-sync single-action Kbuild prototyping rule exporting identical `LinuxKernelInfo` + `KernelSdkInfo` |
| `linux_cc_headers`, `linux_cc_library` | DDK modularity: standalone `KernelHeadersInfo` header APIs and reusable `KernelLibraryInfo` compiled `.o` libraries (zero dummy `.ko`) |
| `linux_cc_module` | Zero-sync out-of-tree C/Asm `.ko` w/ per-file `unused_inputs_list`, chained `Module.symvers`, `srcversion=`, `CONFIG_MODVERSIONS`, and external BTF (`distilled_base`) |
| `linux_rust_module` | Zero-sync out-of-tree Rust-for-Linux `.ko` w/ `rustc --emit=dep-info` pruning and cross-language C ↔ Rust `Module.symvers` chaining |
| `linux_kbuild_module` | Hermetic legacy third-party `M=...` Kbuild fallback against prepared `KDIR` with `KBUILD_EXTRA_SYMBOLS` chaining |
| `linux_vmlinux_h`, `linux_bpf_object`, `linux_bpf_skeleton` | 100% from-source eBPF CO-RE pipeline (`bpftool btf dump` → `CcInfo` `vmlinux.h` → `clang -target bpf` `.bpf.o` → `CcInfo` `.skel.h`) |
| `linux_sign_module` | Reproducible detached/post-build module signing (`scripts/sign-file` + BCR OpenSSL) |
| `linux_uapi_headers` | Sanitized user-space UAPI headers (`usr/include` TreeArtifact + **`CcInfo`** `-isystem`, macOS-compatible) |
| `linux_modules_install` | Hermetic `/lib/modules/<release>/` TreeArtifact via BCR `@kmod//:depmod` (`zlib`/`xz`/`zstd`, `modules.builtin.ranges`, zero symlinks) |
| `linux_initramfs` | Pure-C99 deterministic root-owned zero-timestamp `newc` initramfs (`none`/`gzip`/`xz`/`zstd`) |
| `linux_boot_test`, `linux_kunit_test` | Zero-shell pure-C99 QEMU boot/`insmod` & KUnit (KTAP v1/v2 → Bazel JUnit XML + Oops/KASAN crash detection) test rules |
| `linux_compile_commands`, `linux_rust_project`, `linux_savedefconfig` | Zero-rebuild `compile_commands.json` (`clangd`), `rust-project.json` (`rust-analyzer`), and minimal `defconfig` helpers |

## Verified Commands (All Under `env -i PATH=/none BAZEL_SH=/none`)

```bash
# Zero-CLI-flag Wave 1 showcase (UAPI CcInfo, DDK headers/lib/mod+srcversion, source bpftool+eBPF CO-RE, compile_commands, GCC + arm64 gateways)
bazel build //examples/wave1:all

# Standalone consumer Bzlmod E2E (zero rendered files, renamed @hermetic_llvm, real hermetic rules_qemu TCG boot + live finit_module insmod of configfs.ko + chained e2e_mod_a/b.ko!)
(cd e2e && bazel build //:qemu_x86_64_boot_insmod_test && env -i PATH=/none BAZEL_SH=/none bazel-bin/qemu_x86_64_boot_insmod_test)

# Multi-arch & Phase 3 BTF/MODVERSIONS/signing/legacy
bazel build --config=clang //examples/phase3:modules_tree_p3_6_12 //examples/phase3:ext_mod_b_6_18
bazel build --config=arm64_clang @kernel_arm64_6_12//:Image.gz @kernel_arm64_6_12//:dtbs
bazel build --config=arm_clang @kernel_arm_6_12//:zImage @kernel_arm_6_12//:dtbs
bazel build --config=riscv64_clang @kernel_riscv64_6_12//:Image @kernel_riscv64_6_12//:dtbs

# Unit, runner, KTAP/KUnit, boot, and ELF/BTF/MODVERSIONS/PKCS#7 artifact tests
bazel build --config=clang //tests:exporter_test //tests:runner_test //tests:artifact_verify_test //examples/phase5:boot_test_6_12
env -i PATH=/none BAZEL_SH=/none bazel-bin/tests/exporter_test
(cd bazel-bin/tests/runner_test.runfiles/_main && env -i PATH=/none BAZEL_SH=/none ./tests/runner_test)

# Zero-shell aquery CI gate & action input-fanout / materialized byte report
bazel aquery --config=clang --output=jsonproto 'deps(@kernel_x86_64_6_12//:bzImage)' \
  | python3 tools/input_report.py --execroot "$(bazel info execution_root)" --fail-on-shell
```
