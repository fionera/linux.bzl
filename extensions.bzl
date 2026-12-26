"""Bzlmod module extensions for rules_linux."""

load("//linux/repos:bash_repo.bzl", "gnu_bash_repository")
load("//linux/repos:bc_repo.bzl", "gnu_bc_repository")
load("//linux/repos:gnu_make_repo.bzl", "gnu_make_repository")
load("//linux/repos:perl_repo.bzl", "rules_linux_perl_repo")
load("//linux/repos:toybox_repo.bzl", "toybox_repository")

def _linux_tools_impl(_module_ctx):
    gnu_make_repository(name = "rules_linux_gnu_make")
    gnu_bc_repository(name = "rules_linux_bc")
    gnu_bash_repository(name = "rules_linux_bash")
    toybox_repository(name = "rules_linux_toybox")
    rules_linux_perl_repo(name = "rules_linux_perl")

linux_tools = module_extension(
    implementation = _linux_tools_impl,
    doc = "Provisions zero-shell source-built GNU Make (instrumented), GNU bc, and GNU bash.",
)
