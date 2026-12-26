# `rules_linux` — Hermetic, 100% From-Source Linux Kernel Ruleset for Bazel 9+

`rules_linux` builds full upstream Linux kernels (**6.12 LTS** & **6.18 LTS**), in-tree and out-of-tree C/Assembly/Rust modules, Device Tree Blobs (DTBs), UAPI headers, `depmod` module trees, signed modules, and deterministic `initramfs` archives **100% from source** with **per-object Bazel action granularity** and **strict zero-shell hermeticity** (`PATH=/none BAZEL_SH=/none --shell_executable=/none`).

## Core Invariants
- **Zero `run_shell` / `genrule` / `sh_*` / `skylib copy_file`:** Every Bazel action uses `ctx.actions.run(use_default_shell_env = False)` with pure-C99 runners (`kbuild_cc_runner`, `kbuild_exec_runner`, `kbuild_recipe_runner`, `sync_launcher`, `initramfs_builder`). All builds pass strict `bazel aquery` audits asserting `0` `Genrule` actions and `0` actions with `argv[0]` in `("/none", "/bin/sh", "/bin/bash")`.
- **100% from-source toolchain & host tools:** Default LLVM via **`hermeticbuild/llvm`** (`llvm@0.8.28`, `gnu.2.34`), optional target-only GCC (`gcc_toolchain@0.13.0` decoupled from exec LLVM with **0** exec host-tool rebuilds), verified zero-shell BCR tools (`rules_m4`, `rules_flex`, `rules_bison`, `gawk`, `sed`, `patch`, `pkgconf`, `gzip`, `pigz`, `bzip2`, `xz`, `zstd`, `zlib`, `cpio`, `elfutils`, `pahole@1.31`, `kmod@34.4`, `openssl@4.1.1.bcr.2`, `libyaml`, `rules_python`), plus built-in zero-shell source repos for instrumented GNU Make `4.4.1`, GNU `bc` `1.08.2`, GNU Bash `5.3`, Toybox `0.8.12`, and Perl `5.40.2` (`miniperl`).
- **Bit-for-bit Kbuild parity (Option C static graph exporter):** Instrumented GNU Make `4.4.1` (`GNUMAKE_GRAPH_LOG`) exports lossless `FLAG_GROUPS`/`HDR_GROUPS`/`select()` Bazel graphs guarded by a build-time cryptographic SHA-256 `auto.conf` drift gate (`kernel_kconfig`).
- **macOS Exec Host + Linux RBE (`exec_groups`):** APFS 13-pair case-collision protection (`download_and_extract(rename_files=...)` + per-sandbox restoration) and automatic `exec_group = "linux_host"` routing for Linux-only ELF/DWARF/BTF/kmod tools (`objtool`, `resolve_btfids`, `gendwarfksyms`, `pahole`, `depmod`, `modpost`, `sorttable`, `relocs`, `gen-hyprel`, `relacheck`).

## Public Rules & Providers (`//:linux.bzl`)

| Symbol | Purpose |
|---|---|
| `linux_source_repository` | Integrity-pinned Linux source repo with patches, vendor overlays, APFS `rename_files`, zero-shell `kconfig_conf`, `unifdef`, and `sign_file` |
| `linux_rust_src_repository` | Integrity-pinned Rust stdlib source (`RUST_LIB_SRC`) for freestanding Rust-for-Linux builds |
| `linux_rust_toolchain` | Optional `//linux/toolchains:rust_toolchain_type` registration (`rustc`, `rust-src`, `bindgen`, `libclang`, `proc_macro_ext`) |
| `linux_kernel_sync` | Zero-shell runnable static Kbuild graph exporter (`--check`, `--no-stub`, `--only`) |
| `linux_cc_module` | Zero-sync out-of-tree C/Asm `.ko` with per-file `unused_inputs_list`, chained `Module.symvers`, `CONFIG_MODVERSIONS`, and external BTF (`distilled_base`) |
| `linux_rust_module` | Zero-sync out-of-tree Rust-for-Linux `.ko` with `rustc --emit=dep-info` pruning and cross-language C ↔ Rust `Module.symvers` chaining |
| `linux_kbuild_module` | Hermetic legacy third-party `M=...` Kbuild fallback against prepared `KDIR` with `KBUILD_EXTRA_SYMBOLS` chaining |
| `linux_sign_module` | Reproducible detached/post-build module signing (`scripts/sign-file` + BCR OpenSSL) |
| `linux_uapi_headers` | Sanitized user-space UAPI headers (`usr/include` TreeArtifact, macOS-compatible) |
| `linux_modules_install` | Hermetic `/lib/modules/<release>/` TreeArtifact via BCR `@kmod//:depmod` (`zlib`/`xz`/`zstd` enabled, zero internal symlinks) |
| `linux_initramfs` | Pure-C99 deterministic root-owned zero-timestamp `newc` initramfs (`none`/`gzip`/`xz`/`zstd`) |
| `linux_rust_project` | Zero-shell runnable `rust-project.json` generator for `rust-analyzer` |
| `linux_savedefconfig` | Minimal `defconfig` generator via native `kconfig_conf --savedefconfig` |

## Verified Matrix & Commands

All commands run under strict `env -i HOME=/tmp/rl_home PATH=/none BAZEL_SH=/none`:

```bash
# x86_64 Linux 6.12 & 6.18 (Clang & GCC, in-tree + chained out-of-tree modules, debug variant)
bazel build --config=clang //examples/x86_64/kernel_6_12:bzImage //examples/x86_64/ext_mods:ext_mod_b_6_12 //examples/x86_64/kernel_6_18:bzImage
bazel build --config=gcc   //examples/x86_64/kernel_6_12:bzImage //examples/x86_64/ext_mods:ext_mod_b_6_12 //examples/x86_64/kernel_6_18:bzImage
bazel build --config=clang --//config:variant=debug //examples/x86_64/kernel_6_12:vmlinux

# Multi-arch cross-builds (arm64 incl. KVM hyp/nvhe + pi + DTBs, 32-bit arm zImage + DTBs, riscv64 Image + DTBs)
bazel build --config=arm64_clang   //examples/arm64/kernel_6_12:Image.gz //examples/arm64/kernel_6_12:dtbs //examples/arm64:initramfs_6_12 //examples/arm64/kernel_6_18:Image.gz
bazel build --config=arm_clang     //examples/arm/kernel_6_12:zImage //examples/arm/kernel_6_12:dtbs //examples/arm/kernel_6_12:uapi_headers
bazel build --config=riscv64_clang //examples/riscv64/kernel_6_12:Image //examples/riscv64/kernel_6_12:dtbs //examples/riscv64/kernel_6_12:uapi_headers

# Packaging, UAPI headers, savedefconfig, rust-project.json
bazel build --config=clang //examples/x86_64/packaging:all

# Phase 3: BTF (pahole 1.31 -j1 + resolve_btfids), MODVERSIONS (6.12 genksyms & 6.18 gendwarfksyms), signing & legacy M=... Kbuild
bazel build --config=clang //examples/phase3:modules_tree_p3_6_12 //examples/phase3:ext_mod_b_6_18 //examples/phase3/kernel_6_12:bzImage //examples/phase3/kernel_6_18:bzImage

# macOS arm64 host + Linux RBE exec_groups routing verification
bazel aquery --host_platform=//platforms:host_macos_arm64 \
  --extra_execution_platforms=//platforms:host_macos_arm64,//platforms:exec_linux_rbe \
  --platforms=//platforms:linux_x86_64_clang \
  'mnemonic("Kernel.*", deps(//examples/phase3:modules_tree_p3_6_12 + //examples/phase3:ext_mod_b_6_18))'

# Zero-shell unit tests
bazel build --config=clang //tests:exporter_test //tests:runner_test
env -i PATH=/none BAZEL_SH=/none bazel-bin/tests/exporter_test
(cd bazel-bin/tests/runner_test.runfiles/_main && env -i PATH=/none BAZEL_SH=/none ./tests/runner_test)
```
