"""Canonical macOS APFS case-insensitive filename collision mappings in Linux 6.12/6.18.

Upstream Linux contains 13 uppercase/lowercase file pairs that clobber each other when
extracted onto default case-insensitive macOS APFS volumes. Using Bazel 9's native
repository_ctx.download_and_extract(rename_files=...) renames the uppercase twins
during archive extraction with zero clobbering.
"""

# Map: canonical upstream path -> case-safe renamed path (relative to archive strip_prefix root)
APFS_COLLISION_RENAMES = {
    "include/uapi/linux/netfilter/xt_CONNMARK.h": "include/uapi/linux/netfilter/xt_CONNMARK__CASE_UPPER__.h",
    "include/uapi/linux/netfilter/xt_DSCP.h": "include/uapi/linux/netfilter/xt_DSCP__CASE_UPPER__.h",
    "include/uapi/linux/netfilter/xt_MARK.h": "include/uapi/linux/netfilter/xt_MARK__CASE_UPPER__.h",
    "include/uapi/linux/netfilter/xt_RATEEST.h": "include/uapi/linux/netfilter/xt_RATEEST__CASE_UPPER__.h",
    "include/uapi/linux/netfilter/xt_TCPMSS.h": "include/uapi/linux/netfilter/xt_TCPMSS__CASE_UPPER__.h",
    "include/uapi/linux/netfilter_ipv4/ipt_ECN.h": "include/uapi/linux/netfilter_ipv4/ipt_ECN__CASE_UPPER__.h",
    "include/uapi/linux/netfilter_ipv4/ipt_TTL.h": "include/uapi/linux/netfilter_ipv4/ipt_TTL__CASE_UPPER__.h",
    "include/uapi/linux/netfilter_ipv6/ip6t_HL.h": "include/uapi/linux/netfilter_ipv6/ip6t_HL__CASE_UPPER__.h",
    "net/ipv4/netfilter/ipt_ECN.c": "net/ipv4/netfilter/ipt_ECN__CASE_UPPER__.c",
    "net/netfilter/xt_DSCP.c": "net/netfilter/xt_DSCP__CASE_UPPER__.c",
    "net/netfilter/xt_HL.c": "net/netfilter/xt_HL__CASE_UPPER__.c",
    "net/netfilter/xt_RATEEST.c": "net/netfilter/xt_RATEEST__CASE_UPPER__.c",
    "net/netfilter/xt_TCPMSS.c": "net/netfilter/xt_TCPMSS__CASE_UPPER__.c",
}

# Reverse map: renamed path -> canonical upstream path (for per-action sandbox restoration)
APFS_COLLISION_RESTORE = {v: k for k, v in APFS_COLLISION_RENAMES.items()}

def build_archive_rename_map(strip_prefix):
    """Returns rename_files dict keyed by full archive member paths (with strip_prefix)."""
    prefix = (strip_prefix.rstrip("/") + "/") if strip_prefix else ""
    return {prefix + k: prefix + v for k, v in APFS_COLLISION_RENAMES.items()}
