# Upstream `aya-rs/aya` eBPF Integration VM E2E

Standalone Bzlmod consumer module pinning upstream `aya-rs/aya`
(`412fe810cb9d933a3db42d7b427ad8290f969c3d`) against the local `rules_linux`
checkout (`local_path_override`, aliased as `repo_name = "linux.bzl"`).

Exercises a full Linux `6.18.2` eBPF kernel with `CONFIG_DEBUG_INFO_BTF=y`,
`CONFIG_KERNEL_LZ4=y`, `CONFIG_BPF_LSM=y`, `CONFIG_DEBUG_INFO_DWARF5=y`,
`pahole` BTF encoding, and Aya's hermetic QEMU integration test VMs.

## Commands

```bash
cd aya_e2e
bazel build @aya//test/kernel:aya_kernel
bazel test @aya//test/integration-test:vm_x86_64
bazel test @aya//test/integration-test:vm_aarch64
```
