# Standalone Consumer E2E Suite (`rules_linux`)

Standalone Bzlmod consumer module verifying:

- **Zero checked-in rendered files:** All kernels are generated reproducibly by the `linux_kernels` module extension (`reproducible = True`).
- **Repo-mapping hygiene:** Renames `llvm` to `@hermetic_llvm` and does not depend on any transitive `rules_linux` host tools (`openssl`, `elfutils`, `pahole`, `kmod`, `gawk`, `zlib`, `lz4`, `rules_python`, etc.).
- **Strict zero-shell hermeticity:** Runs under `env -i PATH=/none BAZEL_SH=/none --shell_executable=/none` with a static musl-linked C99 PID 1 `/init` and zero-shell `qemu_boot_runner`.
- **Multi-version & multi-arch QEMU TCG boot + `SYS_finit_module` matrix:**
  - Linux `6.12.123` (`x86_64` & `aarch64`): boot-only, in-tree `lib/test_module.ko` (`CONFIG_TEST_LKM=m`), plus chained out-of-tree C modules (`e2e_mod_a.ko -> e2e_mod_b.ko`) + in-tree `configfs.ko`.
  - Linux `6.18.69` (`x86_64` & `aarch64`): boot-only, in-tree `lib/test_module.ko`, and fixed public kernel contract outputs (`image`, `vmlinux`, `config`, `system_map`, `modules`).

## Commands

```bash
cd e2e
# Build & run individual QEMU TCG boot / module tests (zero CLI flags via linux_kernel_gateway)
bazel build //:qemu_x86_64_boot_insmod_test
./bazel-bin/qemu_x86_64_boot_insmod_test

# Multi-version x multi-arch suites
bazel build //:qemu_x86_64_tests //:qemu_aarch64_tests
bazel build //:kernel_outputs_x86_64_build_test //:kernel_outputs_aarch64_build_test
```
