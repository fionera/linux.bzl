"""Reproducible thin proxy repository rule for linux_kernels.kernel cache_group members."""

_L_GATEWAY = str(Label("//linux/private:gateway.bzl"))

def _kernel_proxy_repository_impl(repository_ctx):
    # Derive canonical repo prefix from our own canonical repo name (`<ext_prefix>+<proxy_name>`),
    # so this works identically in root modules and external consumer modules regardless of repo_name!
    my_name = repository_ctx.name
    suffix = "+" + repository_ctx.attr.display_name
    if not my_name.endswith(suffix):
        fail("kernel_proxy_repository: unexpected canonical name '{}' (expected suffix '{}')".format(my_name, suffix))
    ext_prefix = my_name[:-len(repository_ctx.attr.display_name)]
    shared_canonical = "@@" + ext_prefix + repository_ctx.attr.shared_repo

    variant = repository_ctx.attr.variant
    targets = list(repository_ctx.attr.targets)

    lines = [
        '# Auto-generated thin proxy contract for cache_group member @{name} -> {shared} (variant="{variant}").'.format(
            name = repository_ctx.attr.display_name,
            shared = shared_canonical,
            variant = variant,
        ),
        'load("{GATEWAY}", "linux_kernel_gateway")'.format(GATEWAY = _L_GATEWAY),
        "",
        'package(default_visibility = ["//visibility:public"])',
        "",
        "linux_kernel_gateway(",
        '    name = "kernel",',
        '    kernel = "{shared}//:kernel",'.format(shared = shared_canonical),
        '    variant = "{variant}",'.format(variant = variant),
        ")",
        "",
        'alias(name = "sdk", actual = ":kernel")',
        'filegroup(name = "image", srcs = [":kernel"], output_group = "image")',
        'filegroup(name = "vmlinux", srcs = [":kernel"], output_group = "vmlinux")',
        'filegroup(name = "config", srcs = [":kernel"], output_group = "config")',
        'filegroup(name = "system_map", srcs = [":kernel"], output_group = "system_map")',
        'filegroup(name = "kernel_release", srcs = [":kernel"], output_group = "kernel_release")',
        'filegroup(name = "module_symvers", srcs = [":kernel"], output_group = "module_symvers")',
        'filegroup(name = "modules", srcs = [":kernel"], output_group = "modules")',
        'filegroup(name = "modules_order", srcs = [":kernel"], output_group = "modules_order")',
        'filegroup(name = "modules_builtin", srcs = [":kernel"], output_group = "modules_builtin")',
        'filegroup(name = "modules_builtin_modinfo", srcs = [":kernel"], output_group = "modules_builtin_modinfo")',
        'filegroup(name = "dtbs", srcs = [":kernel"], output_group = "dtbs")',
        'alias(name = "uapi_headers", actual = "{shared}//:uapi_headers")'.format(shared = shared_canonical),
    ]
    for img_t in ("bzImage", "Image", "Image.gz", "zImage"):
        if img_t in targets:
            lines.append('alias(name = "{t}", actual = ":image")'.format(t = img_t))

    repository_ctx.file("BUILD.bazel", "\n".join(lines) + "\n", executable = False)

    if hasattr(repository_ctx, "repo_metadata"):
        return repository_ctx.repo_metadata(reproducible = True)
    return None

kernel_proxy_repository = repository_rule(
    implementation = _kernel_proxy_repository_impl,
    attrs = {
        "display_name": attr.string(mandatory = True),
        "shared_repo": attr.string(mandatory = True),
        "variant": attr.string(mandatory = True),
        "targets": attr.string_list(default = []),
    },
    doc = "Exposes the standard rules_linux public kernel contract backed by a shared cache_group kernel_graph_repository.",
)
