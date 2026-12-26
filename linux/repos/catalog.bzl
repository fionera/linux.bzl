"""Integrity-pinned upstream Linux LTS source catalog."""

LINUX_CATALOG = {
    "6.12.123": struct(
        urls = [
            "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.12.123.tar.xz",
        ],
        integrity = "sha256-OS5Pdv+ccO+r9NxtNe00CTS4uMWOHAL+jhnFPYQtN9U=",
        strip_prefix = "linux-6.12.123",
    ),
    "6.18.69": struct(
        urls = [
            "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.69.tar.xz",
        ],
        integrity = "sha256-xpvErtpetB2LFQsqAZuf3d/7YobHcv9mMaiMH0LJOgQ=",
        strip_prefix = "linux-6.18.69",
    ),
}
