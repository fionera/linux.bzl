"""Canonical reproducibility constants and quote-proof relative path helpers."""

REPRODUCIBLE_ENV = {
    "KBUILD_BUILD_TIMESTAMP": "Thu Jan  1 00:00:00 UTC 1970",
    "KBUILD_BUILD_USER": "bazel",
    "KBUILD_BUILD_HOST": "bazel",
    "KBUILD_BUILD_VERSION": "1",
    "SOURCE_DATE_EPOCH": "0",
    "LC_ALL": "C",
    "LANG": "C",
    "TZ": "UTC",
    "ZERO_AR_DATE": "1",
    "LOCALVERSION": "",
}

def _split_clean(p):
    parts = []
    for seg in p.split("/"):
        if not seg or seg == ".":
            continue
        if seg == ".." and parts and parts[-1] != "..":
            parts.pop()
        else:
            parts.append(seg)
    return parts

def relative_path(from_dir, to_path):
    """Computes a clean relative path from from_dir to to_path (both execroot-relative)."""
    a = _split_clean(from_dir)
    b = _split_clean(to_path)
    i = 0
    limit = len(a) if len(a) < len(b) else len(b)
    for _ in range(limit):
        if a[i] != b[i]:
            break
        i += 1
    ups = [".."] * (len(a) - i)
    rest = b[i:]
    res = "/".join(ups + rest)
    return res if res else "."

def strip_obj_prefix(file_path, objtree_root):
    """Returns file_path relative to objtree_root."""
    prefix = objtree_root.rstrip("/") + "/"
    if file_path.startswith(prefix):
        return file_path[len(prefix):]
    return relative_path(objtree_root, file_path)


def declare_obj_file(ctx, obj_rel, obj_prefix = "obj"):
    """Declares an objtree output file at `<objtree_root>/<obj_rel>` in both single-package
    (obj_prefix='obj') and split sub-package (package 'obj' or 'obj/<dir>' with obj_prefix='') modes."""
    pfx = obj_prefix.rstrip("/")
    if pfx:
        return ctx.actions.declare_file(pfx + "/" + obj_rel)
    pkg = ctx.label.package
    if pkg.startswith("obj/"):
        sub = pkg[4:]
        sub_pfx = sub + "/"
        if not obj_rel.startswith(sub_pfx):
            fail("Target {} in package '{}' cannot declare obj_rel '{}' outside '{}'".format(
                ctx.label, pkg, obj_rel, sub,
            ))
        return ctx.actions.declare_file(obj_rel[len(sub_pfx):])
    return ctx.actions.declare_file(obj_rel)

def extract_cc_info_libs_and_incs(cc_info_list):
    """Extracts execroot-relative include dirs and static library paths from CcInfo list."""
    incs = []
    seen_inc = {}
    libs = []
    seen_lib = {}
    files = []
    for ci in cc_info_list:
        cc_ctx = ci.compilation_context
        files.append(cc_ctx.headers)
        for d in cc_ctx.includes.to_list() + cc_ctx.system_includes.to_list() + cc_ctx.quote_includes.to_list():
            if d and d not in seen_inc:
                seen_inc[d] = True
                incs.append(d)
        for li in ci.linking_context.linker_inputs.to_list():
            for lib in li.libraries:
                f = lib.pic_static_library or lib.static_library
                if f and f.path not in seen_lib:
                    seen_lib[f.path] = True
                    libs.append(f.path)
                    files.append(depset([f]))
    return incs, libs, depset(transitive = files)

def build_pkg_config_wrapper_body(libelf_incs, libelf_libs, libdw_incs, libdw_libs, zlib_incs, zlib_libs, crypto_incs, crypto_libs):
    """Builds a hermetic HOSTPKG_CONFIG wrapper serving libelf, libdw, zlib, and libcrypto."""
    def fmt_cflags(dirs):
        return " ".join(["-I$RL_EXECROOT/" + d for d in dirs])
    def fmt_libs(ls):
        return " ".join(["$RL_EXECROOT/" + l for l in ls] + ["-lpthread"])
    return """want_cflags=0
want_libs=0
want_exists=0
want_modver=0
pkgs=""
for a in "$@"; do
  case "$a" in
    --cflags|--cflags-only-I) want_cflags=1 ;;
    --libs|--libs-only-l|--libs-only-L|--static) want_libs=1 ;;
    --exists) want_exists=1 ;;
    --modversion) want_modver=1 ;;
    -*) ;;
    *) pkgs="$pkgs $a" ;;
  esac
done
out=""
for p in $pkgs; do
  case "$p" in
    libelf)
      [ "$want_modver" = 1 ] && {{ echo "0.195"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {elf_c} {z_c}"
      [ "$want_libs" = 1 ] && out="$out {elf_l} {z_l}"
      ;;
    libdw)
      [ "$want_modver" = 1 ] && {{ echo "0.195"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {dw_c} {elf_c} {z_c}"
      [ "$want_libs" = 1 ] && out="$out {dw_l} {elf_l} {z_l}"
      ;;
    zlib)
      [ "$want_modver" = 1 ] && {{ echo "1.4"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {z_c}"
      [ "$want_libs" = 1 ] && out="$out {z_l}"
      ;;
    libcrypto|openssl)
      [ "$want_modver" = 1 ] && {{ echo "4.1.1"; exit 0; }}
      [ "$want_cflags" = 1 ] && out="$out {cr_c}"
      [ "$want_libs" = 1 ] && out="$out {cr_l}"
      ;;
    *)
      [ "$want_exists" = 1 ] && exit 1
      ;;
  esac
done
[ "$want_exists" = 1 ] && exit 0
echo "$out"
""".format(
        elf_c = fmt_cflags(libelf_incs),
        elf_l = fmt_libs(libelf_libs),
        dw_c = fmt_cflags(libdw_incs),
        dw_l = fmt_libs(libdw_libs),
        z_c = fmt_cflags(zlib_incs),
        z_l = fmt_libs(zlib_libs),
        cr_c = fmt_cflags(crypto_incs),
        cr_l = fmt_libs(crypto_libs),
    )
