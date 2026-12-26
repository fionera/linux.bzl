"""Zero-shell header generator rule for source-built Perl 5.40.2 (generate_uudmap)."""

def _perl_gen_uudmap_impl(ctx):
    uudmap_h = ctx.actions.declare_file("uudmap.h")
    bitcount_h = ctx.actions.declare_file("bitcount.h")
    mg_data_h = ctx.actions.declare_file("mg_data.h")

    args = ctx.actions.args()
    args.add_all([uudmap_h.path, bitcount_h.path, mg_data_h.path])

    ctx.actions.run(
        executable = ctx.executable.generator,
        outputs = [uudmap_h, bitcount_h, mg_data_h],
        arguments = [args],
        mnemonic = "PerlGenUudmap",
        progress_message = "Generating Perl uudmap.h, bitcount.h, mg_data.h",
        use_default_shell_env = False,
    )
    return [DefaultInfo(files = depset([uudmap_h, bitcount_h, mg_data_h]))]

perl_gen_uudmap = rule(
    implementation = _perl_gen_uudmap_impl,
    attrs = {
        "generator": attr.label(executable = True, cfg = "exec", mandatory = True),
    },
)
