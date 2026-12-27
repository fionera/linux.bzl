# SONiC Broadcom `sdklt` (`linux_ngbde.ko`) Vendor Overlay E2E

Verifies `linux_source_repository` vendor overlay support (`source_overlays`,
`module_kbuild_roots`, and `module_make_vars`) against upstream
`sonic-net/sonic-buildimage`'s Broadcom `sdklt` BDE kernel module
(`linux_ngbde.ko`) on Linux `6.18.69` under strict zero-shell
`PATH=/none BAZEL_SH=/none --shell_executable=/none`.

```bash
cd sonic_e2e
bazel build //:linux_ngbde_ko
```
