# `rules_linux` — Hermetic From-Source Linux Kernel Ruleset for Bazel 9+

Bazel-native, **100% from-source**, **`PATH=/none BAZEL_SH=/none` zero-shell hermetic** Linux kernel ruleset with per-object Bazel compilation actions, `unused_inputs_list` header pruning, multi-compiler support (**Clang/LLVM via `hermeticbuild/llvm`** and **GCC**), in-tree & zero-sync chained out-of-tree modules, and macOS exec host support via Linux `exec_groups`.

## Key Properties
- **Strict Zero-Shell Hermeticity:** Zero `ctx.actions.run_shell`, zero `genrule`, zero `sh_binary`/`sh_test`, and zero `bazel_skylib` `copy_file` across the entire build graph. All builds and tests run under:
  ```bash
  env -i PATH=/none BAZEL_SH=/none bazel build \
    --shell_executable=/none \
    --incompatible_strict_action_env \
    --action_env=PATH=/none \
    --host_action_env=PATH=/none \
    //...
  ```
- **100% Built From Source:** Uses `hermeticbuild/llvm` (`llvm@0.8.28`) for LLVM + audited zero-shell BCR host toolchains (`rules_m4`, `rules_flex`, `rules_bison`, `gawk`, `sed`, `patch`, `pkgconf`, `gzip`, `pigz`, `bzip2`, `xz`, `zstd`, `zlib`, `cpio`, `elfutils`, `pahole`, `kmod`, `openssl`, `libyaml`, `rules_python`) + zero-shell source builds of instrumented GNU Make `4.4.1`, GNU `bc` `1.08.2`, GNU `bash` `5.3`, and Toybox `0.8.12`.
- **Decoupled Exec vs. Target Toolchains:** Switching target kernels between Clang (`--config=clang`) and GCC (`--config=gcc`) incurs **0** exec host-tool rebuilds.
- **Per-Object Bazel Actions & Native Kbuild Parity:** Driven by an instrumented source-built GNU Make `4.4.1` static graph exporter (`linux_kernel_sync`), producing static per-object `kernel_cc_object` (with `unused_inputs_list`), split `kernel_objtool` (`exec_group = "linux_host"`), `kernel_archive` (thin `ar cDPrST`), `kernel_kconfig` (with cryptographic `auto.conf` SHA-256 drift gate), and `kernel_sdk`.
- **Zero-Sync Out-of-Tree Modules:** `linux_cc_module` compiles multi-file C/Asm `.ko` modules with per-file `unused_inputs_list` actions and chained `Module.symvers` (`modpost -i`).

## Quick Start (Linux 6.12.123 & 6.18.69 LTS)

```bash
# 1. Sync static per-object graph (unified Clang + GCC + variants)
bazel build //examples/x86_64:sync_6_12
BUILD_WORKSPACE_DIRECTORY=$PWD bazel-bin/examples/x86_64/sync_6_12

# 2. Build full bootable bzImage, vmlinux, in-tree configfs.ko & chained out-of-tree modules
bazel build --config=clang \
  //examples/x86_64/kernel_6_12:bzImage \
  //examples/x86_64/kernel_6_12:vmlinux \
  //examples/x86_64/kernel_6_12:configfs_ko \
  //examples/x86_64/ext_mods:ext_mod_a_6_12 \
  //examples/x86_64/ext_mods:ext_mod_b_6_12

# 3. Switch to GCC 16.2.0 or debug variant with ZERO re-sync and ZERO host-tool rebuilds
bazel build --config=gcc //examples/x86_64/kernel_6_12:bzImage //examples/x86_64/ext_mods:ext_mod_b_6_12
bazel build --config=clang --//config:variant=debug //examples/x86_64/kernel_6_12:vmlinux

# 4. Run zero-shell tests
bazel test //tests:all
```
